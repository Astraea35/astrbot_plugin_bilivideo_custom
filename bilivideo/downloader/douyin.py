"""Download public Douyin posts from the guest web player."""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from urllib.parse import urlsplit

import requests

from ..core.exceptions import DownloadError
from ..core.logging import get_logger

# Guest detail and player-response approaches adapted from the MIT sources in licenses/.
logger = get_logger("BiliVideo/Douyin")
_REFERER = "https://www.douyin.com/"
_PAGE_HOSTS = {"douyin.com", "www.douyin.com", "v.douyin.com", "www.iesdouyin.com"}
_MEDIA_DOMAINS = ("douyinvod.com", "ixigua.com", "pstatp.com")
_MAX_DOWNLOAD_SECONDS = 100


def _host(url: str) -> str:
    try:
        parsed = urlsplit(url)
        if parsed.scheme in {"http", "https"} and parsed.port is None and parsed.username is None:
            return parsed.hostname or ""
    except ValueError:
        pass
    return ""


def supports(url: str) -> bool:
    host = _host(url)
    if host not in _PAGE_HOSTS:
        return False
    path = urlsplit(url).path
    return bool(re.fullmatch(r"/[A-Za-z0-9_-]+/?", path) if host == "v.douyin.com"
                else re.fullmatch(r"/(?:share/)?video/[0-9]+/?", path))


def _canonical_id(url: str) -> str:
    if not supports(url):
        raise DownloadError("unsupported Douyin link", user_message="无法识别这个抖音视频链接")
    if _host(url) == "v.douyin.com":
        short_url = "https://v.douyin.com" + urlsplit(url).path
        with requests.get(short_url, allow_redirects=False, stream=True, timeout=(5, 8)) as response:
            url = response.headers.get("Location", "") if response.is_redirect else ""
        if not supports(url) or _host(url) == "v.douyin.com":
            raise DownloadError("invalid Douyin share redirect", user_message="抖音短链接无法解析")
    return urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]


def _media_url(url: str) -> bool:
    if not isinstance(url, str):
        return False
    host = _host(url)
    return url.startswith("https://") and any(host == d or host.endswith("." + d) for d in _MEDIA_DOMAINS)


def _detail_candidates(detail: dict, max_height: int, max_bytes: int) -> list[str]:
    """Prefer the best listed rendition that fits the configured limits."""
    video = detail.get("video") or {}
    renditions = sorted(video.get("bit_rate") or [], key=lambda br: br.get("bit_rate") or 0, reverse=True)
    urls = []
    for address in [br.get("play_addr") or {} for br in renditions] + [video.get("play_addr") or {}]:
        width = address.get("width") or video.get("width") or 0
        height = address.get("height") or video.get("height") or 0
        if min(width, height) > max_height or (address.get("data_size") or 0) > max_bytes:
            continue
        urls.extend(url for url in address.get("url_list", []) if _media_url(url))
    return list(dict.fromkeys(urls))[:3]


def _check_job(cancel: Event, deadline: float) -> None:
    if cancel.is_set() or time.monotonic() >= deadline:
        raise DownloadError("Douyin download stopped", user_message="抖音视频下载已取消或超时")


def _download_file(session, url: str, path: Path, max_bytes: int, cancel: Event, deadline: float) -> bool:
    _check_job(cancel, deadline)
    try:
        with session.get(url, stream=True, allow_redirects=False, timeout=(5, 8)) as response:
            if response.status_code != 200 or int(response.headers.get("Content-Length") or 0) > max_bytes:
                return False
            chunks = response.iter_content(chunk_size=128 * 1024)
            first = next(chunks, b"")
            if len(first) < 12 or first[4:8] != b"ftyp":
                return False
            size = len(first)
            if size > max_bytes:
                return False
            with path.open("wb") as output:
                output.write(first)
                for chunk in chunks:
                    _check_job(cancel, deadline)
                    size += len(chunk)
                    if size > max_bytes:
                        return False
                    output.write(chunk)
            return True
    except (requests.RequestException, ValueError):
        logger.debug("Douyin media request failed")
        return False


