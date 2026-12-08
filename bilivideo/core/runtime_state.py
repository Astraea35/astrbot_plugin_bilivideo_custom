"""Bounded, redacted runtime state for the BiliVideo web console.

The console needs to explain what actually happened, but it must not turn
plugin data or conversation payloads into a second persistent transcript.
This store therefore keeps operational summaries only: public media ids,
stage outcomes, model fallback order, timings, and short response excerpts.
"""

from __future__ import annotations

import asyncio
import contextvars
import copy
import json
import os
import tempfile
import time
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .config import PluginConfig, normalize_provider_ids

_CURRENT_RUN: contextvars.ContextVar[tuple[SummaryRunStore, str] | None] = (
    contextvars.ContextVar("bilivideo_current_run", default=None)
)

_RUNNING = "running"
_COMPLETED = "completed"
_PARTIAL = "partial"
_FAILED = "failed"
_UNKNOWN = "unknown"

_STAGE_NAMES = ("download", "transcript", "visual", "model", "render", "delivery")
_SECRET_KEYS = {
    "cookie",
    "cookies",
    "authorization",
    "api_key",
    "token",
    "secret",
    "sessdata",
    "bili_jct",
    "dedeuserid",
    "proxy",
}


def _now() -> float:
    return time.time()


def _elapsed_ms(started: float, finished: float | None = None) -> int:
    return max(0, int(((finished or _now()) - started) * 1000))


def safe_error(value: object, *, limit: int = 240) -> str:
    """Return a bounded error string without credentials or local paths."""

    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    # Redact common URL query fragments and credential-looking assignments.
    lowered = text.lower()
    for marker in ("sessdata=", "bili_jct=", "authorization:", "api_key=", "token=", "secret="):
        while marker in lowered:
            start = lowered.find(marker)
            end = len(text)
            for separator in (" ", "&", ",", ";"):
                candidate = text.find(separator, start)
                if candidate >= 0:
                    end = min(end, candidate)
            text = text[:start] + marker + "[已隐藏]" + text[end:]
            lowered = text.lower()
    # Do not expose absolute Windows or POSIX paths in the page/release.
    text = text.replace("\\", "/")
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def safe_media_url(value: str) -> str:
    """Keep the public identity and drop signed queries, fragments, and users."""

    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return raw[:180]
    path = parsed.path or "/"
    host = parsed.netloc.rsplit("@", 1)[-1].split(":", 1)[0].lower()
    return f"{parsed.scheme}://{host}{path}"[:240]


def _provider_label(provider_id: str, model: str = "") -> str:
    provider_id = str(provider_id or "").strip()
    model = str(model or "").strip()
    if provider_id and model:
        return f"{provider_id} · {model}"
    return provider_id or model


