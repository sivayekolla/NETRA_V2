"""Face recognition: enrolment, identification and erasure.

Enrolment and erasure are supervisor-and-above. Identification is called by
the edge worker with an operator-tier service account.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Operator, Supervisor, audit
from app.config import settings
from app.db import get_db
from app.models import Event, FaceMatch, FaceSubject, FaceTemplate, Gate
from app.schemas import FaceMatchOut, FaceProbe, SubjectCreate, SubjectOut
from app.services import frs
from app.services.incidents import ingest_event

router = APIRouter(prefix="/frs", tags=["frs"])

DB = Annotated[AsyncSession, Depends(get_db)]


def _require_enabled() -> None:
    if not settings.frs_enabled:
        raise HTTPException(
            status_code=503,
            detail=(
                "FRS is disabled. Set FRS_ENABLED=true only after completing "
                "the DPDP assessment in docs/11_Privacy_and_DPDP_Compliance.md."
            ),
        )


@router.get("/subjects", response_model=list[SubjectOut])
async def list_subjects(
    _: Supervisor,
    db: DB,
    category: str | None = None,
    active_only: bool = True,
) -> list[SubjectOut]:
    stmt = select(
        FaceSubject, func.count(FaceTemplate.id).label("template_count")
    ).outerjoin(FaceTemplate).group_by(FaceSubject.id)

    if category:
        stmt = stmt.where(FaceSubject.category == category)
    if active_only:
        stmt = stmt.where(FaceSubject.is_active.is_(True))

    rows = (await db.execute(stmt.order_by(FaceSubject.display_name))).all()
    return [
        SubjectOut.model_validate(
            {**subject.__dict__, "template_count": count}
        )
        for subject, count in rows
    ]


@router.post("/subjects", response_model=SubjectOut, status_code=201)
async def create_subject(
    body: SubjectCreate, user: Supervisor, request: Request, db: DB
) -> SubjectOut:
    _require_enabled()

    subject = FaceSubject(
        display_name=body.display_name,
        category=body.category,
        external_ref=body.external_ref,
        consent_ref=body.consent_ref,
        consent_expires_at=body.consent_expires_at,
        notes=body.notes,
        enrolled_by=user.id,
    )
    db.add(subject)
    await db.flush()

    await audit(
        db, user, "frs.subject.create",
        object_type="face_subject", object_id=str(subject.id),
        detail={"category": body.category}, request=request,
    )
    return SubjectOut.model_validate({**subject.__dict__, "template_count": 0})


@router.post("/subjects/{subject_id}/templates", status_code=201)
async def add_template(
    subject_id: uuid.UUID,
    body: FaceProbe,
    user: Supervisor,
    request: Request,
    db: DB,
) -> dict:
    """Attach an embedding to a subject. Multiple templates per subject
    improve recall across pose and lighting; three to five is typical."""
    _require_enabled()

    subject = await db.get(FaceSubject, subject_id)
    if subject is None:
        raise HTTPException(status_code=404, detail="no such subject")

    try:
        template = await frs.enrol(
            db, subject, body.embedding,
            quality=body.quality, image_key=body.snapshot_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    await audit(
        db, user, "frs.template.add",
        object_type="face_subject", object_id=str(subject.id), request=request,
    )
    return {"template_id": str(template.id), "vector_id": str(template.vector_id)}


@router.delete("/subjects/{subject_id}/biometrics", status_code=200)
async def erase_biometrics(
    subject_id: uuid.UUID, user: Supervisor, request: Request, db: DB
) -> dict:
    """DPDP erasure: drop every face vector for this subject."""
    subject = await db.get(FaceSubject, subject_id)
    if subject is None:
        raise HTTPException(status_code=404, detail="no such subject")

    removed = await frs.forget_subject(db, subject)
    subject.is_active = False

    await audit(
        db, user, "frs.subject.erase",
        object_type="face_subject", object_id=str(subject.id),
        detail={"templates_removed": removed}, request=request,
    )
    return {"templates_removed": removed}


@router.post("/identify")
async def identify(body: FaceProbe, user: Operator, db: DB) -> dict:
    """1:N search from an edge probe. Raises a watchlist incident on a hit,
    and unlocks the gate for staff/VIP subjects at a gate camera."""
    _require_enabled()

    match, subject = await frs.identify(
        db, body.embedding, body.device_id, snapshot_key=body.snapshot_key
    )

    gate_opened = False
    if subject is not None:
        if subject.category == "watchlist":
            await ingest_event(
                db,
                Event(
                    at=datetime.now(timezone.utc),
                    kind="face_match",
                    severity="high",
                    device_id=body.device_id,
                    confidence=1.0 - match.distance,
                    payload={
                        "subject_id": str(subject.id),
                        "subject_name": subject.display_name,
                        "distance": match.distance,
                        "match_id": str(match.id),
                    },
                    snapshot_key=body.snapshot_key,
                ),
            )
        elif subject.category in ("staff", "vip"):
            gate = await db.scalar(
                select(Gate).where(Gate.camera_id == body.device_id)
            )
            if gate is not None:
                from app.routers.gates import open_gate_for_subject

                gate_opened = await open_gate_for_subject(
                    db, gate, subject, match
                )

    match.gate_opened = gate_opened

    return {
        "matched": match.matched,
        "match_id": str(match.id),
        "distance": match.distance,
        "subject": (
            {
                "id": str(subject.id),
                "name": subject.display_name,
                "category": subject.category,
            }
            if subject
            else None
        ),
        "gate_opened": gate_opened,
    }


@router.get("/matches", response_model=list[FaceMatchOut])
async def recent_matches(
    _: Supervisor,
    db: DB,
    matched_only: bool = True,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[FaceMatchOut]:
    stmt = (
        select(FaceMatch, FaceSubject.display_name)
        .outerjoin(FaceSubject, FaceMatch.subject_id == FaceSubject.id)
        .order_by(desc(FaceMatch.at))
        .limit(limit)
    )
    if matched_only:
        stmt = stmt.where(FaceMatch.matched.is_(True))

    rows = (await db.execute(stmt)).all()
    return [
        FaceMatchOut.model_validate({**m.__dict__, "subject_name": name})
        for m, name in rows
    ]