def _inspect(ffmpeg: str, path: Path) -> tuple[float, bool, int | None]:
    """Return duration, audio presence and video short edge after decoding a sample."""
    result = subprocess.run(
        [ffmpeg, "-nostdin", "-hide_banner", "-xerror", "-protocol_whitelist", "file",
         "-i", str(path), "-map", "0:v:0?", "-map", "0:a:0?", "-t", "0.25", "-f", "null", "-"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=12, check=False,
    )
    if result.returncode:
        return 0.0, False, None
    details = result.stderr.decode("utf-8", errors="replace").split("Stream mapping:", 1)[0]
    clock = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", details)
    if not clock:
        return 0.0, False, None
    hours, minutes, seconds = map(float, clock.groups())
    video = re.search(r"Stream #[^\n]+: Video:[^\n]*?\b(\d{2,5})x(\d{2,5})\b", details)
    short_edge = min(map(int, video.groups())) if video else None
    return hours * 3600 + minutes * 60 + seconds, bool(re.search(r"Stream #[^\n]+: Audio:", details)), short_edge


def _player_duration(page) -> float:
    # The targeted post's player appears before the idle player on a video URL.
    return page.locator("video").evaluate_all(
        "(videos) => videos.find(v => !v.paused && Number.isFinite(v.duration))?.duration || 0"
    )


def download(
    url: str, target: Path, *, ffmpeg: str, max_duration: int, max_bytes: int,
    max_height: int = 1080, cancel: Event | None = None, audio_only: bool = False,
) -> dict:
    """Use the work detail first, then media actually requested by the web player."""
    from playwright.sync_api import Error as BrowserError
    from playwright.sync_api import sync_playwright

    cancel = cancel if cancel is not None else Event()
    deadline = time.monotonic() + _MAX_DOWNLOAD_SECONDS
    try:
        video_id = _canonical_id(url)
        with sync_playwright() as playwright, requests.Session() as session:
            browser = playwright.chromium.launch(headless=True, timeout=20000)
            context = browser.new_context(locale="zh-CN")
            page = context.new_page()
            page.set_default_timeout(8000)
            session.headers.update({"Referer": _REFERER, "Accept-Encoding": "identity",
                                    "User-Agent": page.evaluate("navigator.userAgent")})
            detail = {}
            captured: dict[str, int] = {}

            def capture(response) -> None:
                if not response.ok:
                    return
                address = response.url
                if _host(address) in _PAGE_HOSTS and "/aweme/detail/" in urlsplit(address).path:
                    try:
                        payload = response.json()
                        item = payload.get("aweme_detail") if isinstance(payload, dict) else None
                    except (BrowserError, ValueError):
                        return
                    if isinstance(item, dict) and str(item.get("aweme_id")) == video_id:
                        detail.update(item)
                elif _media_url(address) and len(captured) < 12:
                    mime = response.headers.get("content-type", "")
                    if mime.startswith(("audio/", "video/")):
                        total = response.headers.get("content-range", "").rsplit("/", 1)[-1]
                        captured[address] = int(total) if total.isdigit() else 0

            page.on("response", capture)
            page.goto(f"{_REFERER}video/{video_id}", wait_until="domcontentloaded", timeout=18000)
            for _ in range(20):
                if detail:
                    break
                _check_job(cancel, deadline)
                page.wait_for_timeout(250)

            duration_hint = float((detail.get("video") or {}).get("duration") or 0) / 1000
            if duration_hint > max_duration:
                raise DownloadError("Douyin duration limit", user_message="抖音视频超过下载时长上限")
            title = str(detail.get("desc") or f"抖音视频 {video_id}")

            with TemporaryDirectory(prefix="douyin-", dir=target) as temp:
                scratch = Path(temp)
                attempted = set()
                video = None
                audio = None

                def save(path: Path, duration: float, source: str) -> dict:
                    result = target / ("audio-source.mp4" if audio_only else "source.mp4")
                    path.replace(result)
                    logger.info(f"Douyin download succeeded via {source} ({video_id})")
                    return {"file_path": str(result), "duration": duration, "title": title,
                            "video_id": video_id, "source": source}

                def try_candidates(urls, source: str):
                    nonlocal audio, video
                    for address in urls:
                        if address in attempted:
                            continue
                        attempted.add(address)
                        path = scratch / f"{len(attempted)}.mp4"
                        if not _download_file(session, address, path, max_bytes, cancel, deadline):
                            path.unlink(missing_ok=True)
                            continue
                        try:
                            duration, has_audio, edge = _inspect(ffmpeg, path)
                        except subprocess.TimeoutExpired:
                            path.unlink()
                            continue
                        if (not 0 < duration <= max_duration
                                or (duration_hint and abs(duration - duration_hint) > 1.5)
                                or (edge and edge > max_height and not audio_only)):
                            path.unlink()
                            continue
                        if has_audio and (edge or audio_only):
                            return save(path, duration, source)
                        if edge and video is None:
                            video = (path, duration)
                        elif has_audio and audio is None:
                            audio = (path, duration)
                        else:
                            path.unlink()
                    return None

                result = try_candidates(_detail_candidates(detail, max_height, max_bytes), "detail")
                if result:
                    return result
                # Keeping the page open allows its player to finish loading the media.
                for _ in range(20):
                    _check_job(cancel, deadline)
                    page.wait_for_timeout(250)
                    if len(captured) >= 2:
                        break
                duration_hint = duration_hint or _player_duration(page)
                if duration_hint > max_duration:
                    raise DownloadError("Douyin duration limit", user_message="抖音视频超过下载时长上限")
                if duration_hint and captured:
                    result = try_candidates(sorted(captured, key=captured.get, reverse=True)[:4], "player")
                    if result:
                        return result
                if video and audio and abs(video[1] - audio[1]) <= 1.5:
                    _check_job(cancel, deadline)
                    combined = scratch / "combined.mp4"
                    merged = subprocess.run(
                        [ffmpeg, "-nostdin", "-v", "error", "-i", str(video[0]), "-i", str(audio[0]),
                         "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-shortest", "-fs",
                         str(max_bytes), str(combined)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False,
                    )
                    if not merged.returncode and combined.is_file() and combined.stat().st_size <= max_bytes:
                        duration, has_audio, edge = _inspect(ffmpeg, combined)
                        if has_audio and edge and abs(duration - video[1]) <= 1.5:
                            return save(combined, duration, "player merge")
                if video and not audio_only:
                    return save(*video, "video only")
    except (BrowserError, requests.RequestException, OSError, subprocess.TimeoutExpired) as exc:
        logger.warning(f"Douyin download failed ({type(exc).__name__})")
        raise DownloadError("Douyin browser download failed", user_message="抖音视频下载失败，请稍后重试") from exc
    raise DownloadError("no usable Douyin media", user_message="两种方式都未能取得可用的抖音视频或音频")
