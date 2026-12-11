"""Web console state and side-effect-free diagnostics."""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace

import pytest

from bilivideo.core.runtime_state import SummaryRunStore
from bilivideo.webui import PluginWebUI


class _Cookies:
    def get(self):
        return {"SESSDATA": "secret-value", "DedeUserID": "123"}


class _YouTubeCookies:
    def has(self):
        return True


@pytest.mark.asyncio
async def test_state_distinguishes_saved_and_verified_auth(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("bilivideo.webui.json_response", lambda payload: payload)
    runtime = SummaryRunStore(tmp_path / "runs.json")
    await runtime.start(kind="manual", url="https://www.bilibili.com/video/BV1", platform="bilibili")
    services = SimpleNamespace(
        cookies=_Cookies(),
        youtube_cookies=_YouTubeCookies(),
        auth_verifications={"bilibili": {"status": "verified", "checked_at": 123}},
        scheduler=SimpleNamespace(snapshot=lambda: {
            "running": True,
            "interval_seconds": 600,
            "next_run_at": 456,
        }),
        subscription_manager=SimpleNamespace(
            get_all_subscriptions=lambda: _async({"origin": [1, 2]})
        ),
        runtime=runtime,
    )
    ui = PluginWebUI(
        plugin=SimpleNamespace(config={"llm": {"llm_provider": "astrbot"}}),
        context=SimpleNamespace(get_all_providers=lambda: []),
        services=services,
        data_dir=str(tmp_path),
    )

    result = await ui.get_state()

    assert result["status"]["bilibili_saved"] is True
    assert result["status"]["bilibili_verified"] is True
    assert result["status"]["bilibili_auth_state"] == "verified"
    assert result["status"]["subscription_count"] == 2
    assert result["status"]["subscription_sessions"] == 1
    assert result["recent_runs"][0]["id"].startswith("run-")
    assert "secret-value" not in repr(result)


@pytest.mark.asyncio
async def test_diagnostics_cover_ordered_models_without_network(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("bilivideo.webui.json_response", lambda payload: payload)
    providers = [
        SimpleNamespace(meta=lambda: SimpleNamespace(id="main"), get_model=lambda: "main-model"),
        SimpleNamespace(meta=lambda: SimpleNamespace(id="backup"), get_model=lambda: "backup-model"),
    ]
    config = {
        "llm": {
            "llm_provider": "astrbot_custom",
            "astrbot_provider_id": "main",
            "enable_fallback": True,
            "backup_provider_id": ["backup"],
        },
        "summary": {"video_summary_mode": "subtitle"},
    }
    services = SimpleNamespace(
        cookies=SimpleNamespace(get=lambda: {}),
        youtube_cookies=SimpleNamespace(has=lambda: False),
        auth_verifications={},
        video_llm=None,
    )
    ui = PluginWebUI(
        plugin=SimpleNamespace(config=config),
        context=SimpleNamespace(get_all_providers=lambda: providers),
        services=services,
        data_dir=str(tmp_path),
    )

    result = await ui.get_diagnostics()
    by_id = {item["id"]: item for item in result["items"]}

    assert result["ok"] is True
    assert by_id["fallback_models"]["status"] == "ok"
    assert "main → backup" in by_id["fallback_models"]["detail"]
    assert "不会发送" in result["notice"]
    assert by_id["image_sanitizer"]["status"] == "ok"

    monkeypatch.setitem(sys.modules, "nh3", None)
    result = await ui.get_diagnostics()
    check = next(item for item in result["items"] if item["id"] == "image_sanitizer")
    assert result["ok"] is False
    assert check["status"] == "error"
    assert "nh3" in check["detail"]


@pytest.mark.asyncio
async def test_media_test_runs_pipeline_and_never_marks_chat_delivery(tmp_path, monkeypatch) -> None:
    responses = []
    monkeypatch.setattr("bilivideo.webui.json_response", lambda payload: responses.append(payload) or payload)
    monkeypatch.setattr(
        "bilivideo.webui.request",
        SimpleNamespace(
            json=lambda **_kwargs: _async(
                {"url": "https://www.bilibili.com/video/BV1public"}
            )
        ),
    )
    runtime = SummaryRunStore(tmp_path / "runs.json")

    async def generate(url, *, kind, run_id, force_refresh):
        assert url.endswith("BV1public")
        assert kind == "web_test"
        assert force_refresh is True
        await runtime.stage(run_id, "transcript", "completed", detail="platform_subtitle")
        return SimpleNamespace(video_info=SimpleNamespace(title="公开测试样本"))

    services = SimpleNamespace(
        orchestrator=SimpleNamespace(generate=generate),
        runtime=runtime,
    )
    ui = PluginWebUI(
        plugin=SimpleNamespace(config={"llm": {"llm_provider": "astrbot"}}),
        context=SimpleNamespace(get_all_providers=lambda: []),
        services=services,
        data_dir=str(tmp_path),
    )

    result = await ui.start_media_test()
    await asyncio.gather(*tuple(ui._test_tasks))
    record = await runtime.get(result["run_id"])

    assert result["started"] is True
    assert record["kind"] == "web_test"
    assert record["title"] == "公开测试样本"
    assert record["delivery"] == "not_attempted"
    assert record["delivery_channel"] == "web_test"
    assert record["stages"]["delivery"]["detail"].startswith("网页测试只返回结果")


async def _async(value):
    return value
