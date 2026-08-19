"""NETRA-3 command-tier API.

Owns three long-running background tasks alongside the HTTP server:

  mqtt bridge      uplink from the edge node and STM32 controller
  lms scheduler    evaluates lighting schedules once a minute
  watchdog         marks devices offline when they stop reporting
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy import select

from app import __version__
from app.auth import bootstrap_admin
from app.config import settings
from app.db import SessionLocal
from app.models import Device, Event
from app.routers import (
    analysis,
    auth_router,
    crowd,
    clients,
    events,
    frs_router,
    gates,
    health,
    lms_router,
    topology,
    ws,
)
from app.services import frs, lms, mqtt, storage
from app.services.hub import hub
from app.services.incidents import ingest_event

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
)
log = logging.getLogger("netra")

# A device that hasn't reported within this window is presumed offline.
# Edge nodes publish health every 10 s and the MCU every 15 s, so 60 s is
# four missed reports — long enough to ride out a brief network blip.
OFFLINE_AFTER = timedelta(seconds=60)


async def watchdog(stop: asyncio.Event, interval: int = 20) -> None:
    """Flip devices to offline when they go quiet, and raise one incident."""
    while not stop.is_set():
        try:
            cutoff = datetime.now(timezone.utc) - OFFLINE_AFTER
            async with SessionLocal() as db:
                stale = await db.scalars(
                    select(Device).where(
                        Device.state.in_(("online", "degraded")),
                        Device.last_seen_at.is_not(None),
                        Device.last_seen_at < cutoff,
                    )
                )
                for device in stale:
                    device.state = "offline"
                    log.warning("device %s went offline", device.id)

                    await ingest_event(
                        db,
                        Event(
                            at=datetime.now(timezone.utc),
                            kind="device_offline",
                            severity="medium",
                            device_id=device.id,
                            zone_id=device.zone_id,
                            payload={
                                "last_seen": device.last_seen_at.isoformat()
                                if device.last_seen_at
                                else None,
                            },
                        ),
                    )
                    await hub.broadcast(
                        "device.state",
                        {"device_id": device.id, "state": "offline"},
                    )
                await db.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("watchdog tick failed")

        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    stop = asyncio.Event()

    async with SessionLocal() as db:
        await bootstrap_admin(db)

    try:
        storage.ensure_buckets()
    except Exception:
        log.exception("could not reach MinIO at startup; clips will fail")

    if settings.frs_enabled:
        try:
            await frs.ensure_collection()
        except Exception:
            log.exception("could not reach Qdrant at startup; FRS will fail")

    tasks = [
        asyncio.create_task(mqtt.run_bridge(stop), name="mqtt"),
        asyncio.create_task(lms.run_scheduler(stop), name="lms-scheduler"),
        asyncio.create_task(watchdog(stop), name="watchdog"),
    ]
    log.info("NETRA-3 backend %s up — site %s", __version__, settings.site_id)

    try:
        yield
    finally:
        stop.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        log.info("backend shut down cleanly")


app = FastAPI(
    title="NETRA-3 Command Tier",
    description=(
        "Edge-AI crowd safety, face recognition, lighting management and "
        "access control for the NETRA-3 reference site."
    ),
    version=__version__,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=r"^https?://(?:(?:localhost|127\.0\.0\.1)|(?:\d{1,3}\.){3}\d{1,3})(?::\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

API = "/api/v1"
app.include_router(health.router, prefix=API)
app.include_router(auth_router.router, prefix=API)
app.include_router(topology.router, prefix=API)
app.include_router(events.router, prefix=API)
app.include_router(frs_router.router, prefix=API)
app.include_router(lms_router.router, prefix=API)
app.include_router(gates.router, prefix=API)
app.include_router(analysis.router, prefix=API)
app.include_router(crowd.router, prefix=API)
app.include_router(clients.router, prefix=API)
app.include_router(ws.router)

Instrumentator().instrument(app).expose(app, endpoint="/metrics")
