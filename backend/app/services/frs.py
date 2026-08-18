"""Face Recognition Service — enrolment and 1:N search.

Embeddings live in Qdrant (cosine metric, 512-d ArcFace vectors). Postgres
keeps the identity, the consent record and the audit trail; Qdrant holds only
the vector plus a subject id, so the biometric store can be wiped and rebuilt
without losing provenance.

Distance convention: Qdrant returns cosine *similarity* in [-1, 1]. We convert
to a distance (1 - similarity) so that "lower is a closer match", matching the
FRS_MATCH_THRESHOLD semantics used everywhere else.
"""

from __future__ import annotations

import logging
import uuid

from qdrant_client import AsyncQdrantClient, models
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import FaceMatch, FaceSubject, FaceTemplate

log = logging.getLogger(__name__)

VECTOR_SIZE = 512

_client: AsyncQdrantClient | None = None


def client() -> AsyncQdrantClient:
    global _client
    if _client is None:
        _client = AsyncQdrantClient(url=settings.qdrant_url)
    return _client


async def ensure_collection() -> None:
    qc = client()
    existing = {c.name for c in (await qc.get_collections()).collections}
    if settings.qdrant_collection in existing:
        return

    await qc.create_collection(
        collection_name=settings.qdrant_collection,
        vectors_config=models.VectorParams(
            size=VECTOR_SIZE, distance=models.Distance.COSINE
        ),
    )
    # Category is the hot filter: watchlist-only mode searches just that slice.
    await qc.create_payload_index(
        collection_name=settings.qdrant_collection,
        field_name="category",
        field_schema=models.PayloadSchemaType.KEYWORD,
    )
    log.info("created Qdrant collection %s", settings.qdrant_collection)


async def healthy() -> bool:
    try:
        await client().get_collections()
        return True
    except Exception:
        return False


async def enrol(
    db: AsyncSession,
    subject: FaceSubject,
    embedding: list[float],
    *,
    quality: float | None = None,
    image_key: str | None = None,
) -> FaceTemplate:
    """Add one face template to an existing subject."""
    if len(embedding) != VECTOR_SIZE:
        raise ValueError(
            f"expected a {VECTOR_SIZE}-d embedding, got {len(embedding)}"
        )

    await ensure_collection()
    vector_id = uuid.uuid4()

    await client().upsert(
        collection_name=settings.qdrant_collection,
        points=[
            models.PointStruct(
                id=str(vector_id),
                vector=embedding,
                payload={
                    "subject_id": str(subject.id),
                    "category": subject.category,
                    "display_name": subject.display_name,
                },
            )
        ],
        wait=True,
    )

    template = FaceTemplate(
        subject_id=subject.id,
        vector_id=vector_id,
        quality=quality,
        image_key=image_key,
    )
    db.add(template)
    return template


async def forget_subject(db: AsyncSession, subject: FaceSubject) -> int:
    """Erase every biometric template for a subject (DPDP erasure request).

    The subject row and its audit history stay; only the vectors and template
    records go. Returns the number of templates removed.
    """
    templates = (
        await db.scalars(
            select(FaceTemplate).where(FaceTemplate.subject_id == subject.id)
        )
    ).all()
    if not templates:
        return 0

    await client().delete(
        collection_name=settings.qdrant_collection,
        points_selector=models.PointIdsList(
            points=[str(t.vector_id) for t in templates]
        ),
        wait=True,
    )
    for t in templates:
        await db.delete(t)

    log.info("erased %s template(s) for subject %s", len(templates), subject.id)
    return len(templates)


async def search(
    embedding: list[float], *, watchlist_only: bool | None = None, limit: int = 3
) -> list[tuple[uuid.UUID, str, str, float]]:
    """1:N search. Returns (subject_id, name, category, distance) best-first."""
    if len(embedding) != VECTOR_SIZE:
        raise ValueError(f"expected a {VECTOR_SIZE}-d embedding")

    await ensure_collection()

    if watchlist_only is None:
        watchlist_only = settings.frs_watchlist_only

    flt = None
    if watchlist_only:
        flt = models.Filter(
            must=[
                models.FieldCondition(
                    key="category", match=models.MatchValue(value="watchlist")
                )
            ]
        )

    hits = await client().search(
        collection_name=settings.qdrant_collection,
        query_vector=embedding,
        query_filter=flt,
        limit=limit,
        with_payload=True,
    )

    return [
        (
            uuid.UUID(h.payload["subject_id"]),
            h.payload.get("display_name", "unknown"),
            h.payload.get("category", "unknown"),
            round(1.0 - h.score, 4),
        )
        for h in hits
    ]


async def identify(
    db: AsyncSession,
    embedding: list[float],
    device_id: str,
    *,
    snapshot_key: str | None = None,
) -> tuple[FaceMatch, FaceSubject | None]:
    """Search, record the attempt, and return the match row.

    Every probe is recorded — hit or miss — because an unlogged biometric
    query is an unauditable one.
    """
    results = await search(embedding)

    subject: FaceSubject | None = None
    distance = 1.0
    matched = False

    if results:
        subject_id, _name, _cat, distance = results[0]
        matched = distance <= settings.frs_match_threshold
        if matched:
            subject = await db.get(FaceSubject, subject_id)
            if subject is not None and not subject.is_active:
                # Deactivated subject: treat as no match but keep the record.
                subject, matched = None, False

    match = FaceMatch(
        subject_id=subject.id if subject else None,
        device_id=device_id,
        distance=distance,
        matched=matched,
        snapshot_key=snapshot_key,
    )
    db.add(match)
    await db.flush()
    return match, subject
