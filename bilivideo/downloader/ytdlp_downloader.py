"""Audio downloader & subtitle harvester via yt-dlp.

Refactored from the previous `BilibiliDownloader`:
  * subtitle parsing extracted into helpers so it can be reused/tested
  * cookie file lifecycle isolated; we always overwrite to keep it in sync
  * uses dataclasses from `core.types`
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterable, Mapping
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import yt_dlp

from ..core.constants import QUALITY_TO_KBPS, YTDLP_SOCKET_TIMEOUT_SECONDS
from ..core.exceptions import DownloadError, TranscriptionError
from ..core.logging import get_logger
from ..core.types import AudioDownloadResult, TranscriptResult, TranscriptSegment
from ..parsing.url_extractor import detect_platform
from . import douyin

logger = get_logger("BiliVideo/Download")


def _ffmpeg_location() -> str | None:
    """Resolve an ffmpeg binary for yt-dlp's audio postprocessor.

    Prefer a system ffmpeg (respect the host/container setup); when none is
    on PATH, fall back to the static binary shipped by ``imageio-ffmpeg`` so
    audio extraction works on a bare VPS with no ``apt install ffmpeg``.
    Return an explicit location so yt-dlp does not retain a stale PATH result.
    """

    system_ffmpeg = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if system_ffmpeg:
        return str(Path(system_ffmpeg).parent)
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - optional wheel
        logger.warning(f"imageio-ffmpeg unavailable; relying on PATH ffmpeg: {exc}")
        return None


DEFAULT_SUBTITLE_LANGS: tuple[str, ...] = (
    "zh-Hans",
    "zh",
    "zh-CN",
    "ai-zh",
    "en",
    "en-US",
)


class YtDlpDownloader:
    """Bilibili audio + subtitle downloader."""

    def __init__(
        self,
        data_dir: str | Path,
        *,
        cookies: Mapping[str, str] | None = None,
        youtube_cookies_file: str | Path | None = None,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._cookies_file: Path | None = None
        self._youtube_cookies_file: Path | None = (
            Path(youtube_cookies_file) if youtube_cookies_file else None
        )
        self.update_cookies(cookies)

    # ------------------------------------------------------------------
    # cookie helpers
    # ------------------------------------------------------------------
    def update_cookies(self, cookies: Mapping[str, str] | None) -> None:
        if not cookies:
            path = self._data_dir / "cookies.txt"
            if path.exists():
                try:
                    path.unlink()
                    logger.debug(f"downloader_cookiefile_removed path={path}")
                except OSError as exc:
                    logger.warning(f"cookies.txt removal failed: {exc}")
            self._cookies_file = None
            return
        path = self._data_dir / "cookies.txt"
        lines = ["# Netscape HTTP Cookie File"]
        for name, value in cookies.items():
            if value:
                lines.append(f".bilibili.com\tTRUE\t/\tFALSE\t0\t{name}\t{value}")
        try:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
            logger.debug(f"downloader_cookiefile_written path={path} keys={list(cookies.keys())}")
        except OSError as exc:
            logger.warning(f"cookies.txt write failed: {exc}")
            self._cookies_file = None
            return
        self._cookies_file = path

    def _cookiefile_for(self, video_url: str) -> str | None:
        """Pick the cookie jar for the target platform.

        YouTube increasingly blocks datacenter IPs with a "confirm you're not
        a bot" check; an admin-supplied cookies.txt (exported from a burner
        Google account) is the documented workaround. Bilibili keeps using the
        login cookies written by ``update_cookies``.
        """

        if detect_platform(video_url) == "youtube":
            if self._youtube_cookies_file and self._youtube_cookies_file.exists():
                return str(self._youtube_cookies_file)
            return None
        if self._cookies_file and self._cookies_file.exists():
            return str(self._cookies_file)
        return None

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def download_audio(
        self,
        video_url: str,
        *,
        output_dir: str | Path | None = None,
        quality: str = "fast",
    ) -> AudioDownloadResult:
        target = Path(output_dir) if output_dir else self._data_dir
        target.mkdir(parents=True, exist_ok=True)

        if douyin.supports(video_url):
            return self._download_douyin_audio(video_url, target, quality)

        opts = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": str(target / "%(id)s.%(ext)s"),
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": QUALITY_TO_KBPS.get(quality, "64"),
                }
            ],
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": YTDLP_SOCKET_TIMEOUT_SECONDS,
            "retries": 2,
            "fragment_retries": 2,
        }
        cookiefile = self._cookiefile_for(video_url)
        if cookiefile:
            opts["cookiefile"] = cookiefile

        ffmpeg_path = _ffmpeg_location()
        if ffmpeg_path:
            opts["ffmpeg_location"] = ffmpeg_path

        try:
            info = _extract_info_with_retry(video_url, opts)
        except yt_dlp.utils.DownloadError as exc:
            raise _wrap_download_error(exc, video_url) from exc

        video_id = info.get("id", "")
        audio_path = target / f"{video_id}.mp3"
        return AudioDownloadResult(
            file_path=str(audio_path),
            title=str(info.get("title", "")),
            duration=float(info.get("duration", 0) or 0),
            cover_url=info.get("thumbnail"),
            platform=str(info.get("extractor_key") or info.get("extractor") or "bilibili").lower(),
            video_id=str(video_id),
            raw_info=dict(info),
        )

    def _download_douyin_audio(self, video_url: str, target: Path, quality: str) -> AudioDownloadResult:
        ffmpeg = _douyin_ffmpeg()
        with TemporaryDirectory(prefix="douyin-audio-", dir=target) as temp:
            directory = Path(temp)
            result = douyin.download(video_url, directory, ffmpeg=ffmpeg, max_duration=3600,
                                     max_bytes=128 * 1024 * 1024, audio_only=True)
            mp3 = directory / "audio.mp3"
            try:
                subprocess.run(
                    [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-i", result["file_path"],
                     "-map", "0:a:0", "-vn", "-c:a", "libmp3lame",
                     "-b:a", f"{QUALITY_TO_KBPS.get(quality, '64')}k", str(mp3)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=True,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise DownloadError("Douyin audio conversion failed", user_message="抖音视频音频提取失败") from exc
            audio_path = target / f"{directory.name}-{result['video_id']}.mp3"
            mp3.replace(audio_path)
        return AudioDownloadResult(file_path=str(audio_path), title=result["title"], duration=result["duration"],
                                   cover_url=None, platform="douyin", video_id=result["video_id"],
                                   raw_info={"source": result["source"]})

    def download_subtitles(
        self,
        video_url: str,
        *,
        output_dir: str | Path | None = None,
        langs: Iterable[str] | None = None,
    ) -> TranscriptResult | None:
        target = Path(output_dir) if output_dir else self._data_dir
        target.mkdir(parents=True, exist_ok=True)
        lang_list = list(langs) if langs else list(DEFAULT_SUBTITLE_LANGS)
        video_id = _extract_video_id_from_url(video_url) or _stable_video_id(video_url)

        opts = {
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": lang_list,
            "subtitlesformat": "srt/json3/best",
            "skip_download": True,
            "outtmpl": str(target / f"{video_id}.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": YTDLP_SOCKET_TIMEOUT_SECONDS,
        }
        cookiefile = self._cookiefile_for(video_url)
        if cookiefile:
            opts["cookiefile"] = cookiefile

        try:
            info = _extract_info_with_retry(video_url, opts)
        except yt_dlp.utils.DownloadError as exc:
            logger.warning(f"subtitle download failed: {exc}")
            return None

        subtitles = info.get("requested_subtitles") or {}
        if not subtitles:
            logger.info(f"{video_id}: no platform subtitles")
            return None

        for lang in lang_list:
            if lang in subtitles:
                return _parse_sub(subtitles[lang], lang, target, video_id)
        # any other available language except 'danmaku'
        for lang, sub_info in subtitles.items():
            if lang == "danmaku":
                continue
            return _parse_sub(sub_info, lang, target, video_id)
        return None

    def download_video(
        self,
        video_url: str,
        *,
        output_dir: str | Path,
        max_duration: int,
        max_size_bytes: int,
        cancel_event: threading.Event,
        max_height: int = 1080,
    ) -> dict:
        """Download a bounded, low-resolution video into a caller-owned directory."""
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)
        if douyin.supports(video_url):
            result = douyin.download(video_url, target, ffmpeg=_douyin_ffmpeg(), max_duration=max_duration,
                                     max_bytes=max_size_bytes, max_height=max_height, cancel=cancel_event)
            return {key: result[key] for key in ("file_path", "duration", "title")} | {
                "source": str(result.get("source") or "douyin_browser")
            }

        transferred: dict[str, int] = {}

        def check_info(info: dict, *, incomplete: bool = False) -> None:
            if cancel_event.is_set():
                raise DownloadError("video job cancelled")
            if float(info.get("duration") or 0) > max_duration:
                raise DownloadError("video duration limit", user_message="视频超过视频理解的时长上限")
            if int(info.get("filesize") or 0) > max_size_bytes:
                raise DownloadError("video size limit", user_message="视频超过视频理解的文件大小上限")

        def check_progress(status: dict) -> None:
            if cancel_event.is_set():
                raise DownloadError("video job cancelled")
            transferred[str(status.get("filename", ""))] = int(status.get("downloaded_bytes") or 0)
            if sum(transferred.values()) > max_size_bytes:
                raise DownloadError("video size limit", user_message="视频超过视频理解的文件大小上限")

        opts = {
            "format": f"bestvideo[height<={int(max_height)}]+bestaudio/best[height<={int(max_height)}]",
            "merge_output_format": "mp4",
            "outtmpl": str(target / "source.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": YTDLP_SOCKET_TIMEOUT_SECONDS,
            "retries": 1,
            "fragment_retries": 1,
            "match_filter": check_info,
            "progress_hooks": [check_progress],
            "max_filesize": max_size_bytes,
        }
        cookiefile = self._cookiefile_for(video_url)
        if cookiefile:
            opts["cookiefile"] = cookiefile
        ffmpeg_path = _ffmpeg_location()
        if ffmpeg_path:
            opts["ffmpeg_location"] = ffmpeg_path
        try:
            info = _extract_info_with_retry(video_url, opts)
        except yt_dlp.utils.DownloadError as exc:
            raise DownloadError("video download failed", user_message="视频画面下载失败") from exc
        if not info:
            raise DownloadError("missing video metadata", user_message="未能获取视频信息")
        check_info(info)
        candidates = [
            path for path in target.glob("source.*")
            if path.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov", ".avi"}
            and not re.search(r"\.f\d+\.", path.name)
        ]
        if len(candidates) != 1 or not candidates[0].is_file():
            raise DownloadError("missing merged video", user_message="未能获取可用的视频文件")
        if candidates[0].stat().st_size > max_size_bytes:
            raise DownloadError("video size limit", user_message="视频超过视频理解的文件大小上限")
        return {
            "file_path": str(candidates[0]),
            "duration": float(info.get("duration") or 0),
            "title": str(info.get("title") or "视频总结"),
            "source": "yt-dlp video",
        }


# ──────────────────────────── helpers ──────────────────────────────


def _douyin_ffmpeg() -> str:
    location = _ffmpeg_location()
    if location:
        resolved = Path(location)
        if resolved.is_file():
            return str(resolved)
        binary = shutil.which("ffmpeg", path=str(resolved))
        if binary:
            return binary
    raise DownloadError("FFmpeg unavailable", user_message="抖音视频提取需要 FFmpeg")


def _is_transient_download_error(exc: Exception) -> bool:
    message = str(exc).lower()
    if any(token in message for token in ("certificate_verify_failed", "ffprobe", "ffmpeg", "postprocessing:")):
        return False
    return any(token in message for token in (
        "unexpected_eof", "eof occurred in violation", "connection reset",
        "connectionreseterror", "connection aborted", "remote end closed connection",
        "connection closed abruptly", "ssl_error_syscall", "timed out",
    ))


def _extract_info_with_retry(video_url: str, opts: dict) -> dict:
    # Unreachable IPv6 endpoints can consume the entire Bilibili request budget.
    if detect_platform(video_url) == "bilibili":
        opts = {"source_address": "0.0.0.0", **opts}
    # yt-dlp's transfer retries do not cover the initial webpage TLS handshake.
    for attempt in range(3):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(video_url, download=True)
        except yt_dlp.utils.DownloadError as exc:
            message = str(exc).lower()
            extracting = "unable to download webpage" in message or "unable to download json metadata" in message
            if attempt == 2 or not extracting or not _is_transient_download_error(exc):
                raise
            logger.warning(f"transient download connection failure; retry {attempt + 1}/2 in {attempt + 1}s")
            time.sleep(attempt + 1)


_YT_BOT_CHECK_SIGNS: tuple[str, ...] = (
    "sign in to confirm",
    "confirm you're not a bot",
    "confirm you are not a bot",
)


def _wrap_download_error(exc: Exception, video_url: str) -> DownloadError:
    """Map a yt-dlp download failure to a DownloadError with a useful hint.

    YouTube on a datacenter IP often refuses with a "confirm you're not a bot"
    sign-in wall. Surface a message that points at /YT登录 and the burner-account
    workaround instead of the generic copyright/deleted hint.
    """

    message = str(exc)
    lowered = message.lower()
    if any(token in lowered for token in ("ffprobe", "ffmpeg", "postprocessing:")):
        return DownloadError(message, user_message="❌ 音频转换失败，请检查 FFmpeg/ffprobe 是否可用；更新工具后需重启机器人")
    if _is_transient_download_error(exc) or any(token in lowered for token in ("ssl:", "connectionreseterror", "connection reset", "connection aborted", "timed out")):
        return DownloadError(
            message,
            user_message="❌ 视频下载连接中断或超时，请稍后重试并检查网络连接",
            retryable=_is_transient_download_error(exc),
        )
    if detect_platform(video_url) == "youtube" and any(
        sign in message.lower() for sign in _YT_BOT_CHECK_SIGNS
    ):
        return DownloadError(
            message,
            user_message=(
                "❌ YouTube 拒绝下载:需要登录验证(VPS 机房 IP 常被要求\"确认你不是机器人\")。\n"
                "请发送 /YT登录 查看如何提供 cookies。\n"
                "⚠️ 强烈建议使用小号/不重要的 Google 账号,有封号风险!"
            ),
        )
    return DownloadError(message)


def _extract_video_id_from_url(url: str) -> str | None:
    match = re.search(r"BV[0-9A-Za-z]{10}", url or "")
    return match.group(0) if match else None


def _stable_video_id(url: str) -> str:
    return "video_" + sha256((url or "").encode("utf-8")).hexdigest()[:12]


def _parse_sub(sub_info: dict, language: str, output_dir: Path, video_id: str) -> TranscriptResult | None:
    inline = sub_info.get("data")
    if isinstance(inline, str) and inline:
        return _parse_srt(inline, language)
    ext = sub_info.get("ext", "srt")
    path = output_dir / f"{video_id}.{language}.{ext}"
    if not path.exists():
        return None
    if ext == "json3":
        return _parse_json3(path, language)
    try:
        return _parse_srt(path.read_text(encoding="utf-8"), language)
    except OSError as exc:
        raise TranscriptionError(f"subtitle file read error: {exc}") from exc


def _parse_srt(content: str, language: str) -> TranscriptResult | None:
    pattern = re.compile(
        r"(\d+)\n(\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2},\d{3})\n(.*?)(?=\n\n|\n\d+\n|$)",
        re.DOTALL,
    )
    segments: list[TranscriptSegment] = []
    for _, start_t, end_t, text in pattern.findall(content):
        text = text.strip()
        if not text:
            continue
        segments.append(
            TranscriptSegment(
                start=_srt_time(start_t),
                end=_srt_time(end_t),
                text=text,
            )
        )
    if not segments:
        return None
    full_text = " ".join(seg.text for seg in segments)
    return TranscriptResult(
        language=language,
        full_text=full_text,
        segments=tuple(segments),
        raw={"source": "bilibili_subtitle", "format": "srt"},
    )


def _parse_json3(path: Path, language: str) -> TranscriptResult | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning(f"json3 subtitle parse failed: {exc}")
        return None

    segments: list[TranscriptSegment] = []
    for event in data.get("events", []):
        start_ms = event.get("tStartMs", 0)
        duration_ms = event.get("dDurationMs", 0)
        text = "".join(s.get("utf8", "") for s in event.get("segs", [])).strip()
        if not text:
            continue
        segments.append(
            TranscriptSegment(
                start=start_ms / 1000.0,
                end=(start_ms + duration_ms) / 1000.0,
                text=text,
            )
        )
    if not segments:
        return None
    return TranscriptResult(
        language=language,
        full_text=" ".join(seg.text for seg in segments),
        segments=tuple(segments),
        raw={"source": "bilibili_subtitle", "format": "json3"},
    )


def _srt_time(token: str) -> float:
    parts = token.replace(",", ".").split(":")
    return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
