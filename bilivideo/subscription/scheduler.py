"""Periodic check loop for subscription updates with type awareness."""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
from collections.abc import Awaitable, Callable

from ..core.logging import get_logger
from .manager import Subscription, SubscriptionManager

logger = get_logger("BiliVideo/Scheduler")

CheckCallback = Callable[[str, Subscription], Awaitable[int | bool | None]]


class CheckScheduler:
    """Wraps an asyncio task that polls the subscription manager."""

    def __init__(
        self,
        manager: SubscriptionManager,
        callback: CheckCallback,
        *,
        interval_seconds: int,
        startup_delay: float = 10.0,
        per_request_pause: float = 2.0,
    ) -> None:
        self._manager = manager
        self._callback = callback
        self._interval = interval_seconds
        self._startup_delay = startup_delay
        self._per_request_pause = per_request_pause
        self._task: asyncio.Task[None] | None = None
        self._running = False
        self._next_run_at = 0.0

    def is_running(self) -> bool:
        return self._running and self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.is_running():
            return
        self._running = True
        self._next_run_at = time.time() + self._startup_delay
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        self._running = False
        self._next_run_at = 0.0
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._task = None

    async def trigger_once(self) -> int:
        """Run a single check pass synchronously, returning pushed video count."""
        result = await self._scan_all()
        self._next_run_at = 0.0 if not self._running else time.time() + self._interval
        return result

    def snapshot(self) -> dict[str, object]:
        return {
            "running": self.is_running(),
            "interval_seconds": self._interval,
            "next_run_at": self._next_run_at if self.is_running() else 0,
        }

    async def _run(self) -> None:
        try:
            await asyncio.sleep(self._startup_delay)
        except asyncio.CancelledError:
            return

        while self._running:
            self._next_run_at = 0.0
            try:
                await self._scan_all()
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.error(f"scheduler iteration failed: {exc}", exc_info=True)
            jitter = random.uniform(0, max(1.0, self._interval * 0.05))
            self._next_run_at = time.time() + self._interval + jitter
            try:
                await asyncio.sleep(self._interval + jitter)
            except asyncio.CancelledError:
                return

    async def _scan_all(self) -> int:
        # 修复：使用正确的方法名 get_all_subscriptions()
        all_subs = await self._manager.get_all_subscriptions()
        if not all_subs:
            return 0

        total = sum(len(v) for v in all_subs.values())
        logger.info(f"running scheduled check across {len(all_subs)} sessions ({total} subs)")

        triggered = 0
        for origin, ups in all_subs.items():
            for up in ups:
                try:
                    pushed = await self._callback(origin, up)
                    if isinstance(pushed, bool):
                        triggered += int(pushed)
                    elif isinstance(pushed, int):
                        triggered += max(0, pushed)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning(f"check {up.name} failed: {exc}")
                await asyncio.sleep(self._per_request_pause)
        return triggered
