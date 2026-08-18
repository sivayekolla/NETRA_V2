"""Light Management System endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser, Operator, Supervisor, audit
from app.db import get_db
from app.models import LightFixture, LightSchedule, LightTelemetry
from app.schemas import FixtureCommand, FixtureOut, ScheduleIn
from app.services import lms

router = APIRouter(prefix="/lms", tags=["lms"])

DB = Annotated[AsyncSession, Depends(get_db)]


@router.get("/fixtures", response_model=list[FixtureOut])
async def list_fixtures(
    _: CurrentUser, db: DB, zone_id: int | None = None
) -> list[LightFixture]:
    stmt = select(LightFixture).order_by(LightFixture.id)
    if zone_id is not None:
        stmt = stmt.where(LightFixture.zone_id == zone_id)
    return list(await db.scalars(stmt))


@router.post("/fixtures/{fixture_id}/command", response_model=FixtureOut)
async def command_fixture(
    fixture_id: str,
    body: FixtureCommand,
    user: Operator,
    request: Request,
    db: DB,
) -> LightFixture:
    fixture = await db.get(LightFixture, fixture_id)
    if fixture is None:
        raise HTTPException(status_code=404, detail="no such fixture")

    # Only a supervisor may pull a fixture out of emergency mode — an
    # operator clearing it mid-incident would darken a zone responders
    # are still working in.
    if fixture.mode == "emergency" and body.mode != "emergency":
        from app.auth import ROLE_RANK

        if ROLE_RANK.get(user.role, -1) < ROLE_RANK["supervisor"]:
            raise HTTPException(
                status_code=403,
                detail="clearing emergency lighting requires supervisor role",
            )

    await lms.apply_level(db, fixture, body.level, body.mode, reason=body.reason)
    await audit(
        db, user, "lms.command",
        object_type="light_fixture", object_id=fixture_id,
        detail={"level": body.level, "mode": body.mode, "reason": body.reason},
        request=request,
    )
    return fixture


@router.post("/zones/{zone_id}/emergency", status_code=200)
async def zone_emergency(
    zone_id: int,
    on: bool,
    user: Supervisor,
    request: Request,
    db: DB,
) -> dict:
    count = await lms.set_zone_emergency(db, zone_id, on)
    await audit(
        db, user, "lms.zone_emergency",
        object_type="zone", object_id=str(zone_id),
        detail={"on": on, "fixtures": count}, request=request,
    )
    return {"fixtures_affected": count, "emergency": on}


@router.get("/schedules")
async def list_schedules(_: CurrentUser, db: DB) -> list[dict]:
    rows = await db.scalars(select(LightSchedule).order_by(LightSchedule.id))
    return [
        {
            "id": s.id,
            "fixture_id": s.fixture_id,
            "zone_id": s.zone_id,
            "on_at": s.on_at.isoformat() if s.on_at else None,
            "off_at": s.off_at.isoformat() if s.off_at else None,
            "solar_on": s.solar_on,
            "solar_off": s.solar_off,
            "level": s.level,
            "days_mask": s.days_mask,
            "enabled": s.enabled,
        }
        for s in rows
    ]


@router.post("/schedules", status_code=201)
async def create_schedule(
    body: ScheduleIn, user: Supervisor, request: Request, db: DB
) -> dict:
    sched = LightSchedule(**body.model_dump())
    db.add(sched)
    await db.flush()

    await audit(
        db, user, "lms.schedule.create",
        object_type="light_schedule", object_id=str(sched.id), request=request,
    )
    return {"id": sched.id}


@router.delete("/schedules/{schedule_id}", status_code=204, response_model=None)
async def delete_schedule(
    schedule_id: int, user: Supervisor, request: Request, db: DB
) -> None:
    sched = await db.get(LightSchedule, schedule_id)
    if sched is None:
        raise HTTPException(status_code=404, detail="no such schedule")

    await db.delete(sched)
    await audit(
        db, user, "lms.schedule.delete",
        object_type="light_schedule", object_id=str(schedule_id), request=request,
    )


@router.post("/schedules/evaluate")
async def force_evaluate(user: Supervisor, db: DB) -> dict:
    """Run the scheduler immediately instead of waiting for the next tick."""
    changed = await lms.evaluate_schedules(db)
    return {"fixtures_changed": changed}


@router.get("/telemetry/{fixture_id}")
async def fixture_telemetry(
    fixture_id: str,
    _: CurrentUser,
    db: DB,
    hours: Annotated[int, Query(ge=1, le=720)] = 24,
) -> list[dict]:
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = await db.scalars(
        select(LightTelemetry)
        .where(
            LightTelemetry.fixture_id == fixture_id,
            LightTelemetry.at >= since,
        )
        .order_by(LightTelemetry.at)
    )
    return [
        {
            "at": r.at.isoformat(),
            "level": r.level,
            "watts": float(r.watts) if r.watts is not None else None,
            "voltage": float(r.voltage) if r.voltage is not None else None,
            "fault": r.fault,
        }
        for r in rows
    ]


@router.get("/faults")
async def active_faults(_: CurrentUser, db: DB) -> list[dict]:
    """Fixtures whose most recent telemetry reported a fault."""
    fixtures = list(await db.scalars(select(LightFixture)))
    faults = []

    for fixture in fixtures:
        latest = await db.scalar(
            select(LightTelemetry)
            .where(LightTelemetry.fixture_id == fixture.id)
            .order_by(desc(LightTelemetry.at))
            .limit(1)
        )
        if latest is not None and latest.fault:
            faults.append(
                {
                    "fixture_id": fixture.id,
                    "name": fixture.name,
                    "zone_id": fixture.zone_id,
                    "commanded_level": fixture.level,
                    "measured_watts": float(latest.watts)
                    if latest.watts is not None
                    else None,
                    "since": latest.at.isoformat(),
                }
            )
    return faults
