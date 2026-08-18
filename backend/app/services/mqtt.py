"""MQTT bridge between the field/edge tier and the command tier.

Subscribes to everything the edge node and the STM32 controller publish, and
exposes `publish_command` for downlink (relay control, gate unlock, OTA).

Topic map
---------
  netra/<site>/edge/<device>/event        detector events
  netra/<site>/edge/<device>/metrics      per-zone crowd metrics, ~1 Hz
  netra/<site>/edge/<device>/health       node telemetry
  netra/<site>/mcu/<device>/acoustic      acoustic classification results
  netra/<site>/mcu/<device>/telemetry     relay states, mains, tamper
  netra/<site>/mcu/<device>/gate          turnstile decisions and forced-open
  netra/<site>/cmd/<device>/#             downlink commands (retained=False)
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import ssl
from datetime import datetime, timezone

import aiomqtt
import orjson
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import (
    AcousticEvent,
    Device,
    DeviceHealth,
    Event,
    GateEvent,
    LightFixture,
    LightTelemetry,
    ZoneMetric,
)
from app.services import incidents as incident_svc
from app.services.hub import hub

log = logging.getLogger(__name__)

_client: aiomqtt.Client | None = None
_connected = False

# Backoff between reconnect attempts, seconds. Caps so a long broker outage
# doesn't push retries out to hours.
RECONNECT_MIN = 1
RECONNECT_MAX = 30


def is_connected() -> bool:
    return _connected


def _base() -> str:
    return f"netra/{settings.site_id}"


def _tls_context() -> ssl.SSLContext | None:
    if not settings.mqtt_tls_enabled:
        return None
    ctx = ssl.create_default_context(cafile=settings.mqtt_ca_cert)
    ctx.check_hostname = False
    return ctx


async def publish_command(device_id: str, action: str, payload: dict) -> None:
    """Send a downlink command to a field device."""
    if _client is None:
        raise RuntimeError("MQTT bridge is not connected")

    topic = f"{_base()}/cmd/{device_id}/{action}"
    body = orjson.dumps(
        {
            "action": action,
            "issued_at": datetime.now(timezone.utc).isoformat(),
            **payload,
        }
    )
    # QoS 1: relay and gate commands must not be silently lost, and the
    # firmware is idempotent per command id so a duplicate is harmless.
    await _client.publish(topic, body, qos=1)
    log.info("cmd → %s %s %s", device_id, action, payload)


async def run_bridge(stop: asyncio.Event) -> None:
    """Long-running task: keep a broker connection up and dispatch messages."""
    global _client, _connected
    delay = RECONNECT_MIN

    while not stop.is_set():
        try:
            async with aiomqtt.Client(
                hostname=settings.mqtt_host,
                port=settings.mqtt_port,
                username=settings.mqtt_username or None,
                password=settings.mqtt_password or None,
                tls_context=_tls_context(),
                identifier=f"netra-backend-{settings.site_id}",
                keepalive=30,
            ) as client:
                _client, _connected, delay = client, True, RECONNECT_MIN
                log.info("MQTT connected to %s:%s", settings.mqtt_host, settings.mqtt_port)

                await client.subscribe(f"{_base()}/edge/+/+", qos=1)
                await client.subscribe(f"{_base()}/mcu/+/+", qos=1)

                async for message in client.messages:
                    if stop.is_set():
                        break
                    try:
                        await _dispatch(str(message.topic), message.payload)
                    except Exception:
                        log.exception("failed handling %s", message.topic)

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _connected = False
            _client = None
            log.warning("MQTT connection lost (%s); retrying in %ss", exc, delay)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)
            delay = min(delay * 2, RECONNECT_MAX)

    _connected = False
    _client = None


async def _dispatch(topic: str, raw: bytes) -> None:
    parts = topic.split("/")
    # netra / <site> / <tier> / <device> / <channel>
    if len(parts) < 5:
        return
    _, _, tier, device_id, channel = parts[:5]

    try:
        body = orjson.loads(raw)
    except orjson.JSONDecodeError:
        log.warning("non-JSON payload on %s", topic)
        return

    handler = _HANDLERS.get((tier, channel))
    if handler is None:
        return

    async with SessionLocal() as db:
        await _touch_device(db, device_id)
        await handler(db, device_id, body)
        await db.commit()


async def _touch_device(db, device_id: str) -> None:
    device = await db.get(Device, device_id)
    if device is None:
        return
    device.last_seen_at = datetime.now(timezone.utc)
    if device.state == "offline":
        device.state = "online"
        await hub.broadcast(
            "device.state", {"device_id": device_id, "state": "online"}
        )


def _ts(body: dict) -> datetime:
    """Prefer the device's own timestamp; fall back to arrival time."""
    raw = body.get("at")
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(timezone.utc)


# ── Handlers ───────────────────────────────────────────────────

async def _on_edge_event(db, device_id: str, body: dict) -> None:
    event = Event(
        at=_ts(body),
        kind=body["kind"],
        severity=body.get("severity", "info"),
        device_id=device_id,
        zone_id=body.get("zone_id"),
        confidence=body.get("confidence"),
        track_id=body.get("track_id"),
        payload=body.get("payload", {}),
        snapshot_key=body.get("snapshot_key"),
        clip_key=body.get("clip_key"),
    )
    await incident_svc.ingest_event(db, event)


