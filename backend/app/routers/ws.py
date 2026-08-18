"""Websocket feed for the ICCC console.

The console authenticates by passing an access token as a query parameter —
browsers can't set headers on a WebSocket handshake. The token is validated
before the socket is accepted.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect, status

from app.auth import decode_token
from app.services.hub import hub

log = logging.getLogger(__name__)

router = APIRouter()

# Ping cadence. Keeps intermediaries from idling the socket out and lets us
# notice a dead console quickly.
PING_SECONDS = 20


@router.websocket("/ws")
async def console_feed(websocket: WebSocket, token: str = Query(...)) -> None:
    try:
        decode_token(token)
    except Exception:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    cid, queue = await hub.connect()

    async def pump() -> None:
        while True:
            frame = await queue.get()
            await websocket.send_bytes(frame)

    async def ping() -> None:
        while True:
            await asyncio.sleep(PING_SECONDS)
            await websocket.send_json({"topic": "ping", "data": {}})

    pump_task = asyncio.create_task(pump())
    ping_task = asyncio.create_task(ping())

    try:
        # Reading keeps the disconnect detectable; the console only ever
        # sends pongs and the occasional subscription hint.
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("websocket error on client %s", cid)
    finally:
        for task in (pump_task, ping_task):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await hub.disconnect(cid)
