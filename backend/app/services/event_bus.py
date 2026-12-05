"""In-process event bus for real-time dashboard updates (Phase 6).

A single bounded manager holds WebSocket connections and a ring of recent
events. Payloads are always passed through secret redaction before they
are stored or broadcast, and no raw log content is ever included — only
ids, types, statuses and redacted summaries.
"""

from __future__ import annotations

import asyncio
import json
from collections import deque
from datetime import datetime, timezone

from app.services.redaction import redact_payload

_MAX_RECENT = 100


class ConnectionManager:
    """Tracks live WebSocket connections and broadcasts sanitized events."""

    def __init__(self) -> None:
        self._connections: set = set()
        self._recent: deque[dict] = deque(maxlen=_MAX_RECENT)
        self._lock = asyncio.Lock()

    @property
    def connection_count(self) -> int:
        return len(self._connections)

    def recent_events(self, limit: int = 20) -> list[dict]:
        items = list(self._recent)
        return items[-limit:] if limit > 0 else items

    async def connect(self, websocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)

    async def disconnect(self, websocket) -> None:
        async with self._lock:
            self._connections.discard(websocket)

    def _prepare(self, event_type: str, payload: dict) -> dict:
        message = {
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": redact_payload(dict(payload or {})),
        }
        self._recent.append(message)
        return message

    async def broadcast(self, event_type: str, payload: dict) -> int:
        """Send an event to every client; drop dead connections. Returns delivered count."""
        message = self._prepare(event_type, payload)
        text = json.dumps(message)
        async with self._lock:
            targets = list(self._connections)
        delivered = 0
        dead: list = []
        for ws in targets:
            try:
                await ws.send_text(text)
                delivered += 1
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.discard(ws)
        return delivered

    def broadcast_sync(self, event_type: str, payload: dict) -> None:
        """Best-effort broadcast from synchronous route/service code.

        Records the event for newly connecting clients and schedules the
        live send when an event loop is running; never raises into callers.
        """
        try:
            message = self._prepare(event_type, payload)
        except Exception:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        text = json.dumps(message)
        targets = list(self._connections)

        async def _send() -> None:
            dead: list = []
            for ws in targets:
                try:
                    await ws.send_text(text)
                except Exception:
                    dead.append(ws)
            if dead:
                async with self._lock:
                    for ws in dead:
                        self._connections.discard(ws)

        try:
            loop.create_task(_send())
        except Exception:
            pass


# Single shared instance — deliberately bounded (one manager per process).
event_bus = ConnectionManager()
