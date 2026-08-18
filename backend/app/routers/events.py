"""Detector events and the operator incident queue."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser, Operator, audit
from app.db import get_db
from app.models import Event, Incident
from app.schemas import (
    EventIn,
    EventOut,
    IncidentAck,
    IncidentOut,
    IncidentResolve,
    Severity,
)
from app.services import lms
from app.services.hub import hub
from app.services.incidents import ingest_event

router = APIRouter(tags=["events"])

DB = Annotated[AsyncSession, Depends(get_db)]

OPEN_STATES = ("new", "acknowledged", "dispatched")


@router.post("/events", status_code=202)
async def post_event(body: EventIn, _: CurrentUser, db: DB) -> dict:
    """HTTP ingest path. The normal path is MQTT; this is the fallback."""
    event = Event(
        at=body.at or datetime.now(timezone.utc),
        kind=body.kind,
        severity=body.severity,
        device_id=body.device_id,
        zone_id=body.zone_id,
        confidence=body.confidence,
        track_id=body.track_id,
        payload=body.payload,
        snapshot_key=body.snapshot_key,
        clip_key=body.clip_key,
    )
    incident = await ingest_event(db, event)
    return {
        "accepted": True,
        "event_id": str(event.id),
        "incident_id": str(incident.id) if incident else None,
    }


@router.get("/events", response_model=list[EventOut])
async def list_events(
    _: CurrentUser,
    db: DB,
    minutes: Annotated[int, Query(ge=1, le=10080)] = 60,
    kind: str | None = None,
    zone_id: int | None = None,
    severity: Severity | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[Event]:
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    stmt = select(Event).where(Event.at >= since)

    if kind:
        stmt = stmt.where(Event.kind == kind)
    if zone_id is not None:
        stmt = stmt.where(Event.zone_id == zone_id)
    if severity:
        stmt = stmt.where(Event.severity == severity)

    stmt = stmt.order_by(desc(Event.at)).limit(limit)
    return list(await db.scalars(stmt))


# ── Incidents ──────────────────────────────────────────────────

@router.get("/incidents", response_model=list[IncidentOut])
async def list_incidents(
    _: CurrentUser,
    db: DB,
    state: str | None = None,
    open_only: bool = True,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[Incident]:
    stmt = select(Incident)
    if state:
        stmt = stmt.where(Incident.state == state)
    elif open_only:
        stmt = stmt.where(Incident.state.in_(OPEN_STATES))

    stmt = stmt.order_by(desc(Incident.opened_at)).limit(limit)
    return list(await db.scalars(stmt))


@router.get("/incidents/{incident_id}", response_model=IncidentOut)
async def get_incident(incident_id: uuid.UUID, _: CurrentUser, db: DB) -> Incident:
    incident = await db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="no such incident")
    return incident


@router.get("/incidents/{incident_id}/events", response_model=list[EventOut])
async def incident_events(
    incident_id: uuid.UUID, _: CurrentUser, db: DB
) -> list[Event]:
    return list(
        await db.scalars(
            select(Event)
            .where(Event.incident_id == incident_id)
            .order_by(Event.at)
        )
    )


@router.post("/incidents/{incident_id}/ack", response_model=IncidentOut)
async def acknowledge(
    incident_id: uuid.UUID,
    body: IncidentAck,
    user: Operator,
    request: Request,
    db: DB,
) -> Incident:
    incident = await db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="no such incident")
    if incident.state != "new":
        raise HTTPException(
            status_code=409, detail=f"incident is already '{incident.state}'"
        )

    incident.state = "acknowledged"
    incident.acknowledged_at = datetime.now(timezone.utc)
    incident.acknowledged_by = user.id
    incident.assigned_to = user.id
    if body.note:
        incident.summary = f"{incident.summary or ''}\n[ack] {body.note}".strip()

    await audit(
        db, user, "incident.ack",
        object_type="incident", object_id=str(incident.id), request=request,
    )
    await hub.broadcast(
        "incident.updated",
        {"id": str(incident.id), "state": incident.state, "by": user.full_name},
    )
    return incident


@router.post("/incidents/{incident_id}/dispatch", response_model=IncidentOut)
async def dispatch(
    incident_id: uuid.UUID, user: Operator, request: Request, db: DB
) -> Incident:
    """Mark responders as sent. For high-severity zones this also forces the
    lighting in that zone to full so responders arrive to a lit area."""
    incident = await db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="no such incident")
    if incident.state in ("resolved", "false_positive"):
        raise HTTPException(status_code=409, detail="incident is closed")

    incident.state = "dispatched"
    incident.assigned_to = user.id

    if incident.zone_id and incident.severity in ("high", "critical"):
        await lms.set_zone_emergency(db, incident.zone_id, True)

    await audit(
        db, user, "incident.dispatch",
        object_type="incident", object_id=str(incident.id), request=request,
    )
    await hub.broadcast(
        "incident.updated", {"id": str(incident.id), "state": "dispatched"}
    )
    return incident


@router.post("/incidents/{incident_id}/resolve", response_model=IncidentOut)
async def resolve(
    incident_id: uuid.UUID,
    body: IncidentResolve,
    user: Operator,
    request: Request,
    db: DB,
) -> Incident:
    incident = await db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="no such incident")
    if incident.closed_at is not None:
        raise HTTPException(status_code=409, detail="incident is already closed")

    incident.state = "false_positive" if body.false_positive else "resolved"
    incident.closed_at = datetime.now(timezone.utc)
    incident.resolution = body.resolution

    # Release emergency lighting once nothing else is open in that zone.
    if incident.zone_id:
        still_open = await db.scalar(
            select(Incident.id).where(
                Incident.zone_id == incident.zone_id,
                Incident.state.in_(OPEN_STATES),
                Incident.id != incident.id,
                Incident.severity.in_(("high", "critical")),
            ).limit(1)
        )
        if still_open is None:
            await lms.set_zone_emergency(db, incident.zone_id, False)

    await audit(
        db, user, "incident.resolve",
        object_type="incident", object_id=str(incident.id),
        detail={"state": incident.state}, request=request,
    )
    await hub.broadcast(
        "incident.updated", {"id": str(incident.id), "state": incident.state}
    )
    return incident
