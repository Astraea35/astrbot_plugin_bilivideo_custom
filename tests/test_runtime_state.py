"""Runtime task diagnostics and actual fallback-model evidence."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import ClassVar

import pytest

from bilivideo.core.config import PluginConfig
from bilivideo.core.runtime_state import SummaryRunStore, safe_media_url
from bilivideo.llm.provider import build_provider


def test_safe_media_url_drops_signed_query() -> None:
    value = "https://www.bilibili.com/video/BV1xx411c7mD?token=secret&x=1#part"
    assert safe_media_url(value) == "https://www.bilibili.com/video/BV1xx411c7mD"


@pytest.mark.asyncio
async def test_concurrent_runs_are_isolated_and_reload_marks_interrupted(tmp_path) -> None:
    path = tmp_path / "runs.json"
    store = SummaryRunStore(path, max_records=8)
    first, second = await asyncio.gather(
        store.start(kind="manual", url="https://www.bilibili.com/video/BV1", platform="bilibili"),
        store.start(kind="web_test", url="https://www.douyin.com/video/2", platform="douyin"),
    )
    await store.stage(first, "transcript", "completed", detail="platform_subtitle")
    await store.update(second, title="公开抖音样本")

    records = {record["id"]: record for record in await store.list_records()}
    assert records[first]["stages"]["transcript"]["detail"] == "platform_subtitle"
    assert records[second]["title"] == "公开抖音样本"
    assert records[first]["title"] != records[second]["title"]

    reloaded = SummaryRunStore(path, max_records=8)
    records = {record["id"]: record for record in await reloaded.list_records()}
    assert records[first]["status"] == "unknown"
    assert records[second]["status"] == "unknown"
    assert "重载" in records[first]["error"]


@pytest.mark.asyncio
async def test_render_partial_and_failed_delivery_make_run_partial(tmp_path) -> None:
    store = SummaryRunStore(tmp_path / "runs.json")
    run_id = await store.start(kind="manual", url="https://example.com/video", platform="unknown")
    await store.finish(run_id, status="completed", preview="ok")
    await store.stage(run_id, "render", "partial", detail="second page failed")
    record = await store.get(run_id)
    assert record["status"] == "partial"
    await store.delivery(run_id, status="failed", channel="qq", detail="adapter rejected")
    record = await store.get(run_id)
    assert record["delivery"] == "failed"
    assert record["status"] == "partial"


@pytest.mark.asyncio
async def test_clear_removes_only_runtime_records(tmp_path) -> None:
    runs_path = tmp_path / "runs.json"
    persistent = tmp_path / "subscriptions.json"
    persistent.write_text('{"keep": true}', encoding="utf-8")
    store = SummaryRunStore(runs_path)
    await store.start(kind="manual", url="https://example.com/video", platform="unknown")

    cleared = await store.clear()

    assert cleared == 1
    assert await store.list_records() == []
    assert persistent.read_text(encoding="utf-8") == '{"keep": true}'


class _FailingProvider:
    provider_config: ClassVar[dict[str, object]] = {}

    def meta(self):
        return SimpleNamespace(id="primary")

    def get_model(self):
        return "primary-model"

    async def text_chat(self, **_kwargs):
        raise RuntimeError("primary unavailable")


class _BackupProvider:
    provider_config: ClassVar[dict[str, object]] = {}

    def meta(self):
        return SimpleNamespace(id="backup")

    def get_model(self):
        return "backup-model"

    async def text_chat(self, **_kwargs):
        return SimpleNamespace(completion_text="fallback result")


@pytest.mark.asyncio
async def test_fallback_chat_records_actual_model_and_reason(tmp_path) -> None:
    context = SimpleNamespace(
        get_using_provider=_FailingProvider,
        get_provider_by_id=lambda provider_id: _BackupProvider() if provider_id == "backup" else None,
    )
    config = PluginConfig(llm_provider="astrbot")
    provider = build_provider(
        config,
        astrbot_context=context,
        raw_config={"llm": {"enable_fallback": True, "backup_provider_id": ["backup"]}},
    )
    store = SummaryRunStore(tmp_path / "runs.json")
    run_id = await store.start(kind="manual", url="https://www.bilibili.com/video/BV1", platform="bilibili")
    with store.bind(run_id):
        result = await provider.chat("prompt")

    record = await store.get(run_id)
    assert result == "fallback result"
    assert record["model_used"] == "backup · backup-model"
    assert record["fallback_used"] is True
    assert "backup · backup-model" in record["fallback_reason"]
    assert [attempt["status"] for attempt in record["model_attempts"]] == ["failed", "success"]
