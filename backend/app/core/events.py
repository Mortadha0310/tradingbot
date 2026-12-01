"""Thread-safe publish/subscribe bus bridging the engine thread to WebSocket clients,
plus the activity logger (python logging + database + live feed)."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
from typing import Any

log = logging.getLogger("scalpbot")


def json_safe(obj):
    """Recursively replace NaN/inf floats (invalid JSON) with None."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(v) for v in obj]
    return obj


class EventBus:
    def __init__(self, queue_size: int = 500):
        self._subs: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
        self._lock = threading.Lock()
        self.queue_size = queue_size

    def subscribe(self) -> asyncio.Queue:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(self.queue_size)
        with self._lock:
            self._subs.add((loop, q))
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subs = {(lp, qq) for lp, qq in self._subs if qq is not q}

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    def publish(self, event_type: str, data: Any) -> None:
        msg = json.dumps({"type": event_type, "data": json_safe(data)}, default=str)
        with self._lock:
            subs = list(self._subs)
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(_put_drop_oldest, q, msg)
            except RuntimeError:  # loop closed
                self.unsubscribe(q)


def _put_drop_oldest(q: asyncio.Queue, msg: str) -> None:
    if q.full():
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            pass
    q.put_nowait(msg)


class ActivityLogger:
    """Logs every bot action to python logging, the database and the live feed."""

    def __init__(self, repo, bus: EventBus | None = None):
        self.repo, self.bus = repo, bus

    def __call__(self, level: str, category: str, message: str, **data) -> None:
        level = level.upper()
        log.log(getattr(logging, level, logging.INFO), "[%s] %s %s", category, message, data or "")
        try:
            entry = self.repo.add_log(level, category, message, data)
        except Exception:  # noqa: BLE001 - logging must never break trading
            log.exception("failed to persist log")
            return
        if self.bus:
            self.bus.publish("log", entry)

    def info(self, category: str, message: str, **data) -> None:
        self("INFO", category, message, **data)

    def warning(self, category: str, message: str, **data) -> None:
        self("WARNING", category, message, **data)

    def error(self, category: str, message: str, **data) -> None:
        self("ERROR", category, message, **data)
