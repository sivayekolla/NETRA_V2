"""In-process fan-out to connected ICCC consoles.

Every websocket client gets its own bounded queue. If a console stalls (slow
laptop, suspended tab) its queue fills and we drop that client's backlog
rather than letting one slow reader stall the whole broadcast path.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import orjson

log = logging.getLogger(__name__)

# Depth per client. At ~10 events/s a full queue means a console is ~25 s
# behind, which is well past useful for live alarm handling.
QUEUE_DEPTH = 256


class Hub:
    def __init__(self) -> None:
        self._clients: dict[int, asyncio.Queue[bytes]] = {}
        self._next_id = 0
        self._lock = asyncio.Lock()

    async def connect(self) -> tuple[int, asyncio.Queue[bytes]]:
        async with self._lock:
            cid = self._next_id
            self._next_id += 1
            queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=QUEUE_DEPTH)
            self._clients[cid] = queue
        log.info("console connected id=%s total=%s", cid, len(self._clients))
        return cid, queue

    async def disconnect(self, cid: int) -> None:
        async with self._lock:
            self._clients.pop(cid, None)
        log.info("console disconnected id=%s total=%s", cid, len(self._clients))

    async def broadcast(self, topic: str, data: Any) -> None:
        """Push a message to every console. Never blocks on a slow client."""
        frame = orjson.dumps({"topic": topic, "data": data})

        async with self._lock:
            targets = list(self._clients.items())

        for cid, queue in targets:
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                # Drain the oldest half and drop a marker so the console
                # knows to refetch rather than silently miss alarms.
                _drain_half(queue)
                try:
                    queue.put_nowait(
                        orjson.dumps({"topic": "desync", "data": {"reason": "slow_client"}})
                    )
                except asyncio.QueueFull:
                    log.warning("console %s unrecoverably behind", cid)

    @property
    def client_count(self) -> int:
        return len(self._clients)


def _drain_half(queue: asyncio.Queue[bytes]) -> None:
    for _ in range(queue.qsize() // 2):
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            break


hub = Hub()
