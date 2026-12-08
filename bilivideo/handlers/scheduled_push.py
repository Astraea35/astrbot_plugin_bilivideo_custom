"""Scheduled push callback supporting only UP type."""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any

from ..access.control import is_auto_summary_allowed
from ..api.endpoints import get_latest_videos
from ..core.exceptions import BiliVideoError
from ..core.types import LatestVideo, VideoInfo
from ..core.utils import is_telegram_target
from ..messaging.delivery import send_message_checked
from ..messaging.forward import build_video_forward_nodes
from ..services import BiliVideoServices
from ..subscription.manager import Subscription
from ._render_helper import render_note_components

try:
    from astrbot.api.event import MessageChain
    from astrbot.api.message_components import Image, Plain
except Exception:
    Plain = Image = MessageChain = None


_SUMMARY_RETRY_DELAYS = (5, 10, 15)
_SUMMARY_RECOVERY_DELAYS = (300, 900, 3600)


async def push_callback(
    services: BiliVideoServices,
    origin: str,
    sub: Subscription,
) -> int:
    if services.astrbot_context is None:
        services.logger.error("push_callback: astrbot_context is None; cannot deliver push")
        return 0

    get_platform = getattr(services.astrbot_context, "get_platform_inst", None)
    if callable(get_platform) and get_platform(origin.split(":", 1)[0]) is None:
        return 0

    # ================= 订阅类型守卫（仅视频） =================
    user_sub_types = getattr(sub, "sub_types", ["视频"])
    if isinstance(user_sub_types, str):
        user_sub_types = [user_sub_types]
    else:
        user_sub_types = list(user_sub_types)

    # 只有明确订阅了“视频”才触发定时推送（不因“动态”宏而触发）
    if "视频" not in user_sub_types:
        services.logger.info(
            f"定时推送器拦截：博主 {sub.name} 发布了视频，但本会话未订阅视频类目，跳过投递。"
        )
        return 0
    # ========================================================

    try:
        videos = await get_latest_videos(services.http_client, sub.mid, count=1)
    except Exception as exc:
        services.logger.warning(f"latest fetch failed for {sub.name}: {exc}")
        return 0
    if not videos:
        return 0

    latest = videos[0]

    # 如果 bvid 无效（不是 BV 开头），直接跳过，避免写入错误数据
    if not latest.bvid or not latest.bvid.startswith("BV"):
        services.logger.warning(
            f"跳过推送：无效的 BV 号格式 ({latest.bvid}) for {sub.name}"
        )
        return 0

    if latest.bvid == sub.last_bvid:
        return 0

    # 首次订阅，只记录 bvid，不推送
    if not sub.last_bvid:
        await services.subscription_manager.update_last_video(origin, sub.mid, latest.bvid)
        return 0

    # shortcut: retain one pending summary per UP; use a queue if older uploads must survive newer ones.
    recovering = sub.auto_summary and sub.pending_summary_bvid == latest.bvid
    if recovering and (
        sub.summary_retry_count > len(_SUMMARY_RECOVERY_DELAYS)
        or time.time() < sub.summary_retry_at
    ):
        return 0

    services.logger.info(f"new video for {sub.name}: {latest.title}")
    retry_state: tuple[int, float] | None = None
    run_id = ""
    try:
        built = await _build_chain(services, origin, sub, latest)
        if isinstance(built, tuple) and len(built) == 2:
            chain_components, run_id = built
        else:
            # Compatibility with external callbacks/tests that still return a
            # plain component list.
            chain_components, run_id = built, ""
    except BiliVideoError as exc:
        if recovering or exc.retryable:
            count = sub.summary_retry_count + 1 if recovering else 1
            retry_at = (
                time.time() + _SUMMARY_RECOVERY_DELAYS[count - 1]
                if count <= len(_SUMMARY_RECOVERY_DELAYS) else 0
            )
            retry_state = count, retry_at
            if recovering:
                await services.subscription_manager.update_summary_retry(
                    origin, sub.mid, latest.bvid, count, retry_at
                )
                return 0
        retry_hint = "\n稍后将自动尝试补总结，失败通知不再重复发送。" if retry_state else ""
        chain_components = [Plain(
            f"🔔 UP主【{sub.name}】发布了新视频!\n{exc.user_message}\n"
            f"（已自动重试 {len(_SUMMARY_RETRY_DELAYS)} 次，仍未成功）"
            f"{retry_hint}\n🔗 https://www.bilibili.com/video/{latest.bvid}"
        )]
    if not chain_components:
        services.logger.warning(f"empty push chain for {sub.name}; will retry on next check")
        return 0

    # Deliver back to the exact conversation that created the subscription.
    # The platform prefix is therefore discovered from AstrBot, never guessed.
    push_origins = [origin]
    services.logger.info(
        f"delivering scheduled push for {sub.name} to {len(push_origins)} target(s): {push_origins}"
    )
    sent_count = 0
    for target in push_origins:
        try:
            mc = MessageChain(chain=chain_components)
            await asyncio.wait_for(
                send_message_checked(services.astrbot_context, target, mc), timeout=120
            )
            sent_count += 1
            services.logger.info(f"scheduled push send call completed for {target}: {latest.bvid}")
        except asyncio.TimeoutError:
            services.logger.error(f"push to {target} timed out after 120 seconds")
        except Exception as exc:
            services.logger.error(f"push to {target} failed: {exc}")

    if sent_count > 0:
        if run_id:
            await services.runtime.delivery(
                run_id,
                status="sent",
                channel=origin.split(":", 1)[0] or "astrbot",
                detail="定时推送调用成功",
            )
        if retry_state is not None:
            await services.subscription_manager.update_summary_retry(
                origin, sub.mid, latest.bvid, *retry_state
            )
            return 0
        # Mark the video only after a delivery succeeds.  Otherwise a temporary
        # rendering, LLM, or adapter failure would permanently swallow it.
        await services.subscription_manager.update_last_video(origin, sub.mid, latest.bvid)
        return 1

    services.logger.warning(
        f"new video for {sub.name} was not sent to any target; will retry: "
        f"bvid={latest.bvid} targets={push_origins}"
    )
    if run_id:
        await services.runtime.delivery(
            run_id,
            status="failed",
            channel=origin.split(":", 1)[0] or "astrbot",
            detail="定时推送未成功送达",
        )
    return 0


