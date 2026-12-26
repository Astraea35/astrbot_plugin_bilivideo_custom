"""OpenAI Responses video understanding transports.

The provider supports both hosted reads (the API reads an uploaded file) and
client reads (the plugin answers the model's video metadata and segment
requests with local FFmpeg output).  It deliberately uses the selected
AstrBot provider configuration instead of introducing a second API-key store.
"""

from __future__ import annotations

import asyncio
import mimetypes
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote, urlsplit

import aiohttp

from ..core.config import PluginConfig
from ..core.exceptions import BiliVideoError
from ..core.logging import get_logger
from .astrbot_provider import AstrbotProvider
from .gemini_video import NativeVideoResult, VideoCapabilityError

logger = get_logger("BiliVideo/OpenAIVideo")

_CAPABILITY_STATUSES = {400, 404, 405, 415, 422, 501}
_AUTH_STATUSES = {401, 403}
_RETRYABLE_STATUSES = {408, 409, 425, 429}
_MAX_CLIENT_READS = 24
_MAX_CLIENT_FRAMES = 96
_MAX_CLIENT_AUDIO_SECONDS = 1800.0
_MAX_CLIENT_INLINE_ITEM_BYTES = 50 * 1024 * 1024
_MAX_CLIENT_INLINE_TOTAL_BYTES = 512 * 1024 * 1024


@dataclass(frozen=True)
class OpenAIVideoSettings:
    api_base: str
    api_key: str = field(repr=False)
    model: str
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    proxy: str = field(default="", repr=False)


def _unwrap_provider(provider: object) -> object:
    return getattr(provider, "primary", provider)


def _normalize_api_base(raw_base: str) -> str:
    base = raw_base.strip().rstrip("/")
    for suffix in ("/chat/completions", "/responses", "/v1beta", "/v1"):
        if base.lower().endswith(suffix):
            base = base[: -len(suffix)].rstrip("/")
            if suffix in {"/v1beta", "/v1"}:
                break
    if not re.search(r"/v\d+(?:beta)?$", base, re.IGNORECASE):
        base += "/v1"
    return base


def resolve_openai_settings(provider: object) -> OpenAIVideoSettings:
    """Resolve an OpenAI-compatible Responses endpoint from AstrBot."""

    provider = _unwrap_provider(provider)
    if not isinstance(provider, AstrbotProvider):
        raise VideoCapabilityError(
            "native OpenAI endpoint unavailable",
            user_message="当前渠道未配置可用的 OpenAI 原生视频接口",
        )
    selected = provider.get_provider()
    raw = getattr(selected, "provider_config", {})
    provider_type = str(raw.get("type") or "").lower()
    base_value = str(raw.get("api_base") or "")
    if "openai" not in provider_type and "openai" not in base_value.lower():
        raise VideoCapabilityError(
            "native OpenAI endpoint unavailable",
            user_message="当前渠道不是 OpenAI 兼容提供者，无法使用原生视频理解",
        )
    model = str(selected.get_model() or "").strip()
    key = str(selected.get_current_key() or "").strip()
    if not model or not key:
        raise VideoCapabilityError(
            "missing OpenAI credentials or model",
            user_message="视频理解的 OpenAI 接口密钥或模型未配置",
        )
    base = _normalize_api_base(base_value or "https://api.openai.com/v1")
    parsed = urlsplit(base)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
        or parsed.username
    ):
        raise VideoCapabilityError(
            "invalid OpenAI base URL",
            user_message="OpenAI 原生视频接口地址格式无效",
        )
    headers = dict(getattr(selected, "request_headers", {}) or {})
    if not any(name.lower() == "authorization" for name in headers):
        headers["Authorization"] = f"Bearer {key}"
    return OpenAIVideoSettings(
        api_base=base,
        api_key=key,
        model=model,
        headers=headers,
        proxy=str(raw.get("proxy") or ""),
    )


def _response_output(response: Mapping[str, Any]) -> list[dict[str, Any]]:
    output = response.get("output", [])
    if not isinstance(output, list):
        return []
    return [item for item in output if isinstance(item, dict)]


