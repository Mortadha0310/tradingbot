"""WebSocket feed: pushes engine snapshots (every cycle) and events (logs, trades, approvals)."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..core.events import json_safe

router = APIRouter()


@router.websocket("/ws")
async def feed(ws: WebSocket):
    await ws.accept()
    engine = ws.app.state.engine
    queue = engine.bus.subscribe()
    try:
        snap = await asyncio.to_thread(engine.snapshot)
        await ws.send_text(json.dumps({"type": "snapshot", "data": json_safe(snap)}, default=str))
        while True:
            sender = asyncio.ensure_future(queue.get())
            receiver = asyncio.ensure_future(ws.receive_text())
            done, pending = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            if receiver in done:
                msg = receiver.result()
                if msg == "ping":
                    await ws.send_text('{"type":"pong"}')
            if sender in done:
                await ws.send_text(sender.result())
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        engine.bus.unsubscribe(queue)
