"""Helpers used by handlers to dispatch the rendered note.

Centralizes the "image-or-text + maybe forward" decision so each handler
stays focused on its own logic.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from ..core.utils import is_telegram_target
from ..messaging.delivery import try_send_qq_forward
from ..messaging.forward import build_forward_nodes
from ..services import BiliVideoServices


def make_chain_results(
    event: object,
    rendered: list[Any] | str,
) -> Any:
    """Build the appropriate result for a handler `yield`."""

    if isinstance(rendered, list):
        return event.chain_result(rendered)  # type: ignore[attr-defined]
    return event.plain_result(rendered)  # type: ignore[attr-defined]


async def yield_note_response(
    services: BiliVideoServices,
    event: object,
    rendered: list[Any] | str,
    *,
    video_info: Any | None = None,
    meta: Any | None = None,
    run_id: str = "",
) -> AsyncIterator[Any]:
    """Yield either a single forward-message or the rendered components for any platform."""
    item = meta if meta is not None else video_info
    runtime = getattr(services, "runtime", None)

    telegram = is_telegram_target(event, getattr(services, "astrbot_context", None))
    if services.config.enable_forward_message and item is not None and not telegram:
        try:
            forward = build_forward_nodes(
                item,
                rendered,
                bot_name=services.config.forward_bot_name,
                bot_uin=services.config.forward_bot_uin,
            )
            if await try_send_qq_forward(
                getattr(services, "astrbot_context", None),
                getattr(event, "unified_msg_origin", ""), forward,
            ):
                if runtime is not None and run_id:
                    await runtime.delivery(
                        run_id,
                        status="sent",
                        channel="qq_forward",
                        detail="QQ 合并转发已回读确认",
                    )
                return
            if runtime is not None and run_id:
                await runtime.delivery(
                    run_id,
                    status="submitted",
                    channel=str(getattr(event, "unified_msg_origin", "")).split(":", 1)[0] or "astrbot",
                    detail="已提交给 AstrBot，未做平台回读",
                )
            yield event.chain_result([forward])  # type: ignore[attr-defined]
            return
        except Exception as exc:
            # Any forward-node failure (missing AstrBot stubs, version drift in
            # Node/Nodes, a bad cover URL, …) must still deliver the rendered
            # image/text below rather than crash the handler.
            services.logger.warning(f"forward fallback: {exc}")
            if runtime is not None and run_id:
                await runtime.stage(
                    run_id,
                    "delivery",
                    "partial",
                    detail=f"合并转发失败，改用普通消息：{exc}",
                )
    if isinstance(rendered, list):
        if runtime is not None and run_id:
            await runtime.delivery(
                run_id,
                status="submitted",
                channel="telegram" if telegram else (
                    str(getattr(event, "unified_msg_origin", "")).split(":", 1)[0] or "astrbot"
                ),
                detail="已提交给 AstrBot，未做平台回读",
            )
        if telegram:
            yield event.chain_result(rendered)
            return
        for component in rendered:
            yield event.chain_result([component])  # type: ignore[attr-defined]
        return
    if runtime is not None and run_id:
        await runtime.delivery(
            run_id,
            status="submitted",
            channel=str(getattr(event, "unified_msg_origin", "")).split(":", 1)[0] or "astrbot",
            detail="已提交给 AstrBot，未做平台回读",
        )
    yield make_chain_results(event, rendered)
