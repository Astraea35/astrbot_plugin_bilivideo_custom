from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp import web

from bilivideo.core.config import PluginConfig
from bilivideo.core.exceptions import BiliVideoError
from bilivideo.llm.astrbot_provider import AstrbotProvider
from bilivideo.llm.openai_video import (
    OpenAIVideoProvider,
    OpenAIVideoSettings,
    VideoCapabilityError,
    resolve_openai_settings,
)
from bilivideo.summarize.video_media import VideoFrame, VideoMedia


ANSWER = "# 测试视频 - UP\n\n## 内容\n原生视频理解测试结果。"


@asynccontextmanager
async def fake_openai(*, client_rounds: bool = False, upload_status: int = 200, no_media: bool = False):
    records: list[tuple[str, object]] = []
    state = {"responses": 0}

    async def handle(request: web.Request) -> web.Response:
        if request.path == "/v1/files" and request.method == "POST":
            body = await request.read()
            records.append(("upload", (dict(request.headers), body)))
            if upload_status != 200:
                return web.json_response({"error": "unsupported"}, status=upload_status)
            return web.json_response({"id": "file-test"})
        if request.path == "/v1/files/file-test" and request.method == "DELETE":
            records.append(("delete", None))
            return web.Response(status=204)
        if request.path == "/v1/responses" and request.method == "POST":
            payload = await request.json()
            records.append(("response", payload))
            state["responses"] += 1
            if not client_rounds:
                return web.json_response({
                    "output_text": ANSWER,
                    "output": [
                        {"type": "video_read_call", "call_id": "hosted-1"},
                        {"type": "video_read_call_output", "call_id": "hosted-1", "output": (
                            "Media unavailable" if no_media else {"frames": [{"timestamp_seconds": 1}]}
                        )},
                    ],
                    "usage": {"input_tokens": 10},
                })
            if state["responses"] == 1:
                return web.json_response({
                    "output": [{
                        "type": "video_metadata_call",
                        "call_id": "meta-1",
                        "execution": "client",
                    }],
                    "usage": {"input_tokens": 1},
                })
            if state["responses"] == 2:
                return web.json_response({
                    "output": [{
                        "type": "video_read_call",
                        "call_id": "read-1",
                        "execution": "client",
                        "video_id": "bilivideo-local",
                        "status": "completed",
                        "start_seconds": 1,
                        "end_seconds": 2,
                        "modalities": ["frames", "audio"],
                        "frames": {"fps": 1, "size": {"width": 640, "height": 360}},
                    }],
                    "usage": {"input_tokens": 2},
                })
            return web.json_response({"output_text": ANSWER, "output": [], "usage": {"input_tokens": 3}})
        return web.json_response({"error": "not found"}, status=404)

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/v1"
    try:
        yield base, records
    finally:
        await runner.cleanup()


def test_resolve_openai_settings_uses_selected_astrbot_provider():
    selected = SimpleNamespace(
        provider_config={"type": "openai_chat_completion", "api_base": "https://proxy.example/v1/chat/completions"},
        get_model=lambda: "gpt-6.3-astra",
        get_current_key=lambda: "selected-key",
        request_headers={"X-Channel": "selected"},
    )
    provider = AstrbotProvider(SimpleNamespace(get_using_provider=lambda: selected))
    settings = resolve_openai_settings(provider)
    assert settings.api_base == "https://proxy.example/v1"
    assert settings.model == "gpt-6.3-astra"
    assert settings.headers["Authorization"] == "Bearer selected-key"
    assert settings.headers["X-Channel"] == "selected"
    assert "selected-key" not in repr(settings)


@pytest.mark.asyncio
async def test_openai_hosted_upload_response_and_delete(tmp_path):
    path = tmp_path / "video.mp4"
    path.write_bytes(b"video-bytes")
    async with fake_openai() as (base, records):
        provider = OpenAIVideoProvider(
            OpenAIVideoSettings(base, "key", "gpt-6.3-astra", {"Content-Type": "application/json"}), 5,
        )
        result = await provider.summarize(
            str(path),
            "summarize",
            PluginConfig(video_native_execution="server"),
        )
    assert result.text == ANSWER
    assert result.processing_mode == "openai_server"
    assert result.usage["video_read_results"] == 1
    upload_headers, _ = next(value for kind, value in records if kind == "upload")
    assert upload_headers["Content-Type"].startswith("multipart/form-data;")
    assert any(kind == "delete" for kind, _ in records)
    payload = next(value for kind, value in records if kind == "response")
    assert payload["tools"] == [{"type": "video_read", "execution": "server"}]
    content = payload["input"][0]["content"]
    assert content[0]["type"] == "input_video_reference"
    assert content[0]["file_id"] == "file-test"
    assert content[1]["text"] == "summarize"