async def _build_chain(
    services: BiliVideoServices,
    origin: str,
    sub: Subscription,
    latest: LatestVideo,
) -> tuple[list[Any], str]:
    push_header = f"🔔 UP主【{sub.name}】发布了新视频!\n"
    config = services.config
    if Plain is None:
        services.logger.error("scheduled push: Plain component unavailable; skipping")
        return [], ""
    bvid = latest.bvid
    video_url = f"https://www.bilibili.com/video/{bvid}"
    info: VideoInfo | None = None

    auto_summary_allowed = is_auto_summary_allowed(
        origin,
        config=config,
        sender_id=getattr(sub, "auto_summary_user_id", ""),
    )
    if sub.auto_summary and not auto_summary_allowed:
        sub.auto_summary = False
        sub.auto_summary_user_id = ""
        await services.subscription_manager.update_subscription(origin, sub)
        services.logger.info("自动总结权限失效，订阅已降级为仅推送: %s", sub.name)
    if not config.auto_push_summary or not sub.auto_summary or not auto_summary_allowed:
        lines = [push_header + f"📺 {latest.title}"]
        if latest.description:
            desc_max = getattr(config, "detect_desc_max_len", 0)
            if desc_max > 0 and len(latest.description) > desc_max:
                desc = latest.description[:desc_max] + "..."
            else:
                desc = latest.description
            lines.append(f"📝 简介: {desc}")
        if latest.pubdate:
            with contextlib.suppress(ValueError, OSError):
                lines.append(
                    f"📅 发布: {time.strftime('%Y-%m-%d %H:%M', time.localtime(latest.pubdate))}"
                )
        lines.append(f"🔗 {video_url}")
        chain: list[Any] = []
        if latest.pic and Image is not None:
            chain.append(Image.fromURL(latest.pic))
        chain.append(Plain("\n".join(lines)))
        return chain, ""

    for attempt in range(len(_SUMMARY_RETRY_DELAYS) + 1):
        try:
            note = await services.orchestrator.generate(video_url, kind="subscription")
            rendered = await render_note_components(
                services,
                note.markdown,
                video_info=note.video_info,
                origin=origin,
                    run_id=getattr(note, "run_id", ""),
            )
            info = note.video_info
            run_id = getattr(note, "run_id", "")
            break
        except BiliVideoError as exc:
            if attempt == len(_SUMMARY_RETRY_DELAYS):
                services.logger.warning(f"subscription summary retries exhausted for {bvid}: {exc}")
                raise
            delay = _SUMMARY_RETRY_DELAYS[attempt]
            services.logger.warning(
                f"subscription summary failed for {bvid}; "
                f"retry {attempt + 1}/{len(_SUMMARY_RETRY_DELAYS)} in {delay}s: {exc}"
            )
            await asyncio.sleep(delay)

    if config.enable_forward_message and info is not None and not is_telegram_target(origin, services.astrbot_context):
        try:
            forward = build_video_forward_nodes(
                info,
                rendered,
                bot_name=config.forward_bot_name,
                bot_uin=config.forward_bot_uin,
            )
            from astrbot.api.message_components import Node
            forward.nodes.insert(
                0,
                Node(
                    content=[Plain(push_header.rstrip())],
                    name=config.forward_bot_name,
                    uin=config.forward_bot_uin,
                ),
            )
            return [forward], run_id
        except Exception as exc:
            services.logger.warning(f"forward path failed, fallback: {exc}")

    if isinstance(rendered, list):
        if len(rendered) >= 2 and hasattr(rendered[0], "url") and hasattr(rendered[1], "text"):
            return [rendered[0], Plain(f"{push_header}\n{rendered[1].text}")], run_id
        return [Plain(push_header), *list(rendered)], run_id
    if info is not None:
        body = f"{push_header}━━━━━━━━━━━━━━━━━━━\n\n{rendered}"
        return [Plain(body)], run_id
    return [Plain(push_header + str(rendered))], run_id
