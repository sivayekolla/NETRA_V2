"""MQTT uplink with store-and-forward.

Fail-soft autonomy is a design requirement: if the link to the command tier
drops, the edge node keeps detecting and buffers what it would have sent.
When the broker comes back, the backlog drains oldest-first so the ICCC
timeline reconstructs correctly.

The buffer is bounded. Under a long outage we keep events and drop metrics,
because a gap in the density graph is recoverable and a missed stampede
alarm is not.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import ssl
from collections import deque
from datetime import datetime, timezone
from typing import Any

import aiomqtt
import orjson

log = logging.getLogger(__name__)

EVENT_BUFFER = 5000
METRIC_BUFFER = 2000
RECONNECT_MIN = 1
RECONNECT_MAX = 30


class Publisher:
    def __init__(self, cfg: dict, site_id: str, device_id: str) -> None:
        self.cfg = cfg
        self.site_id = site_id
        self.device_id = device_id

        self._client: aiomqtt.Client | None = None
        self._events: deque[tuple[str, bytes]] = deque(maxlen=EVENT_BUFFER)
        self._metrics: deque[tuple[str, bytes]] = deque(maxlen=METRIC_BUFFER)
        self._connected = asyncio.Event()

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    @property
    def backlog(self) -> int:
        return len(self._events) + len(self._metrics)

    def _topic(self, channel: str) -> str:
        return f"netra/{self.site_id}/edge/{self.device_id}/{channel}"

    def _tls(self) -> ssl.SSLContext | None:
        if not self.cfg.get("tls"):
            return None
        ctx = ssl.create_default_context(cafile=self.cfg.get("ca_cert"))
        ctx.check_hostname = False
        return ctx

    # ── Enqueue ────────────────────────────────────────────────

    def publish_event(self, payload: dict[str, Any]) -> None:
        payload.setdefault("at", datetime.now(timezone.utc).isoformat())
        self._events.append((self._topic("event"), orjson.dumps(payload)))

    def publish_metrics(self, payload: dict[str, Any]) -> None:
        payload.setdefault("at", datetime.now(timezone.utc).isoformat())
        if len(self._metrics) == self._metrics.maxlen:
            # Buffer full: metrics are the expendable stream.
            log.debug("metric buffer full, dropping oldest sample")
        self._metrics.append((self._topic("metrics"), orjson.dumps(payload)))

    def publish_health(self, payload: dict[str, Any]) -> None:
        payload.setdefault("at", datetime.now(timezone.utc).isoformat())
        self._metrics.append((self._topic("health"), orjson.dumps(payload)))

    # ── Connection loop ────────────────────────────────────────

    async def run(self, stop: asyncio.Event) -> None:
        delay = RECONNECT_MIN

        while not stop.is_set():
            try:
                async with aiomqtt.Client(
                    hostname=self.cfg["host"],
                    port=self.cfg["port"],
                    username=self.cfg.get("username") or None,
                    password=self.cfg.get("password") or None,
                    tls_context=self._tls(),
                    identifier=f"netra-edge-{self.device_id}",
                    keepalive=30,
                ) as client:
                    self._client = client
                    self._connected.set()
                    delay = RECONNECT_MIN

                    if self.backlog:
                        log.info("broker up, draining %s buffered messages", self.backlog)
                    else:
                        log.info("broker up")

                    await self._drain(stop)

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._connected.clear()
                self._client = None
                log.warning(
                    "broker unreachable (%s); buffering, retry in %ss "
                    "[backlog=%s]", exc, delay, self.backlog,
                )
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=delay)
                delay = min(delay * 2, RECONNECT_MAX)

        self._connected.clear()

    async def _drain(self, stop: asyncio.Event) -> None:
        """Send buffered messages, events first, until told to stop."""
        assert self._client is not None

        while not stop.is_set():
            queue = self._events if self._events else self._metrics
            if not queue:
                await asyncio.sleep(0.05)
                continue

            topic, body = queue[0]
            # QoS 1 on events: at-least-once is right here, and the backend
            # deduplicates on the event uuid.
            qos = 1 if queue is self._events else 0
            await self._client.publish(topic, body, qos=qos)
            queue.popleft()
