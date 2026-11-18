"""End-to-end orchestrator test using stub HTTP / pipeline / LLM."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from bilivideo.core.config import PluginConfig
from bilivideo.coolapk import CoolapkPost
from bilivideo.core.exceptions import BiliVideoError, LLMError
from bilivideo.core.types import (
    AudioDownloadResult,
    TranscriptResult,
    TranscriptSegment,
    VideoInfo,
)
from bilivideo.summarize.orchestrator import SummaryOrchestrator
from bilivideo.llm.astrbot_provider import AstrbotProvider
from bilivideo.summarize.relevance import (
    summary_conflicts_with_transcript,
    title_conflicts_with_text,
)
from bilivideo.transcription.pipeline import PipelineOutput
from bilivideo.zhihu import ZhihuPost


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["coolapk", "zhihu"])
async def test_post_summary_uses_selected_platform_without_model_override(platform) -> None:
    generate = AsyncMock(return_value="内容摘要")
    context = SimpleNamespace(llm_generate=generate)
    selected = AstrbotProvider(context, "selected")
    orch = SummaryOrchestrator(
        config=PluginConfig.from_mapping({f"{platform}_summary_model": "removed"}),
        llm=AstrbotProvider(None), coolapk_llm=selected, zhihu_llm=selected,
        pipeline=object(), http_client=object(),
    )
    if platform == "coolapk":
        post = CoolapkPost(feed_id="123", url="https://www.coolapk.com/feed/123", images=("image",))
        note = await orch.generate_coolapk(post)
    else:
        post = ZhihuPost(
            content_type="answer", content_id="123", title="标题", author="作者",
            content="正文", source_url="https://www.zhihu.com/question/42/answer/123", images=("image",),
        )
        note = await orch.generate_zhihu(post)
    assert "内容摘要" in note.markdown
    assert generate.await_args.kwargs["chat_provider_id"] == "selected"
    assert generate.await_args.kwargs["image_urls"] == ["image"]
    assert generate.await_args.kwargs["session_id"] == f"BiliVideo_{platform}"
    assert "model" not in generate.await_args.kwargs

# ──────────────────────── stubs ────────────────────────


class _StubLLM:
    def __init__(self, response: str = "# 视频标题 - UP\n\n## 章节A\n要点 *Content-[02:30]*\n") -> None:
        self.response = response
        self.calls: list[str] = []

    async def chat(self, prompt: str, *, session_id: str | None = None) -> str:
        self.calls.append(prompt)
        return self.response


class _ErrorLLM:
    async def chat(self, prompt: str, *, session_id: str | None = None) -> str:
        raise LLMError("boom")


class _FailOnceLLM:
    def __init__(self) -> None:
        self.calls = 0

    async def chat(self, prompt: str, *, session_id: str | None = None) -> str:
        self.calls += 1
        if self.calls == 1:
            raise LLMError("temporary failure")
        return "# recovered"


class _StubPipeline:
    def __init__(self, output: PipelineOutput, *, raise_exc: Exception | None = None) -> None:
        self.output = output
        self.raise_exc = raise_exc
        self.fetch_calls = 0
        self.cleanup_calls: list[Any] = []

    async def fetch(self, video_url: str, **kwargs: Any) -> PipelineOutput:
        self.fetch_calls += 1
        if self.raise_exc:
            raise self.raise_exc
        return self.output

    def cleanup_audio(self, audio: Any) -> None:
        self.cleanup_calls.append(audio)


_GAME_TITLE = "7.1周年庆限定五星自选+常驻五星自选推荐"
_FOOD_TEXT = "贵州美食锅巴糍粑蛋包洋芋折耳根和豆豉火锅令人回味。" * 12
_GAME_TEXT = "周年庆限定五星自选推荐，常驻五星自选角色分析和抽取建议。" * 12
_FOOD_NOTE = "# 7.1周年庆限定五星自选+常驻五星自选推荐 - 美食博主\n\n" + _FOOD_TEXT
_GAME_NOTE = "# 7.1周年庆限定五星自选+常驻五星自选推荐 - 一诚xy\n\n" + _GAME_TEXT


def _transcript(text: str) -> TranscriptResult:
    return TranscriptResult(
        language="ai-zh",
        full_text=text,
        segments=(TranscriptSegment(start=0, end=30, text=text),),
    )


def test_relevance_guard_catches_unrelated_food_summary() -> None:
    assert title_conflicts_with_text(_GAME_TITLE, _FOOD_TEXT)
    assert not title_conflicts_with_text(_GAME_TITLE, _GAME_TEXT)
    assert summary_conflicts_with_transcript(_GAME_TEXT, _FOOD_NOTE)
    assert not summary_conflicts_with_transcript(_GAME_TEXT, _GAME_NOTE)
    assert not title_conflicts_with_text("今天真开心", _FOOD_TEXT)


@pytest.mark.asyncio
async def test_unrelated_subtitle_falls_back_to_audio_asr(monkeypatch) -> None:
    info = VideoInfo(bvid="BV1xx411c7mD", title=_GAME_TITLE, owner_name="一诚xy")
    _patch_get_video_info(monkeypatch, info)
    audio = AudioDownloadResult(
        file_path="/tmp/game.mp3", title=_GAME_TITLE, duration=30,
        cover_url=None, platform="bilibili", video_id=info.bvid,
    )

    class _RetryPipeline(_StubPipeline):
        async def fetch(self, video_url: str, **kwargs: Any) -> PipelineOutput:
            self.fetch_calls += 1
            if kwargs.get("force_asr"):
                return PipelineOutput(_transcript(_GAME_TEXT), audio)
            return PipelineOutput(_transcript(_FOOD_TEXT), None)

    pipeline = _RetryPipeline(PipelineOutput(_transcript(_FOOD_TEXT), None))
    llm = _StubLLM(_GAME_NOTE)
    orch = SummaryOrchestrator(
        config=PluginConfig.from_mapping({}), llm=llm,
        pipeline=pipeline, http_client=_StubHTTP(),  # type: ignore[arg-type]
    )
    result = await orch.generate(f"https://www.bilibili.com/video/{info.bvid}")

    assert result.used_subtitle is False
    assert pipeline.fetch_calls == 2
    assert len(llm.calls) == 1
    assert _GAME_TEXT in llm.calls[0]
    assert pipeline.cleanup_calls == [audio]


@pytest.mark.asyncio
async def test_unrelated_llm_answer_is_not_cached(monkeypatch) -> None:
    info = VideoInfo(bvid="BV1xx411c7mD", title=_GAME_TITLE, owner_name="一诚xy")
    _patch_get_video_info(monkeypatch, info)
    audio = AudioDownloadResult(
        file_path="/tmp/game.mp3", title=_GAME_TITLE, duration=30,
        cover_url=None, platform="bilibili", video_id=info.bvid,
    )

    class _RetryPipeline(_StubPipeline):
        async def fetch(self, video_url: str, **kwargs: Any) -> PipelineOutput:
            self.fetch_calls += 1
            if kwargs.get("force_asr"):
                return PipelineOutput(_transcript(_GAME_TEXT), audio)
            return self.output

    pipeline = _RetryPipeline(PipelineOutput(_transcript(_GAME_TEXT), None))
    llm = _StubLLM(_FOOD_NOTE)
    orch = SummaryOrchestrator(
        config=PluginConfig.from_mapping({}), llm=llm,
        pipeline=pipeline, http_client=_StubHTTP(),  # type: ignore[arg-type]
    )

    with pytest.raises(BiliVideoError, match="summary does not match"):
        await orch.generate(f"https://www.bilibili.com/video/{info.bvid}")
    assert len(llm.calls) == 4
    assert pipeline.fetch_calls == 2
    assert await orch._cache.get(orch.cache_key(info.bvid)) is None


@pytest.mark.asyncio
async def test_summary_retries_until_content_matches(monkeypatch) -> None:
    info = VideoInfo(bvid="BV1xx411c7mD", title=_GAME_TITLE, owner_name="一诚xy")
    _patch_get_video_info(monkeypatch, info)
    audio = AudioDownloadResult(
        file_path="/tmp/game.mp3", title=_GAME_TITLE, duration=30,
        cover_url=None, platform="bilibili", video_id=info.bvid,
    )
    pipeline = _StubPipeline(PipelineOutput(_transcript(_GAME_TEXT), audio))

    class _EventuallyCorrectLLM(_StubLLM):
        async def chat(self, prompt: str, *, session_id: str | None = None) -> str:
            self.calls.append(prompt)
            if len(self.calls) < 4:
                return _FOOD_NOTE
            return _GAME_NOTE

    llm = _EventuallyCorrectLLM()
    orch = SummaryOrchestrator(
        config=PluginConfig.from_mapping({}), llm=llm,
        pipeline=pipeline, http_client=_StubHTTP(),  # type: ignore[arg-type]
    )

    result = await orch.generate(f"https://www.bilibili.com/video/{info.bvid}")

    assert result.markdown == _GAME_NOTE
    assert len(llm.calls) == 4


@pytest.mark.asyncio
async def test_off_topic_persistent_cache_is_discarded(monkeypatch, tmp_path) -> None:
    info = VideoInfo(bvid="BV1xx411c7mD", title=_GAME_TITLE, owner_name="一诚xy")
    _patch_get_video_info(monkeypatch, info)
    pipeline = _StubPipeline(PipelineOutput(_transcript(_GAME_TEXT), None))
    llm = _StubLLM(_GAME_NOTE)
    orch = SummaryOrchestrator(
        config=PluginConfig.from_mapping({}), llm=llm,
        pipeline=pipeline, http_client=_StubHTTP(),  # type: ignore[arg-type]
        data_dir=str(tmp_path),
    )
    from bilivideo.summarize.orchestrator import NoteResult

    await orch._set_persistent_cache(orch.cache_key(info.bvid), NoteResult(_FOOD_NOTE, info, True))
    result = await orch.generate(f"https://www.bilibili.com/video/{info.bvid}")
    assert result.markdown == _GAME_NOTE
    assert pipeline.fetch_calls == 1
    assert len(llm.calls) == 1


@dataclass
class _StubHTTP:
    """No-op HTTP client stub. The orchestrator only calls `get_video_info`
    on it via the api.endpoints helper, which we monkeypatch separately.
    """

    cookies: dict[str, str] = None  # type: ignore[assignment]


# ──────────────────────── fixtures ────────────────────────


def _make_pipeline_output(*, with_audio: bool = False) -> PipelineOutput:
    transcript = TranscriptResult(
        language="zh",
        full_text="hello world",
        segments=(
            TranscriptSegment(start=0, end=5, text="hello"),
            TranscriptSegment(start=5, end=10, text="world"),
        ),
    )
    audio = (
        AudioDownloadResult(
            file_path="/tmp/x.mp3",
            title="测试视频",
            duration=30.0,
            cover_url=None,
            platform="bilibili",
            video_id="BV1xx411c7mD",
            raw_info={"tags": ["python", "教程"]},
        )
        if with_audio
        else None
    )
    return PipelineOutput(transcript=transcript, audio=audio)


def _patch_get_video_info(monkeypatch, info: VideoInfo | None) -> None:
    async def _stub(http, bvid):
        if info is None:
            from bilivideo.core.exceptions import BiliVideoError

            raise BiliVideoError("not found")
        return info

    monkeypatch.setattr(
        "bilivideo.summarize.orchestrator.get_video_info", _stub
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("cached_at", ["none", "memory", "disk", "legacy"])
async def test_kimi_parenting_subtitle_or_cache_is_replaced_with_audio(monkeypatch, tmp_path, cached_at):
    from bilivideo.summarize.orchestrator import NoteResult
    from tests.test_summary_relevance import KIMI_TITLE, PARENTING, TECH

    info = VideoInfo(bvid="BV17BHA68Egy", title=KIMI_TITLE, owner_name="橘鸦Juya")
    _patch_get_video_info(monkeypatch, info)
    audio = AudioDownloadResult("/tmp/kimi.mp3", KIMI_TITLE, 350, None, "bilibili", info.bvid)
    note = f"# {KIMI_TITLE} - {info.owner_name}\n\n{TECH}"

    class _KimiPipeline(_StubPipeline):
        async def fetch(self, video_url, **kwargs):
            self.fetch_calls += 1
            return PipelineOutput(_transcript(TECH), audio) if kwargs.get("force_asr") else self.output

    pipeline = _KimiPipeline(PipelineOutput(_transcript(PARENTING), None))
    llm = _StubLLM(note)
    orch = SummaryOrchestrator(
        config=PluginConfig.from_mapping({}), llm=llm, pipeline=pipeline,
        http_client=_StubHTTP(), data_dir=str(tmp_path),
    )
    if cached_at != "none":
        # Even a copied, correct title must not legitimize unrelated body text.
        wrong = NoteResult(f"# {KIMI_TITLE}\n\n{PARENTING}", info, True)
        await orch._set_persistent_cache(orch.cache_key(info.bvid), wrong)
        if cached_at == "memory":
            await orch._cache.set(orch.cache_key(info.bvid), wrong)
        if cached_at == "legacy":
            # Old output is invalidated even if its topic is otherwise correct.
            def legacy(data):
                data["entries"][orch.cache_key(info.bvid)].pop("version")
                data["entries"][orch.cache_key(info.bvid)]["markdown"] = note
            await orch._persistent_cache.mutate(legacy)

    result = await orch.generate(info.url)
    assert result.markdown == note
    assert not result.used_subtitle
    assert pipeline.fetch_calls == 2
    assert len(llm.calls) == 1
    assert PARENTING not in llm.calls[0]
    assert TECH in llm.calls[0]
    assert pipeline.cleanup_calls == [audio]
    saved = (await orch._persistent_cache.read())["entries"][orch.cache_key(info.bvid)]
    assert saved["markdown"] == note
    assert saved["version"] == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["asr_error", "wrong_audio"])
async def test_rejected_subtitle_is_not_retained_when_asr_fails(monkeypatch, failure):
    from tests.test_summary_relevance import KIMI_TITLE, PARENTING

    info = VideoInfo(bvid="BV17BHA68Egy", title=KIMI_TITLE)
    _patch_get_video_info(monkeypatch, info)
    audio = AudioDownloadResult("/tmp/kimi.mp3", KIMI_TITLE, 350, None, "bilibili", info.bvid)

    class _FailedASR(_StubPipeline):
        async def fetch(self, video_url, **kwargs):
            self.fetch_calls += 1
            if kwargs.get("force_asr"):
                if failure == "asr_error":
                    raise BiliVideoError("ASR unavailable")
                return PipelineOutput(_transcript(PARENTING), audio)
            return self.output

    pipeline = _FailedASR(PipelineOutput(_transcript(PARENTING), None))
    llm = _StubLLM()
    orch = SummaryOrchestrator(
        config=PluginConfig.from_mapping({}), llm=llm, pipeline=pipeline, http_client=_StubHTTP(),
    )
    with pytest.raises(BiliVideoError):
        await orch.generate(info.url)
    assert not llm.calls
    assert await orch._transcript_cache.get(info.bvid) is None
    assert await orch._cache.get(orch.cache_key(info.bvid)) is None
    if failure == "wrong_audio":
        assert pipeline.cleanup_calls == [audio]


@pytest.mark.asyncio
@pytest.mark.parametrize("cached_at", ["none", "memory", "disk"])
async def test_apple_leech_subtitle_and_disclaimed_cache_are_replaced(monkeypatch, tmp_path, cached_at):
    from bilivideo.summarize.orchestrator import NoteResult
    from tests.test_summary_relevance import APPLE_TEXT, APPLE_TITLE, LEECH_NOTE, LEECH_TEXT

    info = VideoInfo(bvid="BV1ooxS6qE42", title=APPLE_TITLE, owner_name="许骏马")
    _patch_get_video_info(monkeypatch, info)
    audio = AudioDownloadResult("/tmp/apple.mp3", APPLE_TITLE, 431, None, "bilibili", info.bvid)
    note = f"# {APPLE_TITLE} - {info.owner_name}\n\n## 苹果智能体验\n{APPLE_TEXT}"

    class _RefreshingPipeline(_StubPipeline):
        async def fetch(self, video_url, **kwargs):
            self.fetch_calls += 1
            if kwargs.get("force_asr"):
                return PipelineOutput(_transcript(APPLE_TEXT), audio)
            return self.output

    pipeline = _RefreshingPipeline(PipelineOutput(_transcript(LEECH_TEXT), None))
    llm = _StubLLM(note)
    orch = SummaryOrchestrator(
        config=PluginConfig.from_mapping({}), llm=llm, pipeline=pipeline,
        http_client=_StubHTTP(), data_dir=str(tmp_path),
    )
    if cached_at != "none":
        wrong = NoteResult(LEECH_NOTE, info, True)
        await orch._set_persistent_cache(orch.cache_key(info.bvid), wrong)
        if cached_at == "memory":
            await orch._cache.set(orch.cache_key(info.bvid), wrong)

    result = await orch.generate(info.url)
    assert result.markdown == note
    assert not result.used_subtitle
    assert pipeline.fetch_calls == 2
    assert len(llm.calls) == 1
    assert LEECH_TEXT not in llm.calls[0]
    assert APPLE_TEXT in llm.calls[0]
    assert pipeline.cleanup_calls == [audio]
    assert (await orch._persistent_cache.read())["entries"][orch.cache_key(info.bvid)]["markdown"] == note


@pytest.mark.asyncio
async def test_summary_header_uses_video_metadata(monkeypatch):
    from tests.test_summary_relevance import APPLE_TEXT, APPLE_TITLE

    info = VideoInfo(bvid="BV1ooxS6qE42", title=APPLE_TITLE, owner_name="许骏马")
    _patch_get_video_info(monkeypatch, info)
    body = f"\n\n## 苹果智能体验\n{APPLE_TEXT}"
    llm = _StubLLM(f"# {APPLE_TITLE} - 群奇马{body}")
    orch = SummaryOrchestrator(
        config=PluginConfig.from_mapping({}), llm=llm,
        pipeline=_StubPipeline(PipelineOutput(_transcript(APPLE_TEXT), None)),
        http_client=_StubHTTP(),
    )
    result = await orch.generate(info.url)
    assert result.markdown == f"# {APPLE_TITLE} - 许骏马{body}"


@pytest.mark.asyncio
async def test_disclaimed_off_topic_llm_answer_is_not_cached(monkeypatch, tmp_path):
    from tests.test_summary_relevance import APPLE_TEXT, APPLE_TITLE, LEECH_NOTE

    info = VideoInfo(bvid="BV1ooxS6qE42", title=APPLE_TITLE)
    _patch_get_video_info(monkeypatch, info)
    audio = AudioDownloadResult("/tmp/apple.mp3", APPLE_TITLE, 431, None, "bilibili", info.bvid)
    pipeline = _StubPipeline(PipelineOutput(_transcript(APPLE_TEXT), audio))
    llm = _StubLLM(LEECH_NOTE)
    orch = SummaryOrchestrator(
        config=PluginConfig.from_mapping({}), llm=llm, pipeline=pipeline,
        http_client=_StubHTTP(), data_dir=str(tmp_path),
    )

    with pytest.raises(BiliVideoError, match="summary does not match"):
        await orch.generate(info.url)
    assert len(llm.calls) == 4
    assert await orch._cache.get(orch.cache_key(info.bvid)) is None
    assert info.bvid not in (await orch._persistent_cache.read())["entries"]


# ──────────────────────── tests ────────────────────────


@pytest.mark.asyncio
async def test_happy_path_with_subtitle(monkeypatch) -> None:
    config = PluginConfig.from_mapping({"enable_link": True, "max_note_length": 3000})
    info = VideoInfo(bvid="BV1xx411c7mD", title="测试视频", owner_name="UP")
    _patch_get_video_info(monkeypatch, info)

    pipeline = _StubPipeline(_make_pipeline_output(with_audio=False))
    llm = _StubLLM()

    orch = SummaryOrchestrator(config=config, llm=llm, pipeline=pipeline, http_client=_StubHTTP())  # type: ignore[arg-type]
    result = await orch.generate("https://www.bilibili.com/video/BV1xx411c7mD")

    assert result.video_info is info
    assert result.used_subtitle is True
    assert "⏱ 02:30" in result.markdown  # timestamp marker replaced
    assert pipeline.cleanup_calls == [None]  # no audio to clean
    assert len(llm.calls) == 1
    assert "BV1xx411c7mD" not in llm.calls[0]  # we don't leak BVID into prompt directly


@pytest.mark.asyncio
async def test_happy_path_with_audio(monkeypatch) -> None:
    config = PluginConfig.from_mapping({})
    info = VideoInfo(bvid="BV1abc", title="t", owner_name="UP")
    _patch_get_video_info(monkeypatch, info)

    output = _make_pipeline_output(with_audio=True)
    pipeline = _StubPipeline(output)
    llm = _StubLLM()
    orch = SummaryOrchestrator(config=config, llm=llm, pipeline=pipeline, http_client=_StubHTTP())  # type: ignore[arg-type]
    result = await orch.generate("https://www.bilibili.com/video/BV1abc")

    assert result.used_subtitle is False
    assert pipeline.cleanup_calls == [output.audio]


@pytest.mark.asyncio
async def test_llm_failure_propagates(monkeypatch) -> None:
    config = PluginConfig.from_mapping({})
    _patch_get_video_info(monkeypatch, None)

    pipeline = _StubPipeline(_make_pipeline_output())
    orch = SummaryOrchestrator(
        config=config, llm=_ErrorLLM(), pipeline=pipeline, http_client=_StubHTTP()  # type: ignore[arg-type]
    )
    with pytest.raises(LLMError):
        await orch.generate("https://www.bilibili.com/video/BV1abc")
    # cleanup must still happen
    assert pipeline.cleanup_calls == [None]


@pytest.mark.asyncio
async def test_llm_retry_reuses_cached_transcript(monkeypatch) -> None:
    config = PluginConfig.from_mapping({})
    _patch_get_video_info(monkeypatch, None)
    pipeline = _StubPipeline(_make_pipeline_output())
    llm = _FailOnceLLM()
    orch = SummaryOrchestrator(
        config=config, llm=llm, pipeline=pipeline, http_client=_StubHTTP()  # type: ignore[arg-type]
    )

    url = "https://www.bilibili.com/video/BV1abc"
    with pytest.raises(LLMError):
        await orch.generate(url)
    await orch.generate(url)

    assert llm.calls == 2
    assert pipeline.fetch_calls == 1
    assert pipeline.cleanup_calls == [None, None]


@pytest.mark.asyncio
async def test_truncation_when_oversized(monkeypatch) -> None:
    # max_note_length below 500 is clamped up to 500 by PluginConfig
    config = PluginConfig.from_mapping({"max_note_length": 500, "enable_link": False})
    info = VideoInfo(bvid="BV1abc", title="t", owner_name="UP")
    _patch_get_video_info(monkeypatch, info)

    long_md = "# t\n\n" + "## 章节\n" + ("内容 " * 400)  # ~1200 chars
    pipeline = _StubPipeline(_make_pipeline_output())
    orch = SummaryOrchestrator(
        config=config, llm=_StubLLM(long_md), pipeline=pipeline, http_client=_StubHTTP()  # type: ignore[arg-type]
    )
    result = await orch.generate("https://www.bilibili.com/video/BV1abc")
    assert "内容过长提示" in result.markdown
    # original length was ~1200; truncated to ~500 + tail message (~150)
    assert len(result.markdown) < 1100


@pytest.mark.asyncio
async def test_summary_is_cached_per_bvid(monkeypatch) -> None:
    config = PluginConfig.from_mapping({})
    info = VideoInfo(bvid="BV1xx411c7mD", title="t", owner_name="UP")
    _patch_get_video_info(monkeypatch, info)

    pipeline = _StubPipeline(_make_pipeline_output())
    llm = _StubLLM()
    orch = SummaryOrchestrator(config=config, llm=llm, pipeline=pipeline, http_client=_StubHTTP())  # type: ignore[arg-type]

    url = "https://www.bilibili.com/video/BV1xx411c7mD"
    first = await orch.generate(url)
    second = await orch.generate(url)

    assert second is first  # second request served straight from cache
    assert len(llm.calls) == 1  # LLM invoked only once
    assert len(pipeline.cleanup_calls) == 1  # pipeline ran only once

    await orch.clear_cache()
    await orch.generate(url)
    assert len(llm.calls) == 2  # regenerated after the cache was cleared


@pytest.mark.asyncio
async def test_summary_cache_survives_restart(monkeypatch, tmp_path) -> None:
    config = PluginConfig.from_mapping({})
    info = VideoInfo(bvid="BV1xx411c7mD", title="t", owner_name="UP")
    _patch_get_video_info(monkeypatch, info)

    first_llm = _StubLLM()
    first = SummaryOrchestrator(
        config=config,
        llm=first_llm,
        pipeline=_StubPipeline(_make_pipeline_output()),
        http_client=_StubHTTP(),  # type: ignore[arg-type]
        data_dir=str(tmp_path),
    )
    await first.generate("https://www.bilibili.com/video/BV1xx411c7mD")

    second_llm = _StubLLM()
    second = SummaryOrchestrator(
        config=config,
        llm=second_llm,
        pipeline=_StubPipeline(_make_pipeline_output()),
        http_client=_StubHTTP(),  # type: ignore[arg-type]
        data_dir=str(tmp_path),
    )
    await second.generate("https://www.bilibili.com/video/BV1xx411c7mD")

    assert len(first_llm.calls) == 1
    assert not second_llm.calls


@pytest.mark.asyncio
async def test_traditional_summary_from_previous_cache_version_is_regenerated(monkeypatch, tmp_path):
    from bilivideo.summarize.orchestrator import NoteResult

    config = PluginConfig.from_mapping({})
    info = VideoInfo(bvid="BV1xx411c7mD", title="t", owner_name="UP")
    _patch_get_video_info(monkeypatch, info)
    llm = _StubLLM("# t - UP\n\n## 设置\n简体中文总结。")
    orch = SummaryOrchestrator(
        config=config, llm=llm, pipeline=_StubPipeline(_make_pipeline_output()),
        http_client=_StubHTTP(), data_dir=str(tmp_path),
    )
    key = orch.cache_key(info.bvid)
    await orch._set_persistent_cache(key, NoteResult("# t - UP\n\n## 設定\n繁體中文總結。", info, True))
    await orch._persistent_cache.mutate(lambda data: data["entries"][key].update(version=4))

    result = await orch.generate(info.bvid)

    assert llm.calls
    assert "简体中文总结" in result.markdown
    saved = (await orch._persistent_cache.read())["entries"][key]
    assert saved["version"] == 5
    assert saved["markdown"] == result.markdown


@pytest.mark.asyncio
async def test_llm_timeout_surfaces_specific_error(monkeypatch) -> None:
    import asyncio as _asyncio

    from bilivideo.core.exceptions import BiliVideoError
    from bilivideo.summarize import orchestrator as orch_mod

    config = PluginConfig.from_mapping({})
    info = VideoInfo(bvid="BV1abc", title="t", owner_name="UP")
    _patch_get_video_info(monkeypatch, info)
    monkeypatch.setattr(orch_mod, "LLM_CHAT_TIMEOUT_SECONDS", 0.05)

    class _SlowLLM:
        async def chat(self, prompt: str, *, session_id: str | None = None) -> str:
            await _asyncio.sleep(1)
            return "too late"

    output = _make_pipeline_output(with_audio=True)
    pipeline = _StubPipeline(output)
    orch = SummaryOrchestrator(
        config=config, llm=_SlowLLM(), pipeline=pipeline, http_client=_StubHTTP()  # type: ignore[arg-type]
    )
    with pytest.raises(BiliVideoError) as excinfo:
        await orch.generate("https://www.bilibili.com/video/BV1abc")

    assert "AI 总结超时" in excinfo.value.user_message
    assert pipeline.cleanup_calls == [output.audio]  # cleanup still runs in finally
