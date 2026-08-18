"""Turnstile / access gate control."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser, Operator, audit
from app.db import get_db
from app.models import FaceMatch, FaceSubject, Gate, GateEvent
from app.schemas import GateCommand, GateOut
from app.services import mqtt
from app.services.hub import hub

router = APIRouter(prefix="/gates", tags=["gates"])

DB = Annotated[AsyncSession, Depends(get_db)]


@router.get("", response_model=list[GateOut])
async def list_gates(_: CurrentUser, db: DB) -> list[Gate]:
    return list(await db.scalars(select(Gate).order_by(Gate.id)))


@router.post("/{gate_id}/command", response_model=GateOut)
async def command_gate(
    gate_id: str,
    body: GateCommand,
    user: Operator,
    request: Request,
    db: DB,
) -> Gate:
    """Manual override from the console. Always audited — a manually opened
    gate is the first thing an incident review looks for."""
    gate = await db.get(Gate, gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="no such gate")

    duration = body.duration_ms or gate.unlock_ms

    await mqtt.publish_command(
        gate.controller_id or gate_id,
        "gate",
        {
            "gate_id": gate_id,
            "action": body.action,
            "duration_ms": duration if body.action != "lock" else 0,
        },
    )

    gate.is_locked = body.action == "lock"
    db.add(
        GateEvent(
            gate_id=gate_id,
            decision="manual",
            reason=f"{body.action}: {body.reason}",
            operator_id=user.id,
        )
    )
    await audit(
        db, user, "gate.command",
        object_type="gate", object_id=gate_id,
        detail={"action": body.action, "reason": body.reason}, request=request,
    )
    await hub.broadcast(
        "gate.command",
        {"gate_id": gate_id, "action": body.action, "by": user.full_name},
    )
    return gate


async def open_gate_for_subject(
    db: AsyncSession,
    gate: Gate,
    subject: FaceSubject,
    match: FaceMatch,
) -> bool:
    """Unlock on a confirmed staff/VIP face match. Called by the FRS router.

    Returns False rather than raising if the broker is down — a failed
    unlock must still be recorded, and the operator can open manually.
    """
    if subject.consent_expires_at is not None:
        if subject.consent_expires_at < datetime.now(timezone.utc):
            db.add(
                GateEvent(
                    gate_id=gate.id,
                    subject_id=subject.id,
                    decision="denied",
                    reason="consent record expired",
                    match_id=match.id,
                )
            )
            return False

    try:
        await mqtt.publish_command(
            gate.controller_id or gate.id,
            "gate",
            {
                "gate_id": gate.id,
                "action": "unlock",
                "duration_ms": gate.unlock_ms,
            },
        )
    except RuntimeError:
        db.add(
            GateEvent(
                gate_id=gate.id,
                subject_id=subject.id,
                decision="denied",
                reason="controller unreachable",
                match_id=match.id,
            )
        )
        return False

    db.add(
        GateEvent(
            gate_id=gate.id,
            subject_id=subject.id,
            decision="granted",
            reason=f"face match, distance {match.distance}",
            match_id=match.id,
        )
    )
    await hub.broadcast(
        "gate.granted",
        {
            "gate_id": gate.id,
            "subject": subject.display_name,
            "distance": match.distance,
        },
    )
    return True


@router.get("/{gate_id}/events")
async def gate_history(
    gate_id: str,
    _: CurrentUser,
    db: DB,
    hours: Annotated[int, Query(ge=1, le=720)] = 24,
) -> list[dict]:
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = (
        await db.execute(
            select(GateEvent, FaceSubject.display_name)
            .outerjoin(FaceSubject, GateEvent.subject_id == FaceSubject.id)
            .where(GateEvent.gate_id == gate_id, GateEvent.at >= since)
            .order_by(desc(GateEvent.at))
            .limit(500)
        )
    ).all()

    return [
        {
            "id": e.id,
            "at": e.at.isoformat(),
            "decision": e.decision,
            "reason": e.reason,
            "subject": name,
        }
        for e, name in rows
    ]
