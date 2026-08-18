"""Offline stampede analysis of uploaded recordings.

Upload a video, get a verdict. The analysis itself runs in the `analyzer`
service — the CV stack (torch, ultralytics, opencv) is several GB and has no
business in the API image, and an analysis pegs a core for minutes, which is
not something to do inside a request handler.

    POST   /analysis              upload, returns a queued job
    GET    /analysis              the queue, newest first
    GET    /analysis/{id}         one job with its full report
    DELETE /analysis/{id}         remove the job and its video

    POST   /analysis/claim        worker: take the oldest queued job
    PATCH  /analysis/{id}/progress worker: heartbeat
    POST   /analysis/{id}/result  worker: hand back the report
    GET    /analysis/{id}/video   worker/console: a short-lived download URL
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser, Operator, audit
from app.config import settings
from app.db import get_db
from app.models import AnalysisJob
from app.schemas import (
    AnalysisClaim,
    AnalysisDetail,
    AnalysisOut,
    AnalysisResult,
)
from app.services import storage
from app.services.hub import hub

log = logging.getLogger(__name__)

router = APIRouter(prefix="/analysis", tags=["analysis"])

DB = Annotated[AsyncSession, Depends(get_db)]

# 2 GB. Large enough for an hour of 1080p H.264, small enough that a
# mis-drag of a disk image is rejected rather than filling the volume.
MAX_BYTES = 2 * 1024 * 1024 * 1024

# Containers OpenCV can open through FFmpeg. Checked on the extension only —
# the analyzer reports a clear "unsupported container or codec" if the bytes
# turn out not to match, and guessing from magic numbers here would duplicate
# that check without improving it.
ALLOWED_SUFFIXES = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".mpg", ".mpeg"}

# A job that claims to be running but has not checked in for this long was
# almost certainly killed. Re-queue it rather than leaving it wedged.
STALE_RUNNING = timedelta(minutes=30)


@router.post("", response_model=AnalysisOut, status_code=status.HTTP_202_ACCEPTED)
async def upload(
    user: Operator,
    db: DB,
    file: Annotated[UploadFile, File()],
    area_sqm: Annotated[float | None, Form()] = None,
) -> AnalysisJob:
    """Queue a recording for analysis.

    `area_sqm` is the ground area the frame covers. Supplying it is what makes
    persons/m² — and therefore the stampede precursor rule — computable at all.
    Omitting it is allowed and the resulting report says which rules could not
    run, rather than inventing a scale.
    """
    name = file.filename or "upload"
    suffix = ("." + name.rsplit(".", 1)[-1]).lower() if "." in name else ""
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"unsupported container '{suffix or name}'; expected one of "
                   + ", ".join(sorted(ALLOWED_SUFFIXES)),
        )

    body = await file.read()
    if not body:
        raise HTTPException(status_code=400, detail="the uploaded file is empty")
    if len(body) > MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"{len(body) / 1e9:.1f} GB exceeds the {MAX_BYTES / 1e9:.0f} GB limit",
        )
    if area_sqm is not None and not (1.0 <= area_sqm <= 100_000.0):
        raise HTTPException(
            status_code=422,
            detail="area_sqm must be between 1 and 100000 m², or omitted",
        )

    job_id = uuid.uuid4()
    key = f"analysis/{job_id}{suffix}"
    try:
        storage.put(
            settings.minio_bucket_clips, key, body,
            file.content_type or "application/octet-stream",
        )
    except Exception as exc:
        log.exception("upload to object store failed")
        raise HTTPException(
            status_code=502, detail="could not store the video"
        ) from exc

    job = AnalysisJob(
        id=job_id,
        filename=name,
        object_key=key,
        size_bytes=len(body),
        area_sqm=area_sqm,
        state="queued",
        requested_by=user.id,
    )
    db.add(job)
    await audit(
        db, user, "analysis.upload",
        object_type="analysis", object_id=str(job_id),
        detail={"filename": name, "bytes": len(body), "area_sqm": area_sqm},
    )
    await db.flush()

    await hub.broadcast(
        "analysis.queued", {"id": str(job_id), "filename": name}
    )
    log.info("analysis queued %s (%s, %.1f MB)", job_id, name, len(body) / 1e6)
    return job


@router.get("", response_model=list[AnalysisOut])
async def list_jobs(_: CurrentUser, db: DB, limit: int = 50) -> list[AnalysisJob]:
    return list(
        await db.scalars(
            select(AnalysisJob)
            .order_by(desc(AnalysisJob.created_at))
            .limit(min(limit, 200))
        )
    )


@router.get("/{job_id}", response_model=AnalysisDetail)
async def get_job(job_id: uuid.UUID, _: CurrentUser, db: DB) -> AnalysisJob:
    job = await db.get(AnalysisJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such analysis")
    return job


@router.delete("/{job_id}", status_code=204, response_model=None)
async def delete_job(job_id: uuid.UUID, user: Operator, db: DB) -> None:
    job = await db.get(AnalysisJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such analysis")

    # Remove the video too — an uploaded recording of a crowd is personal data
    # under DPDP, and keeping it after the operator deleted the job would be
    # retention nobody agreed to (doc 11).
    try:
        storage.client().remove_object(settings.minio_bucket_clips, job.object_key)
    except Exception:
        log.warning("could not remove %s; deleting the row anyway", job.object_key)

    await audit(
        db, user, "analysis.delete",
        object_type="analysis", object_id=str(job_id),
        detail={"filename": job.filename},
    )
    await db.delete(job)


@router.get("/{job_id}/video")
async def video_url(job_id: uuid.UUID, _: CurrentUser, db: DB) -> dict:
    """A short-lived direct URL, so neither the API nor the console proxies
    gigabytes of video through itself."""
    job = await db.get(AnalysisJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such analysis")

    url = storage.presigned_get(settings.minio_bucket_clips, job.object_key, 60)
    if url is None:
        raise HTTPException(status_code=404, detail="the video is no longer stored")
    return {"url": url, "expires_in": 3600}


# ── Worker endpoints ──────────────────────────────────────────────────────

@router.post("/claim", response_model=AnalysisDetail | None)
async def claim(user: Operator, db: DB) -> AnalysisJob | None:
    """Take the oldest queued job, or re-take one whose worker died.

    `WITH FOR UPDATE SKIP LOCKED` is what makes this safe to run from more
    than one analyzer: two workers polling at the same instant take different
    rows instead of both taking the first one.
    """
    stale_cutoff = datetime.now(timezone.utc) - STALE_RUNNING

    job = await db.scalar(
        select(AnalysisJob)
        .where(
            (AnalysisJob.state == "queued")
            | (
                (AnalysisJob.state == "running")
                & (AnalysisJob.started_at < stale_cutoff)
            )
        )
        .order_by(AnalysisJob.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None

    if job.state == "running":
        log.warning(
            "re-queuing %s — running since %s with no heartbeat",
            job.id, job.started_at,
        )
    job.state = "running"
    job.started_at = datetime.now(timezone.utc)
    job.progress = 0
    job.error = None
    await db.flush()

    await hub.broadcast("analysis.started", {"id": str(job.id)})
    log.info("analysis %s claimed by %s", job.id, user.email)
    return job


@router.patch("/{job_id}/progress", response_model=None, status_code=204)
async def set_progress(
    job_id: uuid.UUID, body: AnalysisClaim, _: Operator, db: DB
) -> None:
    job = await db.get(AnalysisJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such analysis")
    job.progress = body.progress
    # Not broadcast: at one heartbeat a second per job this would be the
    # noisiest topic on the bus, and the console polls the queue anyway.


@router.post("/{job_id}/result", response_model=AnalysisOut)
async def set_result(
    job_id: uuid.UUID, body: AnalysisResult, _: Operator, db: DB
) -> AnalysisJob:
    job = await db.get(AnalysisJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such analysis")

    job.state = body.state
    job.finished_at = datetime.now(timezone.utc)
    job.progress = 1 if body.state == "done" else job.progress
    job.report = body.report
    job.error = body.error

    if body.report:
        # The worker analyses a temp file named after the job id, so the name
        # it reports is that, not what the operator uploaded. This row holds
        # the authoritative filename — use it, or the report header shows a
        # UUID where a person expects 'concourse-cctv.mp4'.
        body.report["video"] = job.filename

        # Denormalised so the queue lists and sorts without deserialising a
        # per-second sample series for every row.
        job.verdict = body.report.get("verdict")
        job.confidence = body.report.get("confidence")

    await db.flush()
    await hub.broadcast(
        "analysis.finished",
        {
            "id": str(job.id),
            "state": job.state,
            "verdict": job.verdict,
            "filename": job.filename,
        },
    )
    log.info(
        "analysis %s %s%s", job.id, job.state,
        f" — {job.verdict}" if job.verdict else "",
    )
    return job
