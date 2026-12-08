'''Automatic link detection tests.'''

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bilivideo.core.config import PluginConfig
from bilivideo.handlers import auto_detect


@pytest.mark.asyncio
async def test_disabled_multi_platform_skips_douyin_auto_detection(monkeypatch) -> None:
    async def fail_if_called(*_args, **_kwargs):
        raise AssertionError('Douyin metadata should not be fetched when multi-platform is disabled')

    monkeypatch.setattr(auto_detect, 'fetch_douyin_metadata', fail_if_called)
    services = SimpleNamespace(
        config=PluginConfig(enable_multi_platform=False),
        enable_miniapp_detect=True,
    )
    event = SimpleNamespace(message_str='https://www.douyin.com/video/123')

    responses = [response async for response in auto_detect.handle_auto_detect(services, event)]

    assert responses == []


@pytest.mark.asyncio
async def test_coolapk_auto_detection_respects_total_access_scope(monkeypatch) -> None:
    async def fail_if_called(*_args, **_kwargs):
        raise AssertionError("Coolapk content should not be fetched when total access is denied")

    monkeypatch.setattr(auto_detect, "fetch_coolapk_post", fail_if_called)
    services = SimpleNamespace(
        config=PluginConfig(access_mode="whitelist", access_list=("100",)),
        enable_miniapp_detect=True,
    )
    event = SimpleNamespace(
        message_str="https://www.coolapk.com/feed/123456",
        unified_msg_origin="aiocqhttp:GroupMessage:200",
        get_sender_id=lambda: "200",
    )

    responses = [response async for response in auto_detect.handle_auto_detect(services, event)]

    assert responses == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "expected"),
    [("请看 https://www.douyin.com/video/123?x=1", "douyin.com/video/123"),
     ("分享 https://v.douyin.com/Ab_123-xy/", "v.douyin.com/Ab_123-xy/")],
)
async def test_douyin_auto_detection_passes_a_complete_url(monkeypatch, message, expected):
    fetch = AsyncMock(return_value=None)
    monkeypatch.setattr(auto_detect, "fetch_douyin_metadata", fetch)
    services = SimpleNamespace(config=PluginConfig(enabled_platforms=("抖音",)), enable_miniapp_detect=True)
    event = SimpleNamespace(message_str=message)

    assert [result async for result in auto_detect.handle_auto_detect(services, event)] == []
    fetch.assert_awaited_once_with(services, expected)


@pytest.mark.asyncio
async def test_douyin_priority_listener_ignores_other_links_without_parsing_the_event() -> None:
    services = SimpleNamespace(enable_miniapp_detect=True)
    event = SimpleNamespace(message_str="https://www.bilibili.com/video/BVtest")

    responses = [
        response
        async for response in auto_detect.handle_auto_detect(
            services, event, douyin_only=True
        )
    ]

    assert responses == []
