"""Zones, devices and live crowd metrics."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser, Supervisor, audit
from app.db import get_db
from app.models import Device, DeviceHealth, Zone, ZoneMetric
from app.schemas import (
    CameraCreate,
    DeviceOut,
    DeviceStreamIn,
    HealthIn,
    ZoneLive,
    ZoneMetricIn,
    ZoneMetricOut,
    ZoneOut,
    ZoneThresholdsIn,
)
from app.services.hub import hub

log = logging.getLogger(__name__)

router = APIRouter(tags=["topology"])

DB = Annotated[AsyncSession, Depends(get_db)]

# A zone with no metric newer than this is reported 'stale' rather than
# 'normal' â€” an empty concourse and a dead camera look identical otherwise.
STALE_AFTER = timedelta(seconds=30)


# Egress zones are ways OUT of the site, not pieces of monitored floor: no
# camera watches them and they hold nobody by definition. They belong to the
# capacity graph (`/crowd/*`), and including them here would put a permanently
# stale phantom card on the console and hand the density chart a fourth series
# with no fixed colour slot.
MONITORED = Zone.is_egress.is_(False)


@router.get("/zones", response_model=list[ZoneOut])
async def list_zones(_: CurrentUser, db: DB) -> list[Zone]:
    return list(await db.scalars(select(Zone).where(MONITORED).order_by(Zone.id)))


@router.get("/zones/live", response_model=list[ZoneLive])
async def zones_live(_: CurrentUser, db: DB) -> list[ZoneLive]:
    """Latest metric per zone, classified against that zone's thresholds."""
    zones = list(await db.scalars(select(Zone).where(MONITORED).order_by(Zone.id)))
    now = datetime.now(timezone.utc)
    out: list[ZoneLive] = []

    for zone in zones:
        metric = await db.scalar(
            select(ZoneMetric)
            .where(ZoneMetric.zone_id == zone.id)
            .order_by(desc(ZoneMetric.at))
            .limit(1)
        )

        if metric is None or (now - metric.at) > STALE_AFTER:
            status = "stale"
        elif float(metric.density) >= float(zone.density_crit):
            status = "critical"
        elif float(metric.density) >= float(zone.density_warn):
            status = "warning"
        else:
            status = "normal"

        out.append(
            ZoneLive(
                zone_id=zone.id,
                code=zone.code,
                name=zone.name,
                head_count=metric.head_count if metric else 0,
                density=float(metric.density) if metric else 0.0,
                density_warn=float(zone.density_warn),
                density_crit=float(zone.density_crit),
                status=status,
                mean_speed=float(metric.mean_speed)
                if metric and metric.mean_speed is not None
                else None,
                flow_in=metric.flow_in if metric else 0,
                flow_out=metric.flow_out if metric else 0,
                updated_at=metric.at if metric else None,
            )
        )
    return out


@router.patch("/zones/{zone_id}/thresholds", response_model=ZoneOut)
async def set_zone_thresholds(
    zone_id: int, body: ZoneThresholdsIn, user: Supervisor, db: DB
) -> Zone:
    """Retune a zone's crowd density thresholds.

    Supervisor and above. These are the numbers every crowd alarm for the zone
    is judged against, so a change here is an operational decision with the
    same weight as clearing an emergency lighting override â€” and it is audited
    for the same reason.

    The edge node is deliberately not told. It owns detection thresholds
    (`edge.yaml`); these are the command tier's *classification* bands for the
    console and for `zones_live()`. Conflating the two would mean an operator
    silently retuning the stampede detector from a dashboard slider.
    """
    zone = await db.get(Zone, zone_id)
    if zone is None:
        raise HTTPException(status_code=404, detail="no such zone")

    before = {"warn": float(zone.density_warn), "crit": float(zone.density_crit)}
    zone.density_warn = body.density_warn
    zone.density_crit = body.density_crit

    await audit(
        db,
        user,
        "zone.thresholds",
        object_type="zone",
        object_id=str(zone_id),
        detail={"before": before,
                "after": {"warn": body.density_warn, "crit": body.density_crit}},
    )

    # Other consoles are showing the old bands until they hear otherwise.
    await hub.broadcast(
        "zone.thresholds",
        {
            "zone_id": zone_id,
            "density_warn": body.density_warn,
            "density_crit": body.density_crit,
        },
    )
    log.info(
        "zone %s thresholds %s â†’ warn %.2f crit %.2f by %s",
        zone_id, before, body.density_warn, body.density_crit, user.email,
    )
    return zone


