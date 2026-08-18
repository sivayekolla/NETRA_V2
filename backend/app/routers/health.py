"""Liveness and full-system health."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.config import settings
from app.db import get_db
from app.models import Device, Incident
from app.schemas import SystemHealth
from app.services import frs, mqtt, storage

router = APIRouter(tags=["health"])

DB = Annotated[AsyncSession, Depends(get_db)]


@router.get("/health")
async def liveness() -> dict:
    """Cheap check for the container healthcheck and load balancer."""
    return {"status": "ok", "version": __version__, "site": settings.site_id}


@router.get("/health/full", response_model=SystemHealth)
async def full_health(db: DB) -> SystemHealth:
    db_ok = True
    try:
        await db.execute(select(1))
    except Exception:
        db_ok = False

    devices_total = await db.scalar(select(func.count()).select_from(Device)) or 0
    devices_online = (
        await db.scalar(
            select(func.count()).select_from(Device).where(Device.state == "online")
        )
        or 0
    )
    open_incidents = (
        await db.scalar(
            select(func.count())
            .select_from(Incident)
            .where(Incident.state.in_(("new", "acknowledged", "dispatched")))
        )
        or 0
    )

    mqtt_ok = mqtt.is_connected()
    store_ok = storage.healthy()
    vector_ok = await frs.healthy() if settings.frs_enabled else True

    # The database is the only hard dependency — without it nothing works.
    # Losing MQTT or the object store degrades the system but the console
    # can still serve history, so don't report a full outage.
    if not db_ok:
        status = "down"
    elif not (mqtt_ok and store_ok and vector_ok) or devices_online < devices_total:
        status = "degraded"
    else:
        status = "ok"

    return SystemHealth(
        status=status,
        site_id=settings.site_id,
        version=__version__,
        database=db_ok,
        mqtt=mqtt_ok,
        object_store=store_ok,
        vector_store=vector_ok,
        devices_online=devices_online,
        devices_total=devices_total,
        open_incidents=open_incidents,
    )
