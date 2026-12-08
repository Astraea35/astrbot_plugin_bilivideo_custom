"""Transcript acquisition pipeline.

Strategy:
  1. Try platform subtitles via yt-dlp (cheap, fast).
  2. If unavailable (or `prefer_subtitle=False`), download audio and run
     BCut ASR.
     `force_asr=True` bypasses all subtitle sources when a mismatch is detected.
  3. Return the first non-empty `TranscriptResult`, plus the audio metadata
     so the caller can clean up the file.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from pathlib import Path

from ..api.client import BilibiliHTTPClient
from ..api.endpoints import get_bilibili_ai_subtitle
from ..core.constants import (
    ASR_TIMEOUT_SECONDS,
    AUDIO_DOWNLOAD_TIMEOUT_SECONDS,
    SUBTITLE_FETCH_TIMEOUT_SECONDS,
)
from ..core.exceptions import BiliVideoError, TranscriptionError
from ..core.logging import get_logger
from ..core.types import AudioDownloadResult, TranscriptResult
from ..downloader.ytdlp_downloader import YtDlpDownloader
from .bcut_provider import BCutTranscriber

logger = get_logger("BiliVideo/Pipeline")


@dataclass(slots=True)
class PipelineOutput:
    transcript: TranscriptResult
    audio: AudioDownloadResult | None  # set when we downloaded audio for ASR
    source: str = ""
    attempts: list[dict[str, object]] | None = None


class TranscriptPipeline:
    """Coordinates yt-dlp + BCut to obtain a `TranscriptResult`."""

    def __init__(
        self,
        downloader: YtDlpDownloader,
        transcriber: BCutTranscriber,
        http_client: BilibiliHTTPClient | None = None,
    ) -> None:
        self._downloader = downloader
        self._transcriber = transcriber
        self._http_client = http_client

    async def fetch(
        self,
        video_url: str,
        *,
        prefer_subtitle: bool = True,
        quality: str = "fast",
        subtitle_langs: tuple[str, ...] | None = None,
        enable_bilibili_ai_subtitle: bool = True,
        force_asr: bool = False,
    ) -> PipelineOutput:
        loop = asyncio.get_running_loop()
        transcript: TranscriptResult | None = None
        audio_meta: AudioDownloadResult | None = None
        attempts: list[dict[str, object]] = []

        if prefer_subtitle and not force_asr:
            transcript, subtitle_status = await self._fetch_platform_subtitle(
                video_url, subtitle_langs
            )
            if transcript and transcript.has_content:
                logger.info(f"subtitle hit ({len(transcript.segments)} segments)")
                attempts.append({"source": "platform_subtitle", "status": "hit"})
                return PipelineOutput(
                    transcript=transcript,
                    audio=None,
                    source="platform_subtitle",
                    attempts=attempts,
                )
            attempts.append({"source": "platform_subtitle", "status": subtitle_status})
            transcript = await self._fetch_bilibili_ai_subtitle(
                video_url,
                subtitle_langs=subtitle_langs,
                enabled=enable_bilibili_ai_subtitle,
            )
            if transcript and transcript.has_content:
                attempts.append({"source": "bilibili_ai_subtitle", "status": "hit"})
                return PipelineOutput(
                    transcript=transcript,
                    audio=None,
                    source="bilibili_ai_subtitle",
                    attempts=attempts,
                )
            attempts.append(
                {
                    "source": "bilibili_ai_subtitle",
                    "status": "disabled" if not enable_bilibili_ai_subtitle else "miss",
                }
            )
            logger.info("no platform subtitle or Bilibili AI subtitle, fall back to ASR")

        try:
            audio_meta = await asyncio.wait_for(
                loop.run_in_executor(
                    None, lambda: self._downloader.download_audio(video_url, quality=quality)
                ),
                timeout=AUDIO_DOWNLOAD_TIMEOUT_SECONDS,
            )
            attempts.append(
                {
                    "source": "audio_download",
                    "status": "completed",
                    "provider": str((audio_meta.raw_info or {}).get("source") or audio_meta.platform or ""),
                }
            )
        except asyncio.TimeoutError as exc:
            raise BiliVideoError(
                f"audio download timed out after {AUDIO_DOWNLOAD_TIMEOUT_SECONDS}s",
                user_message="❌ 音频下载超时(视频较长或 B 站访问慢)",
                retryable=True,
            ) from exc

        if not prefer_subtitle and not force_asr:
            transcript, subtitle_status = await self._fetch_platform_subtitle(
                video_url, subtitle_langs
            )
            attempts.append(
                {
                    "source": "platform_subtitle",
                    "status": "hit" if transcript and transcript.has_content else subtitle_status,
                }
            )
            if transcript is None or not transcript.has_content:
                transcript = await self._fetch_bilibili_ai_subtitle(
                    video_url,
                    subtitle_langs=subtitle_langs,
                    enabled=enable_bilibili_ai_subtitle,
                )
                attempts.append(
                    {
                        "source": "bilibili_ai_subtitle",
                        "status": (
                            "hit"
                            if transcript and transcript.has_content
                            else "disabled" if not enable_bilibili_ai_subtitle else "miss"
                        ),
                    }
                )

        if transcript is None or not transcript.has_content:
            cancel_event = threading.Event()
            try:
                transcript = await asyncio.wait_for(
                    loop.run_in_executor(
                        None, self._transcriber.transcribe, audio_meta.file_path, cancel_event
                    ),
                    timeout=ASR_TIMEOUT_SECONDS,
                )
                attempts.append({"source": "bcut_asr", "status": "completed"})
            except asyncio.TimeoutError as exc:
                cancel_event.set()
                attempts.append({"source": "bcut_asr", "status": "timeout"})
                raise BiliVideoError(
                    f"ASR timed out after {ASR_TIMEOUT_SECONDS}s",
                    user_message="❌ 语音转写(ASR)超时(视频较长或转写服务繁忙)",
                ) from exc
            except asyncio.CancelledError:
                cancel_event.set()
                raise
            except TranscriptionError as exc:
                attempts.append({"source": "bcut_asr", "status": "failed"})
                logger.warning(f"ASR failed for {video_url}: {exc}")
                self.cleanup_audio(audio_meta)
                raise

        if transcript is None or not transcript.has_content:
            logger.warning(f"ASR completed without recognized speech for {video_url}")
            self.cleanup_audio(audio_meta)
            raise TranscriptionError(
                "BCut completed successfully but returned no recognized speech",
                user_message=(
                    "ℹ️ 未获取到可用字幕，语音识别已完成但未识别出语音。"
                    "可能是纯音乐、无旁白或人声不清晰的视频；当前无法仅凭画面生成视频内容总结。"
                ),
            )

        return PipelineOutput(
            transcript=transcript,
            audio=audio_meta,
            source="bcut_asr",
            attempts=attempts,
        )

    async def _fetch_platform_subtitle(
        self,
        video_url: str,
        langs: tuple[str, ...] | None,
    ) -> tuple[TranscriptResult | None, str]:
        try:
            transcript = await asyncio.wait_for(
                asyncio.get_running_loop().run_in_executor(
                    None,
                    lambda: self._downloader.download_subtitles(video_url, langs=langs),
                ),
                timeout=SUBTITLE_FETCH_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            logger.warning(
                f"platform subtitle fetch timed out after {SUBTITLE_FETCH_TIMEOUT_SECONDS}s; "
                "trying fallback transcript sources"
            )
            return None, "timeout"
        return transcript, "hit" if transcript and transcript.has_content else "miss"

    async def _fetch_bilibili_ai_subtitle(
        self,
        video_url: str,
        *,
        subtitle_langs: tuple[str, ...] | None,
        enabled: bool,
    ) -> TranscriptResult | None:
        if not enabled or self._http_client is None:
            return None
        return await get_bilibili_ai_subtitle(
            self._http_client, video_url, langs=subtitle_langs
        )

    @staticmethod
    def cleanup_audio(audio_meta: AudioDownloadResult | None) -> None:
        if not audio_meta or not audio_meta.file_path:
            return
        path = Path(audio_meta.file_path)
        try:
            if path.exists():
                path.unlink()
        except OSError as exc:
            logger.warning(f"audio cleanup failed: {exc}")