@router.get("/zones/{zone_id}/metrics", response_model=list[ZoneMetricOut])
async def zone_history(
    zone_id: int,
    _: CurrentUser,
    db: DB,
    minutes: Annotated[int, Query(ge=1, le=1440)] = 60,
) -> list[ZoneMetric]:
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return list(
        await db.scalars(
            select(ZoneMetric)
            .where(ZoneMetric.zone_id == zone_id, ZoneMetric.at >= since)
            .order_by(ZoneMetric.at)
        )
    )


@router.post("/metrics", status_code=202)
async def push_metric(body: ZoneMetricIn, _: CurrentUser, db: DB) -> dict:
    """HTTP fallback for edge nodes that can't reach the MQTT broker."""
    db.add(
        ZoneMetric(
            at=body.at or datetime.now(timezone.utc),
            zone_id=body.zone_id,
            head_count=body.head_count,
            density=body.density,
            flow_in=body.flow_in,
            flow_out=body.flow_out,
            mean_speed=body.mean_speed,
            flow_bearing=body.flow_bearing,
        )
    )
    return {"accepted": True}


@router.get("/devices", response_model=list[DeviceOut])
async def list_devices(_: CurrentUser, db: DB) -> list[Device]:
    return list(await db.scalars(select(Device).order_by(Device.id)))


@router.post("/devices/cameras", response_model=DeviceOut, status_code=201)
async def create_camera(body: CameraCreate, user: Supervisor, db: DB) -> Device:
    """Add a camera to inventory without probing an untrusted source URL."""
    if await db.get(Device, body.id):
        raise HTTPException(status_code=409, detail="a device with this id already exists")
    if body.zone_id is not None and await db.get(Zone, body.zone_id) is None:
        raise HTTPException(status_code=404, detail="no such zone")

    config: dict[str, object] = {"source_type": body.source_type}
    if body.source_type == "usb":
        config["camera_index"] = body.camera_index
    elif body.source_type == "mjpeg":
        config["mjpeg"] = body.source_url
    elif body.source_type == "snapshot":
        config["snapshot"] = body.source_url
    else:
        config["rtsp"] = body.source_url

    device = Device(
        id=body.id, kind="camera", name=body.name, zone_id=body.zone_id,
        model=body.model, state="offline", config=config,
    )
    db.add(device)
    await audit(
        db, user, "device.camera.create", object_type="device", object_id=device.id,
        detail={"source_type": body.source_type, "zone_id": body.zone_id},
    )
    await db.flush()
    await hub.broadcast("device.state", {"id": device.id, "state": device.state})
    return device

@router.get("/devices/{device_id}", response_model=DeviceOut)
async def get_device(device_id: str, _: CurrentUser, db: DB) -> Device:
    device = await db.get(Device, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="no such device")
    return device


@router.patch("/devices/{device_id}/stream", response_model=DeviceOut)
async def set_device_stream(
    device_id: str, body: DeviceStreamIn, user: Supervisor, db: DB
) -> Device:
    """Set the browser-safe endpoints for a local camera bridge."""
    device = await db.get(Device, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="no such device")
    if device.kind != "camera":
        raise HTTPException(status_code=422, detail="device is not a camera")

    config = dict(device.config or {})
    for key, value in (("mjpeg", body.mjpeg), ("snapshot", body.snapshot), ("control", body.control)):
        if value:
            config[key] = value
        else:
            config.pop(key, None)
    device.config = config
    await audit(
        db, user, "device.stream.configure", object_type="device",
        object_id=device_id,
        detail={"mjpeg": bool(body.mjpeg), "snapshot": bool(body.snapshot), "control": bool(body.control)},
    )
    await hub.broadcast("device.state", {"id": device.id, "state": device.state})
    return device


@router.post("/devices/health", status_code=202)
async def push_health(body: HealthIn, _: CurrentUser, db: DB) -> dict:
    device = await db.get(Device, body.device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="unknown device")

    device.last_seen_at = datetime.now(timezone.utc)
    device.state = "online"
    db.add(
        DeviceHealth(
            device_id=body.device_id,
            cpu_pct=body.cpu_pct,
            mem_pct=body.mem_pct,
            gpu_pct=body.gpu_pct,
            temp_c=body.temp_c,
            disk_pct=body.disk_pct,
            uptime_s=body.uptime_s,
            fps=body.fps,
            dropped_frames=body.dropped_frames,
            rssi_dbm=body.rssi_dbm,
            extra=body.extra,
        )
    )
    return {"accepted": True}