async def _on_edge_metrics(db, device_id: str, body: dict) -> None:
    zone_id = body.get("zone_id")
    if zone_id is None:
        return

    db.add(
        ZoneMetric(
            at=_ts(body),
            zone_id=zone_id,
            head_count=body.get("head_count", 0),
            density=body.get("density", 0),
            flow_in=body.get("flow_in", 0),
            flow_out=body.get("flow_out", 0),
            mean_speed=body.get("mean_speed"),
            flow_bearing=body.get("flow_bearing"),
        )
    )
    await hub.broadcast("metrics", {"device_id": device_id, **body})


async def _on_health(db, device_id: str, body: dict) -> None:
    db.add(
        DeviceHealth(
            at=_ts(body),
            device_id=device_id,
            cpu_pct=body.get("cpu_pct"),
            mem_pct=body.get("mem_pct"),
            gpu_pct=body.get("gpu_pct"),
            temp_c=body.get("temp_c"),
            disk_pct=body.get("disk_pct"),
            uptime_s=body.get("uptime_s"),
            fps=body.get("fps"),
            dropped_frames=body.get("dropped_frames"),
            rssi_dbm=body.get("rssi_dbm"),
            extra=body.get("extra", {}),
        )
    )
    await hub.broadcast("health", {"device_id": device_id, **body})


async def _on_acoustic(db, device_id: str, body: dict) -> None:
    device = await db.get(Device, device_id)
    zone_id = device.zone_id if device else None

    db.add(
        AcousticEvent(
            at=_ts(body),
            device_id=device_id,
            zone_id=zone_id,
            label=body["label"],
            confidence=body["confidence"],
            spl_db=body.get("spl_db"),
            bearing_deg=body.get("bearing_deg"),
            audio_key=body.get("audio_key"),
        )
    )

    # Only scream / glass break / impact escalate to an operator incident.
    kind_map = {
        "scream": "acoustic_scream",
        "glass_break": "acoustic_glass_break",
        "impact": "acoustic_impact",
    }
    kind = kind_map.get(body["label"])
    if kind is None:
        return

    confidence = body["confidence"]
    severity = "high" if confidence >= 0.80 else "medium"

    await incident_svc.ingest_event(
        db,
        Event(
            at=_ts(body),
            kind=kind,
            severity=severity,
            device_id=device_id,
            zone_id=zone_id,
            confidence=confidence,
            payload=body,
        ),
    )


async def _on_mcu_telemetry(db, device_id: str, body: dict) -> None:
    """Relay states, per-channel power draw, tamper switch, mains status."""
    for entry in body.get("relays", []):
        channel = entry.get("channel")
        fixture = await db.scalar(
            select(LightFixture).where(
                LightFixture.controller_id == device_id,
                LightFixture.relay_channel == channel,
            )
        )
        if fixture is None:
            continue

        # Commanded on but drawing nothing → the lamp or driver has failed.
        watts = entry.get("watts")
        fault = bool(
            entry.get("level", 0) > 0 and watts is not None and watts < 1.0
        )

        db.add(
            LightTelemetry(
                at=_ts(body),
                fixture_id=fixture.id,
                level=entry.get("level", 0),
                watts=watts,
                voltage=entry.get("voltage"),
                fault=fault,
            )
        )
        fixture.level = entry.get("level", fixture.level)

        if fault:
            await incident_svc.ingest_event(
                db,
                Event(
                    at=_ts(body),
                    kind="health_degraded",
                    severity="low",
                    device_id=device_id,
                    zone_id=fixture.zone_id,
                    payload={
                        "subsystem": "lms",
                        "fixture_id": fixture.id,
                        "detail": "commanded on, no measurable load",
                    },
                ),
            )

    if body.get("tamper"):
        device = await db.get(Device, device_id)
        await incident_svc.ingest_event(
            db,
            Event(
                at=_ts(body),
                kind="tamper",
                severity="high",
                device_id=device_id,
                zone_id=device.zone_id if device else None,
                payload={"detail": "enclosure tamper switch tripped"},
            ),
        )

    await hub.broadcast("mcu.telemetry", {"device_id": device_id, **body})


async def _on_gate(db, device_id: str, body: dict) -> None:
    gate_id = body.get("gate_id")
    decision = body.get("decision", "denied")
    if not gate_id:
        return

    db.add(
        GateEvent(
            at=_ts(body),
            gate_id=gate_id,
            decision=decision,
            reason=body.get("reason"),
        )
    )

    if decision in ("forced", "tailgate"):
        device = await db.get(Device, device_id)
        await incident_svc.ingest_event(
            db,
            Event(
                at=_ts(body),
                kind="gate_forced",
                severity="high",
                device_id=device_id,
                zone_id=device.zone_id if device else None,
                payload=body,
            ),
        )

    await hub.broadcast("gate", {"device_id": device_id, **body})


_HANDLERS = {
    ("edge", "event"): _on_edge_event,
    ("edge", "metrics"): _on_edge_metrics,
    ("edge", "health"): _on_health,
    ("mcu", "acoustic"): _on_acoustic,
    ("mcu", "telemetry"): _on_mcu_telemetry,
    ("mcu", "health"): _on_health,
    ("mcu", "gate"): _on_gate,
}