def _config_snapshot(config: PluginConfig, raw_config: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = raw_config or {}
    llm = raw.get("llm", {}) if isinstance(raw.get("llm"), Mapping) else raw
    backup_ids = normalize_provider_ids(llm.get("backup_provider_id")) if isinstance(llm, Mapping) else []
    primary_id = config.astrbot_provider_id if config.llm_provider == "astrbot_custom" else ""
    return {
        "requested_mode": config.video_summary_mode,
        "model_source": (
            "AstrBot 当前默认模型"
            if config.llm_provider == "astrbot"
            else f"AstrBot 指定平台 · {primary_id or '未选择'}"
        ),
        "primary_provider": primary_id,
        "fallback_enabled": bool(llm.get("enable_fallback", False)) if isinstance(llm, Mapping) else False,
        "fallbacks": backup_ids,
        "video_provider": config.video_summary_provider,
        "download_quality": config.download_quality,
        "prefer_subtitle": config.prefer_subtitle,
    }


class SummaryRunStore:
    """A small async-safe, atomically persisted operational event store."""

    def __init__(
        self,
        path: str | Path,
        *,
        max_records: int = 48,
        config: PluginConfig | None = None,
        raw_config: Mapping[str, Any] | None = None,
    ) -> None:
        self._path = Path(path)
        self._max_records = max(1, int(max_records))
        self._config = config
        self._raw_config = dict(raw_config or {})
        self._data: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()
        self._load()
        self._mark_interrupted()

    def set_config(self, config: PluginConfig, raw_config: Mapping[str, Any] | None = None) -> None:
        self._config = config
        self._raw_config = dict(raw_config or {})

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        records = raw.get("runs", []) if isinstance(raw, dict) else []
        if not isinstance(records, list):
            return
        for record in records:
            if isinstance(record, dict) and isinstance(record.get("id"), str):
                self._data[record["id"]] = record

    def _mark_interrupted(self) -> None:
        for record in self._data.values():
            if record.get("status") in {_RUNNING, _PARTIAL}:
                record["status"] = _UNKNOWN
                record["ended_at"] = record.get("ended_at") or _now()
                if record.get("started_at"):
                    record["elapsed_ms"] = _elapsed_ms(float(record["started_at"]), _now())
                record["error"] = "插件或进程已重载，结束状态未知"

    def _persist_sync_locked(self) -> None:
        directory = self._path.parent
        directory.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": _now(),
            "runs": sorted(self._data.values(), key=lambda item: item.get("started_at", 0), reverse=True),
        }
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                delete=False,
                dir=str(directory),
                prefix=f".{self._path.stem}.",
                suffix=".tmp",
            ) as tmp:
                json.dump(payload, tmp, ensure_ascii=False, indent=2, default=str)
                tmp.flush()
                os.fsync(tmp.fileno())
                temporary = Path(tmp.name)
            try:
                temporary.replace(self._path)
            except OSError:
                temporary.unlink(missing_ok=True)
                raise
        except OSError:
            # The in-memory record is still useful for this process. Do not
            # break a user's summary because the diagnostics file is read-only.
            pass

    async def _persist_locked(self) -> None:
        await asyncio.to_thread(self._persist_sync_locked)

    def _prune_locked(self) -> None:
        if len(self._data) <= self._max_records:
            return
        ordered = sorted(
            self._data.values(),
            key=lambda item: item.get("started_at", 0),
            reverse=True,
        )
        self._data = {record["id"]: record for record in ordered[: self._max_records]}

    async def start(
        self,
        *,
        kind: str,
        url: str,
        platform: str,
        title: str = "",
        run_id: str = "",
        config: PluginConfig | None = None,
        raw_config: Mapping[str, Any] | None = None,
    ) -> str:
        config = config or self._config
        raw = raw_config if raw_config is not None else self._raw_config
        if config is None:
            snapshot: dict[str, Any] = {}
        else:
            snapshot = _config_snapshot(config, raw)
        record_id = run_id or f"run-{int(_now() * 1000)}-{uuid.uuid4().hex[:8]}"
        async with self._lock:
            if run_id and run_id in self._data:
                return run_id
        record = {
            "id": record_id,
            "kind": str(kind or "manual"),
            "platform": str(platform or "unknown"),
            "url": safe_media_url(url),
            "title": str(title or url or "未命名视频")[:180],
            "status": _RUNNING,
            "started_at": _now(),
            "ended_at": 0,
            "elapsed_ms": 0,
            "config": snapshot,
            "stages": {
                stage: {"status": "pending", "elapsed_ms": 0, "detail": ""}
                for stage in _STAGE_NAMES
            },
            "download_source": "",
            "subtitle_source": "",
            "asr": False,
            "visual_source": "",
            "model_used": "",
            "fallback_used": False,
            "fallback_reason": "",
            "model_attempts": [],
            "result_preview": "",
            "error": "",
            "cache_hit": False,
            "delivery": "not_attempted",
            "delivery_channel": "web_test" if kind == "web_test" else "",
        }
        async with self._lock:
            self._data[record_id] = record
            self._prune_locked()
            await self._persist_locked()
        return record_id

    async def update(self, run_id: str, **fields: Any) -> None:
        if not run_id:
            return
        async with self._lock:
            record = self._data.get(run_id)
            if record is None:
                return
            for key, value in fields.items():
                if key in {"id", "started_at"}:
                    continue
                if key == "url":
                    value = safe_media_url(str(value or ""))
                elif key in {"error", "fallback_reason"}:
                    value = safe_error(value)
                record[key] = value
            await self._persist_locked()

    async def stage(
        self,
        run_id: str,
        name: str,
        status: str,
        *,
        started_at: float | None = None,
        detail: str = "",
        **extra: Any,
    ) -> None:
        if not run_id or name not in _STAGE_NAMES:
            return
        async with self._lock:
            record = self._data.get(run_id)
            if record is None:
                return
            stages = record.setdefault("stages", {})
            current = stages.setdefault(name, {"status": "pending", "elapsed_ms": 0, "detail": ""})
            current["status"] = str(status or _UNKNOWN)
            if started_at is not None and started_at > 0:
                current["elapsed_ms"] = _elapsed_ms(started_at)
            if detail:
                current["detail"] = safe_error(detail)
            for key, value in extra.items():
                current[key] = safe_error(value) if key in {"error", "reason"} else value
            if name == "render" and status in {"completed", "partial"}:
                record["delivery"] = "not_attempted"
            if status in {"partial", "failed"} and record.get("status") == _COMPLETED:
                record["status"] = _PARTIAL
            await self._persist_locked()

    async def model_attempt(
        self,
        run_id: str,
        *,
        provider_id: str,
        model: str,
        status: str,
        reason: str = "",
        elapsed_ms: int = 0,
    ) -> None:
        if not run_id:
            return
        async with self._lock:
            record = self._data.get(run_id)
            if record is None:
                return
            attempts = record.setdefault("model_attempts", [])
            attempts.append(
                {
                    "provider_id": str(provider_id or "")[:180],
                    "model": str(model or "")[:180],
                    "status": status,
                    "reason": safe_error(reason),
                    "elapsed_ms": max(0, int(elapsed_ms)),
                    "at": _now(),
                }
            )
            if status == "success":
                record["model_used"] = _provider_label(provider_id, model)
                record["fallback_used"] = len(attempts) > 1 or bool(record.get("fallback_used"))
                if len(attempts) > 1 and not record.get("fallback_reason"):
                    record["fallback_reason"] = f"主模型失败，已切换到 {record['model_used']}"
                stage = record.setdefault("stages", {}).setdefault(
                    "model", {"status": "pending", "elapsed_ms": 0, "detail": ""}
                )
                stage.update(
                    {
                        "status": "completed",
                        "detail": record["model_used"],
                        "elapsed_ms": sum(int(item.get("elapsed_ms", 0)) for item in attempts),
                    }
                )
            if status == "failed" and reason:
                attempts[-1]["reason"] = safe_error(reason)
            await self._persist_locked()

    async def finish(
        self,
        run_id: str,
        *,
        status: str = _COMPLETED,
        error: str = "",
        preview: str = "",
        **fields: Any,
    ) -> None:
        if not run_id:
            return
        async with self._lock:
            record = self._data.get(run_id)
            if record is None:
                return
            now = _now()
            record["status"] = status
            record["ended_at"] = now
            if record.get("started_at"):
                record["elapsed_ms"] = _elapsed_ms(float(record["started_at"]), now)
            if error:
                record["error"] = safe_error(error)
                for stage in record.get("stages", {}).values():
                    if isinstance(stage, dict) and stage.get("status") == "running":
                        stage["status"] = "failed"
                        stage["detail"] = stage.get("detail") or record["error"]
            if preview:
                record["result_preview"] = safe_error(preview, limit=500)
            for key, value in fields.items():
                if key in {"error", "fallback_reason"}:
                    value = safe_error(value)
                record[key] = value
            await self._persist_locked()

    async def delivery(
        self,
        run_id: str,
        *,
        status: str,
        channel: str,
        detail: str = "",
    ) -> None:
        if not run_id:
            return
        await self.stage(
            run_id,
            "delivery",
            status,
            detail=detail,
        )
        await self.update(run_id, delivery=status, delivery_channel=channel)
        if status in {"failed", "partial"}:
            async with self._lock:
                record = self._data.get(run_id)
                if record is not None and record.get("status") == _COMPLETED:
                    record["status"] = _PARTIAL
                    await self._persist_locked()

    async def list_records(self, *, limit: int = 20) -> list[dict[str, Any]]:
        async with self._lock:
            records = sorted(
                self._data.values(),
                key=lambda item: item.get("started_at", 0),
                reverse=True,
            )[: max(1, min(int(limit), self._max_records))]
            return copy.deepcopy(records)

    async def get(self, run_id: str) -> dict[str, Any] | None:
        async with self._lock:
            record = self._data.get(run_id)
            return copy.deepcopy(record) if record is not None else None

    async def clear(self) -> int:
        async with self._lock:
            count = len(self._data)
            self._data.clear()
            await self._persist_locked()
            return count

    @contextmanager
    def bind(self, run_id: str) -> Iterator[None]:
        token = _CURRENT_RUN.set((self, run_id))
        try:
            yield
        finally:
            _CURRENT_RUN.reset(token)

    def current_run_id(self) -> str:
        current = _CURRENT_RUN.get()
        if current is None or current[0] is not self:
            return ""
        return current[1]


def current_run() -> tuple[SummaryRunStore, str] | None:
    return _CURRENT_RUN.get()


async def record_current_model_attempt(
    *,
    provider_id: str,
    model: str,
    status: str,
    reason: str = "",
    elapsed_ms: int = 0,
) -> None:
    current = current_run()
    if current is None:
        return
    store, run_id = current
    await store.model_attempt(
        run_id,
        provider_id=provider_id,
        model=model,
        status=status,
        reason=reason,
        elapsed_ms=elapsed_ms,
    )


def current_run_id() -> str:
    current = current_run()
    return current[1] if current else ""
