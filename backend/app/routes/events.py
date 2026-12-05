"""WebSocket route for real-time dashboard updates (Phase 6B).

Follows the existing application's access posture (no auth layer exists
in Phase 1-5, so none is invented here; CORS stays localhost-only).
Clients receive a welcome snapshot of recent events, then live events.
Heartbeat pings and graceful disconnects are handled server-side.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.services.event_bus import event_bus

router = APIRouter(tags=["events"])


@router.websocket("/api/v1/ws/events")
async def events_socket(websocket: WebSocket) -> None:
    await event_bus.connect(websocket)
    try:
        await websocket.send_json(
            {
                "type": "connection.established",
                "data": {
                    "message": "Connected to SentinelOps live events.",
                    "recent": event_bus.recent_events(limit=20),
                    "connections": event_bus.connection_count,
                },
            }
        )
        while True:
            try:
                message = await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "ping", "data": {}})
                continue
            if message.strip().lower() in {"ping", '"ping"'}:
                await websocket.send_json({"type": "pong", "data": {}})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        await event_bus.disconnect(websocket)