class _FakeClientMedia:
    async def metadata(self, media):
        return {
            "duration_seconds": media.duration,
            "width": 1920,
            "height": 1080,
            "source_fps": 30,
            "has_audio": True,
        }

    async def read_frames(self, media, **kwargs):
        return (VideoFrame(1.0, "data:image/jpeg;base64," + base64.b64encode(b"frame").decode()),)

    async def read_audio(self, media, **kwargs):
        return "data:audio/wav;base64," + base64.b64encode(b"audio").decode()


@pytest.mark.asyncio
async def test_openai_client_roundtrip_returns_local_frames_and_audio(tmp_path):
    async with fake_openai(client_rounds=True) as (base, records):
        provider = OpenAIVideoProvider(OpenAIVideoSettings(base, "key", "gpt-6.3-astra"), 5)
        result = await provider.summarize(
            str(tmp_path / "unused.mp4"),
            "summarize",
            PluginConfig(video_native_execution="client", video_max_rounds=2),
            media=VideoMedia("unused.mp4", 12, "测试", width=1920, height=1080, source_fps=30),
            media_service=_FakeClientMedia(),
        )
    assert result.text == ANSWER
    assert result.processing_mode == "openai_client"
    assert result.usage["video_read_calls"] == 2
    assert result.usage["video_read_results"] == 1
    responses = [value for kind, value in records if kind == "response"]
    assert responses[0]["tools"] == [{"type": "video_read", "execution": "client"}]
    assert responses[0]["store"] is False
    assert responses[0]["include"] == ["reasoning.encrypted_content"]
    assert responses[1]["input"][-1]["type"] == "video_metadata_call_output"
    assert responses[2]["input"][-1]["type"] == "video_read_call_output"
    read_output = responses[2]["input"][-1]["output"]
    assert read_output["frames"][0]["image_url"].startswith("data:image/jpeg;base64,")
    assert read_output["audio"]["audio_url"].startswith("data:audio/wav;base64,")


@pytest.mark.asyncio
async def test_hosted_diagnostic_without_media_fails_and_removes_remote_file(tmp_path):
    path = tmp_path / "video.mp4"
    path.write_bytes(b"video")
    async with fake_openai(no_media=True) as (base, records):
        provider = OpenAIVideoProvider(OpenAIVideoSettings(base, "key", "test-model"), 5)
        with pytest.raises(VideoCapabilityError, match="no confirmed hosted video reads"):
            await provider.summarize(str(path), "test", PluginConfig(video_native_execution="server"))
    assert [kind for kind, _ in records] == ["upload", "response", "delete"]


@pytest.mark.asyncio
async def test_client_decode_failure_is_not_a_successful_read():
    class FailedMedia(_FakeClientMedia):
        async def read_frames(self, media, **kwargs):
            raise BiliVideoError("local extraction failed")

    async with fake_openai(client_rounds=True) as (base, records):
        provider = OpenAIVideoProvider(OpenAIVideoSettings(base, "key", "test-model"), 5)
        with pytest.raises(VideoCapabilityError, match="no client media supplied"):
            await provider.summarize(
                "unused.mp4", "test", PluginConfig(video_native_execution="client"),
                media=VideoMedia("unused.mp4", 12, "test"), media_service=FailedMedia(),
            )
    last = [payload for kind, payload in records if kind == "response"][-1]
    assert isinstance(last["input"][-1]["output"], str)


@pytest.mark.asyncio
async def test_openai_server_capability_error_is_not_reported_as_auth_failure(tmp_path):
    path = tmp_path / "video.mp4"
    path.write_bytes(b"video")
    async with fake_openai(upload_status=404) as (base, _):
        provider = OpenAIVideoProvider(OpenAIVideoSettings(base, "key", "gpt-6.3-astra"), 5)
        with pytest.raises(VideoCapabilityError) as caught:
            await provider.summarize(str(path), "summarize", PluginConfig(video_native_execution="server"))
    assert "不支持" in caught.value.user_message
