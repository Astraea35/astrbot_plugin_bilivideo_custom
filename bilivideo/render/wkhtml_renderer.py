"""Markdown to image renderer backed by Playwright async API."""
from __future__ import annotations

import asyncio
import html
import math
import re
import time
from datetime import datetime
from pathlib import Path

from ..core.exceptions import PartialRenderError, RenderError
from ..core.logging import get_logger
from .pagination import split_by_chapters
from .image_format import image_extension, normalize_image_format, transcode_image
from .templates import (
    build_full_html,
    extract_title,
    highlight_timestamps,
    require_html_sanitizer,
    sanitize_html,
    wrap_chapters_in_cards,
)

logger = get_logger("BiliVideo/Render")

# Current QQ/NapCat probes accept 29999px sides and reject 30000px.
# Keep headroom and cap area as well; these are conservative output limits.
MAX_IMAGE_SIDE = 28_000
MAX_IMAGE_PIXELS = 64_000_000


def _screenshot_regions(height: int, limit: int, breaks: list[int], overlap: int) -> list[tuple[int, int]]:
    regions = []
    top = 0
    while top < height:
        bottom = min(top + limit, height)
        candidates = [point for point in breaks if top + limit // 2 < point <= bottom]
        soft_break = bool(candidates) and bottom < height
        if soft_break:
            bottom = max(candidates)
        regions.append((top, bottom - top))
        if bottom == height:
            break
        # Repeat a line at hard cuts so a very long paragraph stays readable.
        top = bottom if soft_break else max(top + 1, bottom - overlap)
    return regions


class WkHtmlRenderer:
    """Render Markdown into one or more images without blocking asyncio."""

    def __init__(self, *, output_dir: str | Path, image_width: int = 1400, services: object = None) -> None:
        self._output_dir = Path(output_dir)
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._image_width = image_width
        self._services = services
        self._lock = asyncio.Lock()

    @property
    def available_backends(self) -> list[str]:
        return ["playwright"]

    @property
    def backend_diagnostics(self) -> dict[str, str]:
        return {"playwright": "ready (async)"}

    async def render(self, markdown_text: str, *, base_filename: str,
                     max_cards_per_image: int = 6, enable_split: bool = True) -> list[Path]:
        # Fail before rendering any pages so the text fallback gets the actual cause.
        require_html_sanitizer()
        self._cleanup_old_cache()
        chapter_count = sum(line.startswith("## ") for line in markdown_text.splitlines())
        if not enable_split or chapter_count <= max_cards_per_image:
            return await self._render_single(markdown_text, base_filename)
        pages = split_by_chapters(markdown_text, max_cards=max_cards_per_image)
        if len(pages) == 1:
            return await self._render_single(pages[0], base_filename)

        outputs, failed_pages, page_errors = [], [], {}
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for idx, page_md in enumerate(pages, 1):
            destination = self._output_dir / f"{base_filename}_p{idx}{self._output_extension()}"
            try:
                paths = await self._render_html_to_png(
                    page_md, destination,
                    footer_time=f"{now_str} | 第 {idx}/{len(pages)} 页",
                    page_label=f"(第 {idx}/{len(pages)} 页)",
                )
            except PartialRenderError as exc:
                outputs.extend(exc.generated_paths)
                failed_pages.append(idx)
                page_errors[idx] = str(exc)
            except RenderError as exc:
                logger.warning(f"page {idx}/{len(pages)} failed: {exc}")
                failed_pages.append(idx)
                page_errors[idx] = str(exc)
            else:
                outputs.extend(paths)
        if failed_pages and outputs:
            raise PartialRenderError(
                f"partial render failed; failed_pages={failed_pages}",
                generated_paths=outputs, failed_pages=failed_pages, page_errors=page_errors,
            )
        if not outputs:
            raise RenderError("all pages failed to render")
        return outputs

    async def _render_single(self, markdown_text: str, base_filename: str) -> list[Path]:
        destination = self._output_dir / f"{base_filename}{self._output_extension()}"
        return await self._render_html_to_png(
            markdown_text, destination, footer_time=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )

    async def _render_html_to_png(self, markdown_text: str, destination: Path, *,
                                  footer_time: str, page_label: str | None = None) -> list[Path]:
        try:
            import markdown as md
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RenderError(f"缺少关键依赖: {exc}") from exc

        html_body = md.markdown(markdown_text, extensions=["tables", "fenced_code", "nl2br"])
        html_body = sanitize_html(html_body)
        html_body = highlight_timestamps(html_body)
        title_text, html_body = extract_title(html_body)
        if page_label:
            title_text = f"{title_text} {page_label}"
        html_body = wrap_chapters_in_cards(html_body)

        # 从 PluginConfig 读取渲染参数（现在所有字段均已定义）
        theme, img_width, img_fmt, img_quality, scale = "light", self._image_width, "png", 95, 2
        base_font_size = 32
        if self._services and hasattr(self._services, "config"):
            cfg = self._services.config
            theme = str(getattr(cfg, "theme", theme)).lower()
            img_width = int(getattr(cfg, "image_width", img_width))
            img_fmt = normalize_image_format(getattr(cfg, "image_output_format", img_fmt))
            img_quality = int(getattr(cfg, "image_quality", img_quality))
            scale = int(getattr(cfg, "image_scale_factor", scale))
            base_font_size = int(getattr(cfg, "image_font_size", base_font_size))

        full_html = build_full_html(html_body, title_text=title_text, footer_time=footer_time,
                                    width=img_width, theme=theme)
        css = f"""<style>
html,body{{padding-bottom:100px!important;overflow:visible!important;height:auto!important;min-height:100vh}}
.markdown-body{{overflow:visible!important;height:auto!important}}
body,.markdown-body{{font-size:{base_font_size}px!important;line-height:1.7!important}}
h1,.title,.main-title{{font-size:{int(base_font_size*1.8)}px!important}}
h2,.section-title{{font-size:{int(base_font_size*1.4)}px!important}}
h3,.card-title{{font-size:{int(base_font_size*1.15)}px!important}}
p,li,td,th,blockquote{{font-size:{base_font_size}px!important}}
code,pre,kbd,samp{{font-size:{int(base_font_size*.85)}px!important}}
.card,.box,.item,.chapter-box{{padding:{int(base_font_size*1.3)}px!important;margin-bottom:{base_font_size}px!important}}
</style>"""
        full_html = full_html.replace("</head>", css + "</head>") if "</head>" in full_html else css + full_html
        model = self._get_current_model()
        footer_left = f"🤖 {html.escape(model)} &nbsp;·&nbsp; Powered by <span>biliVideo</span>"
        if '<div class="ftxt">' in full_html:
            full_html = re.sub(
                r'<div class="ftxt">.*?</div>', lambda _: f'<div class="ftxt">{footer_left}</div>',
                full_html, flags=re.S,
            )

        destination.parent.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        browser = None
        outputs: list[Path] = []
        try:
            async with self._lock:
                async with async_playwright() as playwright:
                    browser = await playwright.chromium.launch(headless=True)
                    page = await browser.new_page(device_scale_factor=scale, viewport={"width": img_width, "height": 100})
                    await page.set_content(full_html, wait_until="networkidle")
                    await page.wait_for_timeout(1000)
                    save_fmt = "jpeg" if img_fmt == "jpg" else "png"
                    height = await page.evaluate("Math.ceil(document.documentElement.scrollHeight)")
                    breaks = await page.locator("p, li, pre, tr, h1, h2, h3").evaluate_all(
                        "els => els.map(el => Math.ceil(el.getBoundingClientRect().bottom + window.scrollY))"
                    )
                    physical_width = img_width * scale
                    limit = math.floor(min(MAX_IMAGE_SIDE, MAX_IMAGE_PIXELS // physical_width) / scale)
                    if physical_width > MAX_IMAGE_SIDE or limit < 1:
                        raise RenderError("图片宽度超出安全尺寸，请降低图片宽度或缩放倍率")
                    regions = _screenshot_regions(height, limit, breaks, base_font_size * 2)
                    for idx, (top, clip_height) in enumerate(regions, 1):
                        target = destination if len(regions) == 1 else destination.with_name(
                            f"{destination.stem}_s{idx}{destination.suffix}"
                        )
                        screenshot_args = {
                            "clip": {"x": 0, "y": top, "width": img_width, "height": clip_height},
                            "full_page": True,
                        }
                        if img_fmt == "webp":
                            try:
                                await page.screenshot(
                                    path=str(target), type="webp", quality=img_quality, **screenshot_args
                                )
                            except Exception as direct_webp_error:
                                logger.debug(
                                    f"Playwright 直接 WebP 截图不可用，回退 Pillow 转码: {direct_webp_error}"
                                )
                                temp_png = target.with_name(f"{target.stem}.tmp.png")
                                try:
                                    await page.screenshot(path=str(temp_png), type="png", **screenshot_args)
                                    transcode_image(temp_png, target, "webp", img_quality)
                                finally:
                                    temp_png.unlink(missing_ok=True)
                        else:
                            await page.screenshot(
                                path=str(target),
                                type=save_fmt,
                                quality=img_quality if save_fmt == "jpeg" else None,
                                **screenshot_args,
                            )
                        outputs.append(target)
                    await page.close()
                    await browser.close()
                    browser = None
        except Exception as exc:
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass
            if outputs:
                raise PartialRenderError(
                    f"Playwright 图片分片失败: {exc}", generated_paths=outputs,
                    failed_pages=[len(outputs) + 1],
                ) from exc
            raise RenderError(f"Playwright 异步长图截图失败: {exc}") from exc

        if not outputs or any(not path.exists() or path.stat().st_size <= 0 for path in outputs):
            raise RenderError("Playwright 未生成有效图片文件")
        logger.info(
            f"rendered via Playwright (Async): {destination.name} "
            f"({len(outputs)} image(s), {time.monotonic()-started:.2f}s)"
        )
        return outputs

    def _output_format(self) -> str:
        configured = getattr(getattr(self._services, "config", None), "image_output_format", "png")
        return normalize_image_format(configured)

    def _output_extension(self) -> str:
        return image_extension(self._output_format())

    def _get_current_model(self) -> str:
        llm = getattr(self._services, "llm", None) if self._services else None
        if llm:
            llm = getattr(llm, "primary", llm)
            model = getattr(llm, "provider_id", None)
            if model:
                return str(model)
        raw_cfg = getattr(self._services, "raw_config", {}) if self._services else {}
        llm_cfg = raw_cfg.get("llm", {}) if isinstance(raw_cfg, dict) else {}
        if isinstance(llm_cfg, dict) and llm_cfg.get("llm_provider") == "astrbot_custom":
            return str(llm_cfg.get("astrbot_provider_id") or "AstrBot 默认模型")
        return "AstrBot 默认模型"

    def _cleanup_old_cache(self) -> None:
        try:
            now = time.time()
            for pattern in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.tmp.png"):
                for file in self._output_dir.glob(pattern):
                    if file.is_file() and now - file.stat().st_mtime > 86400:
                        file.unlink(missing_ok=True)
        except Exception as exc:
            logger.warning(f"自动清理旧缓存异常: {exc}")