def _response_text(response: Mapping[str, Any]) -> str:
    direct = response.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    parts: list[str] = []
    for item in _response_output(response):
        if item.get("type") not in {"message", "output_text"}:
            continue
        content = item.get("content", [])
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") in {"output_text", "text"} and isinstance(part.get("text"), str):
                    parts.append(part["text"])
        elif isinstance(item.get("text"), str):
            parts.append(item["text"])
    return "\n".join(part.strip() for part in parts if part.strip()).strip()


def _call_type(item: Mapping[str, Any]) -> str:
    return str(item.get("type") or "")


def _has_media_read(item: Mapping[str, Any]) -> bool:
    """Metadata and diagnostic strings do not count as a video read."""
    output = item.get("output")
    if not isinstance(output, Mapping) or item.get("status") not in (None, "completed"):
        return False
    frames = output.get("frames")
    audio = output.get("audio")
    return (
        isinstance(audio, Mapping) and isinstance(audio.get("start_seconds"), (int, float))
    ) or (
        isinstance(frames, list) and any(
            isinstance(frame, Mapping) and isinstance(frame.get("timestamp_seconds"), (int, float))
            for frame in frames
        )
    )


class OpenAIVideoProvider:
    """Responses API provider for hosted and client-side video reads."""

    def __init__(self, settings: OpenAIVideoSettings, timeout: float) -> None:
        self.settings = settings
        self.timeout = max(10.0, float(timeout))

    def _url(self, path: str) -> str:
        return f"{self.settings.api_base.rstrip('/')}/{path.lstrip('/')}"

    async def _json(
        self,
        session: aiohttp.ClientSession,
        method: str,
        path: str,
        *,
        allow_empty: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        try:
            async with session.request(
                method,
                self._url(path),
                proxy=self.settings.proxy or None,
                allow_redirects=False,
                **kwargs,
            ) as response:
                if response.status not in {200, 201, 202, 204}:
                    if response.status in _CAPABILITY_STATUSES:
                        raise VideoCapabilityError(
                            f"OpenAI video endpoint HTTP {response.status}",
                            user_message="当前中转站或模型不支持 OpenAI 原生视频接口",
                        )
                    if response.status in _AUTH_STATUSES:
                        raise BiliVideoError(
                            f"OpenAI video authentication HTTP {response.status}",
                            user_message="OpenAI 原生视频接口认证失败，请检查中转站密钥或渠道配置",
                        )
                    if response.status in _RETRYABLE_STATUSES:
                        raise BiliVideoError(
                            f"OpenAI video temporary HTTP {response.status}",
                            user_message=f"OpenAI 原生视频接口暂时不可用（HTTP {response.status}）",
                        )
                    raise BiliVideoError(
                        f"OpenAI video endpoint HTTP {response.status}",
                        user_message=f"OpenAI 原生视频接口请求失败（HTTP {response.status}）",
                    )
                if response.status == 204 and allow_empty:
                    return {}
                try:
                    value = await response.json(content_type=None)
                except (TypeError, ValueError) as exc:
                    raise VideoCapabilityError(
                        "invalid OpenAI video response",
                        user_message="OpenAI 原生视频接口返回了无法识别的结果",
                    ) from exc
                if not isinstance(value, dict):
                    raise VideoCapabilityError(
                        "invalid OpenAI video response",
                        user_message="OpenAI 原生视频接口返回了无法识别的结果",
                    )
                return value
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise BiliVideoError(
                "OpenAI video network failure",
                user_message="OpenAI 原生视频接口连接失败或请求超时",
            ) from exc

    async def _upload(self, session: aiohttp.ClientSession, path: Path) -> str:
        mime_type = mimetypes.guess_type(path.name)[0] or "video/mp4"
        form = aiohttp.FormData()
        form.add_field("purpose", "user_data")
        with path.open("rb") as stream:
            form.add_field("file", stream, filename=path.name, content_type=mime_type)
            body = await self._json(session, "POST", "files", data=form)
        file_id = body.get("id") or body.get("file_id")
        if not isinstance(file_id, str) or not file_id.strip():
            raise VideoCapabilityError(
                "invalid OpenAI uploaded file",
                user_message="中转站没有返回可用的视频文件编号",
            )
        return file_id.strip()

    async def _delete_file(self, session: aiohttp.ClientSession, file_id: str) -> None:
        try:
            await self._json(
                session,
                "DELETE",
                f"files/{quote(file_id, safe='')}",
                allow_empty=True,
            )
        except (BiliVideoError, VideoCapabilityError):
            logger.warning("OpenAI remote video deletion was not confirmed")

    def _tools(self, execution: str) -> list[dict[str, str]]:
        return [{"type": "video_read", "execution": execution}]

    async def _hosted(self, session: aiohttp.ClientSession, path: Path, prompt: str) -> NativeVideoResult:
        file_id = await self._upload(session, path)
        try:
            response = await self._json(
                session,
                "POST",
                "responses",
                json={
                    "model": self.settings.model,
                    "tools": self._tools("server"),
                    "input": [
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "input_video_reference",
                                    "execution": "server",
                                    "file_id": file_id,
                                },
                                {"type": "input_text", "text": prompt},
                            ],
                        }
                    ],
                    "store": False,
                },
            )
            output = _response_output(response)
            call_ids = {item["call_id"] for item in output
                        if _call_type(item) == "video_read_call" and isinstance(item.get("call_id"), str)}
            successful = sum(
                _has_media_read(item) for item in output
                if _call_type(item) == "video_read_call_output"
                and isinstance(item.get("call_id"), str) and item["call_id"] in call_ids
            )
            if not successful:
                raise VideoCapabilityError(
                    "no confirmed hosted video reads",
                    user_message="原生视频 Server 未返回可确认的画面或音频读取结果",
                )
            text = _response_text(response)
            if not text:
                raise BiliVideoError(
                    "empty OpenAI hosted video output",
                    user_message="OpenAI 原生视频模型没有返回总结内容",
                )
            usage = dict(response.get("usage") or {})
            usage.update(video_read_calls=len(call_ids), video_read_results=successful)
            return NativeVideoResult(text, "openai_server", usage=usage)
        finally:
            await self._delete_file(session, file_id)

    @staticmethod
    def _number(value: Any, default: float) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return default
        return number if number == number and number not in {float("inf"), float("-inf")} else default

    @staticmethod
    def _size(value: Any, fallback: int) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = fallback
        return max(320, min(1920, number))

    @staticmethod
    def _crop_pixels(value: Any) -> tuple[float, float, float, float] | None:
        if isinstance(value, Mapping):
            raw = (value.get("x"), value.get("y"), value.get("width"), value.get("height"))
        elif isinstance(value, (list, tuple)) and len(value) == 4:
            raw = tuple(value)
        else:
            return None
        try:
            x, y, width, height = (float(item) for item in raw)
        except (TypeError, ValueError):
            return None
        if min(x, y) < 0 or min(width, height) <= 0:
            return None
        return x, y, width, height

    @staticmethod
    def _inline_size(value: Any) -> int:
        if not isinstance(value, str):
            return 0
        return len(value.encode("utf-8"))

    @staticmethod
    def _as_openai_image_url(value: str) -> str:
        if value.startswith("[image omitted]"):
            return "data:image/jpeg;base64," + value.removeprefix("[image omitted]")
        return value

    @staticmethod
    def _diagnostic_output(
        call_id: str,
        message: str,
        *,
        compression: Any = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "type": "video_read_call_output",
            "execution": "client",
            "call_id": call_id,
            "status": "completed",
            "output": message,
        }
        if compression is not None:
            result["compression"] = compression
        return result

    async def _client_call_output(
        self,
        call: Mapping[str, Any],
        *,
        media: Any,
        media_service: Any,
        config: PluginConfig,
        counters: dict[str, float],
    ) -> dict[str, Any]:
        call_id = str(call.get("call_id") or "")
        if not call_id:
            raise VideoCapabilityError(
                "client video call missing call_id",
                user_message="中转站返回的客户端视频请求缺少调用编号",
            )
        if _call_type(call) == "video_metadata_call":
            metadata = await media_service.metadata(media)
            return {
                "type": "video_metadata_call_output",
                "execution": "client",
                "call_id": call_id,
                "output": metadata,
            }

        if _call_type(call) != "video_read_call":
            raise VideoCapabilityError(
                "unsupported client video call",
                user_message="中转站返回了插件无法处理的视频读取请求",
            )
        duration = float(getattr(media, "duration", 0) or 0)
        start = max(0.0, self._number(call.get("start_seconds"), 0.0))
        end = min(duration, self._number(call.get("end_seconds"), duration))
        if end <= start:
            raise BiliVideoError("invalid client video interval", user_message="模型请求的视频时间范围无效")
        modalities = call.get("modalities")
        modalities = {str(value) for value in modalities} if isinstance(modalities, list) else {"frames"}
        output: dict[str, Any] = {}
        inline_bytes = 0
        compression = call.get("compression")

        def diagnostic(message: str) -> dict[str, Any]:
            return self._diagnostic_output(call_id, message, compression=compression)

        if "frames" in modalities:
            frames_spec = call.get("frames")
            frames_spec = frames_spec if isinstance(frames_spec, Mapping) else {}
            fps = max(0.1, min(8.0, self._number(frames_spec.get("fps"), 1.0)))
            width = self._size((frames_spec.get("size") or {}).get("width") if isinstance(frames_spec.get("size"), Mapping) else None, min(config.video_frame_width, 1280))
            crop = self._crop_pixels(frames_spec.get("crop"))
            count = max(1, min(96, int((end - start) * fps + 0.999)))
            frame_budget = max(1, min(_MAX_CLIENT_FRAMES, int(config.video_frame_count)))
            if counters["frames"] + count > frame_budget:
                raise BiliVideoError(
                    "client frame budget exceeded",
                    user_message="原生视频读取请求超过本地画面预算",
                )
            try:
                frame_items = await media_service.read_frames(
                    media,
                    start_seconds=start,
                    end_seconds=end,
                    fps=fps,
                    width=width,
                    crop_pixels=crop,
                )
            except BiliVideoError:
                return diagnostic("当前时间段的画面无法读取，请请求更短的时间范围")
            counters["frames"] += len(frame_items)
            frames: list[dict[str, Any]] = []
            for frame in frame_items:
                image_url = self._as_openai_image_url(frame.image_url)
                item_size = self._inline_size(image_url)
                if item_size > _MAX_CLIENT_INLINE_ITEM_BYTES:
                    return diagnostic("画面数据过大，请请求更短的时间范围或更低的分辨率")
                inline_bytes += item_size
                if counters["inline_bytes"] + inline_bytes >= _MAX_CLIENT_INLINE_TOTAL_BYTES:
                    return diagnostic("本次读取数据过大，请请求更短的时间范围")
                frames.append({
                    "timestamp_seconds": frame.timestamp,
                    "image_url": image_url,
                })
            if frames:
                output["frames"] = frames

        if "audio" in modalities and getattr(media, "has_audio", True):
            audio_seconds = min(end - start, _MAX_CLIENT_AUDIO_SECONDS - counters["audio_seconds"])
            if audio_seconds <= 0:
                raise BiliVideoError(
                    "client audio budget exceeded",
                    user_message="原生视频读取请求超过本地音频预算",
                )
            try:
                audio_url = await media_service.read_audio(
                    media,
                    start_seconds=start,
                    duration=audio_seconds,
                )
            except BiliVideoError:
                return diagnostic("当前时间段的音频无法读取，请请求更短的时间范围")
            item_size = self._inline_size(audio_url)
            if item_size > _MAX_CLIENT_INLINE_ITEM_BYTES:
                return diagnostic("音频数据过大，请请求更短的时间范围")
            inline_bytes += item_size
            if counters["inline_bytes"] + inline_bytes >= _MAX_CLIENT_INLINE_TOTAL_BYTES:
                return diagnostic("本次读取数据过大，请请求更短的时间范围")
            counters["audio_seconds"] += audio_seconds
            output["audio"] = {"start_seconds": start, "audio_url": audio_url}

        counters["inline_bytes"] += inline_bytes
        result = {
            "type": "video_read_call_output",
            "execution": "client",
            "call_id": call_id,
            "status": "completed",
            "output": output or "未请求可用的画面或音频",
        }
        if compression is not None:
            result["compression"] = compression
        return result

    async def _client(
        self,
        session: aiohttp.ClientSession,
        media: Any,
        media_service: Any,
        prompt: str,
        config: PluginConfig,
    ) -> NativeVideoResult:
        video_id = "bilivideo-local"
        tools = self._tools("client")
        history: list[dict[str, Any]] = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_video_reference",
                        "execution": "client",
                        "video_id": video_id,
                    },
                    {"type": "input_text", "text": prompt},
                ],
            }
        ]
        counters = {"reads": 0.0, "frames": 0.0, "audio_seconds": 0.0, "inline_bytes": 0.0}
        max_rounds = max(1, min(6, int(config.video_max_rounds)))
        successful_reads = 0
        # A round is a model read turn; allow one final response after the
        # last turn has returned its requested media.
        for round_index in range(max_rounds + 1):
            response = await self._json(
                session,
                "POST",
                "responses",
                json={
                    "model": self.settings.model,
                    "tools": tools,
                    "input": history,
                    "store": False,
                    "include": ["reasoning.encrypted_content"],
                },
            )
            output = _response_output(response)
            calls = [
                item for item in output if _call_type(item) in {"video_metadata_call", "video_read_call"}
            ]
            if not calls:
                if not successful_reads:
                    raise VideoCapabilityError(
                        "no client media supplied",
                        user_message="原生视频 Client 未读取到画面或音频",
                    )
                text = _response_text(response)
                if not text:
                    raise BiliVideoError(
                        "empty OpenAI client video output",
                        user_message="OpenAI 客户端视频模型没有返回总结内容",
                    )
                usage = dict(response.get("usage") or {})
                usage.update(
                    video_read_calls=int(counters["reads"]),
                    video_read_results=successful_reads,
                    video_client_frames=int(counters["frames"]),
                    video_client_audio_seconds=round(counters["audio_seconds"], 3),
                    video_client_inline_bytes=int(counters["inline_bytes"]),
                )
                return NativeVideoResult(text, "openai_client", usage=usage)
            if round_index == max_rounds:
                break
            if counters["reads"] + len(calls) > _MAX_CLIENT_READS:
                raise BiliVideoError(
                    "client video read budget exceeded",
                    user_message="原生视频读取次数超过本地预算",
                )
            history.extend(output)
            for call in calls:
                counters["reads"] += 1
                item = await self._client_call_output(
                    call, media=media, media_service=media_service, config=config, counters=counters,
                )
                history.append(item)
                if _call_type(item) == "video_read_call_output" and _has_media_read(item):
                    successful_reads += 1
        raise BiliVideoError(
            "client video read rounds exceeded",
            user_message="原生视频读取轮数超过限制，已停止继续读取",
        )

    async def summarize(
        self,
        file_path: str,
        prompt: str,
        config: PluginConfig,
        *,
        media: Any | None = None,
        media_service: Any | None = None,
    ) -> NativeVideoResult:
        execution = config.video_native_execution
        if execution == "auto":
            execution = "server"
        # aiohttp sets the correct type for JSON versus multipart file uploads.
        headers = {name: value for name, value in self.settings.headers.items() if name.lower() != "content-type"}
        if not any(name.lower() == "authorization" for name in headers):
            headers["Authorization"] = f"Bearer {self.settings.api_key}"
        try:
            async with aiohttp.ClientSession(
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=self.timeout),
            ) as session:
                if execution == "client":
                    if media is None or media_service is None:
                        raise VideoCapabilityError(
                            "client media service unavailable",
                            user_message="客户端视频理解缺少本地媒体服务",
                        )
                    return await asyncio.wait_for(
                        self._client(session, media, media_service, prompt, config),
                        timeout=self.timeout,
                    )
                path = Path(file_path)
                if not path.is_file():
                    raise BiliVideoError("video file missing", user_message="本地视频文件不存在")
                if path.stat().st_size > config.video_max_size_mb * 1024 * 1024:
                    raise BiliVideoError("video size limit", user_message="视频超过视频理解的文件大小上限")
                return await asyncio.wait_for(
                    self._hosted(session, path, prompt),
                    timeout=self.timeout,
                )
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise BiliVideoError(
                "OpenAI video network failure",
                user_message="OpenAI 原生视频接口连接失败或请求超时",
            ) from exc
