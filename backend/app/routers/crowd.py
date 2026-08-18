"""Site-wide crowd capacity — the endpoints the coordination agent reasons over.

    GET  /crowd/graph      the capacity topology
    GET  /crowd/outlook    project forward from what the cameras report now
    POST /crowd/forecast   evaluate a hypothetical gate release

`outlook` is the continuous monitor: no hypothetical, just "given the occupancy
and drain rates the cameras are reporting, does anything breach within the
horizon?" `forecast` answers the question a gate operator asks before opening.

Both are deterministic and cheap — no model, no LLM, no network beyond the
database. That is deliberate: this is the layer that decides, so it has to be
fast enough to run for every sector on every tick and identical every time it
runs. The agent that narrates the results is a separate, slower, bounded thing.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser, audit
from app.db import get_db
from app.models import Zone, ZoneLink, ZoneMetric
from app.services.crowdgraph import (
    CRITICAL_DENSITY,
    CapacityZone,
    CrowdGraph,
    Forecast,
    Link,
    ZoneState,
    max_specific_flow,
)
from app.services.crowdstate import MetricReading, interpret, outlook_status

log = logging.getLogger(__name__)

router = APIRouter(prefix="/crowd", tags=["crowd"])

DB = Annotated[AsyncSession, Depends(get_db)]

# A metric older than this tells us nothing about current occupancy.
FRESH_WITHIN = timedelta(seconds=60)


class ReleaseRequest(BaseModel):
    gate_zone: int
    cohort: float = Field(gt=0, le=100_000)
    release_seconds: float = Field(default=60.0, ge=0, le=3600)
    horizon_s: float = Field(default=300.0, ge=30, le=3600)


async def _provenance(db: AsyncSession) -> dict:
    """How much of the topology was actually measured.

    Surfaced on every response because the model cannot tell the difference: it
    computes just as confidently from a width someone typed into a seed file as
    from one someone measured, and presents both as a number of people to
    release. Consumers must be able to say which they are looking at.
    """
    zones = list(await db.scalars(select(Zone).where(Zone.is_egress.is_(False))))
    links = list(await db.scalars(select(ZoneLink)))

    unsurveyed_links = [l for l in links if not l.surveyed]
    estimated_areas = [z for z in zones if not z.area_surveyed]
    # A NULL usable area falls back to gross, which always flatters the model:
    # pillars, barriers and the dead strip against the walls all count as floor.
    gross_fallback = [z for z in zones if z.usable_area_sqm is None]

    body = {
        "surveyed": not unsurveyed_links and not estimated_areas,
        "unsurveyed_links": [f"{l.src_zone_id}->{l.dst_zone_id}" for l in unsurveyed_links],
        "estimated_areas": [z.code for z in estimated_areas],
        "gross_area_fallback": [z.code for z in gross_fallback],
    }
    if unsurveyed_links or estimated_areas:
        body["warning"] = (
            "This topology is not fully surveyed. Clear widths decide where the "
            "bottleneck is, so treat the figures as illustrative until measured."
        )
    return body


async def _load_graph(db: AsyncSession) -> CrowdGraph:
    zones = list(await db.scalars(select(Zone).order_by(Zone.id)))
    links = list(await db.scalars(select(ZoneLink)))

    if not zones:
        raise HTTPException(status_code=409, detail="no zones are configured")

    capacity_zones = [
        CapacityZone(
            id=z.id,
            name=z.name,
            # Fall back to gross area when nobody has surveyed the usable
            # figure. It flatters the model, so the outlook says so.
            usable_area_sqm=float(z.usable_area_sqm or z.area_sqm),
            queuing=bool(z.is_queuing),
            max_density=float(z.max_density),
            sink=bool(z.is_egress),
        )
        for z in zones
    ]
    return CrowdGraph(
        capacity_zones,
        [
            Link(
                src=l.src_zone_id,
                dst=l.dst_zone_id,
                width_m=float(l.width_m),
                length_m=float(l.length_m),
            )
            for l in links
        ],
    )


async def _latest_metrics(db: AsyncSession) -> dict[int, ZoneMetric]:
    """The newest metric per zone, in one query.

    `DISTINCT ON` rather than a row per zone: the outlook is meant to run for
    every sector on every tick, and a query per zone puts the round-trip count
    on the site's size. Postgres reads this straight off
    `zone_metrics (zone_id, at DESC)`.
    """
    rows = await db.scalars(
        select(ZoneMetric)
        .distinct(ZoneMetric.zone_id)
        .order_by(ZoneMetric.zone_id, desc(ZoneMetric.at))
    )
    return {m.zone_id: m for m in rows}


async def _load_states(
    db: AsyncSession, crowd: CrowdGraph
) -> tuple[dict[int, ZoneState], list[int]]:
    """Current occupancy per zone, plus the zones whose data is too old.

    Queries only. Every judgement — what counts as stale, which zones may
    contribute a drain, what an exit reports — lives in `services/crowdstate.py`
    where it is pure and tested.
    """
    latest = await _latest_metrics(db)
    now = datetime.now(timezone.utc)

    states: dict[int, ZoneState] = {}
    stale: list[int] = []

    for zone_id, zone in sorted(crowd.zones.items()):
        metric = latest.get(zone_id)
        reading = (
            None
            if metric is None
            else MetricReading(
                head_count=float(metric.head_count),
                # flow_out is a count per reporting interval, and the graph wants
                # persons/second. The interval is 1 s by default (edge.yaml
                # analytics.metrics_interval), so this is a direct read.
                flow_out=float(metric.flow_out or 0),
                age_s=(now - metric.at).total_seconds(),
            )
        )
        state, is_stale = interpret(
            zone_id,
            reading,
            sink=zone.sink,
            modelled_outflow=crowd.has_outbound(zone_id),
            fresh_within_s=FRESH_WITHIN.total_seconds(),
        )
        states[zone_id] = state
        if is_stale:
            stale.append(zone_id)

    return states, stale


def _serialise(forecast: Forecast) -> dict:
    return {
        "verdict": forecast.verdict,
        "released": forecast.released,
        "admitted": round(forecast.admitted, 1),
        "not_admitted": round(forecast.not_admitted, 1),
        "horizon_s": forecast.horizon_s,
        "safe_cohort": forecast.safe_cohort,
        "reasons": forecast.reasons,
        "zones": [
            {
                "zone_id": z.zone_id,
                "name": z.name,
                "start_density": z.start_density,
                "peak_density": z.peak_density,
                "peak_at_s": z.peak_at_s,
                "level_of_service": z.level_of_service,
                "breaches": z.breaches,
                "breach_at_s": z.breach_at_s,
                "headroom_persons": z.headroom_persons,
                "sink": z.sink,
                "egress_persons": z.egress_persons,
            }
            for z in forecast.zones
        ],
    }


@router.get("/graph")
async def graph(_: CurrentUser, db: DB) -> dict:
    """The capacity topology, plus the constants the forecast rests on."""
    crowd = await _load_graph(db)
    return {
        "zones": [
            {
                "zone_id": z.id,
                "name": z.name,
                "usable_area_sqm": z.usable_area_sqm,
                "queuing": z.queuing,
                "sink": z.sink,
                "max_density": z.max_density,
                # Meaningless for an exit, and `jam_capacity` is literally
                # infinite there, which is not JSON.
                "capacity_at_max": (
                    None if z.sink else round(z.capacity_at(z.max_density))
                ),
                "jam_capacity": None if z.sink else round(z.jam_capacity),
            }
            for z in crowd.zones.values()
        ],
        "links": [
            {
                "src": l.src,
                "dst": l.dst,
                "width_m": l.width_m,
                "length_m": l.length_m,
                "capacity_pps": round(l.width_m * max_specific_flow(), 3),
            }
            for l in crowd.links
        ],
        "model": {
            "critical_density": round(CRITICAL_DENSITY, 2),
            "max_specific_flow_pps_per_m": round(max_specific_flow(), 3),
            "note": (
                "Throughput peaks at the critical density and falls above it. "
                "Releasing more people into a congested route reduces the rate "
                "at which it drains."
            ),
        },
        "provenance": await _provenance(db),
    }


@router.get("/outlook")
async def outlook(
    _: CurrentUser,
    db: DB,
    horizon_s: Annotated[float, Query(ge=30, le=3600)] = 300.0,
) -> dict:
    """Project forward from current camera state, releasing nothing.

    The continuous monitor. A breach here is not a hypothetical — it says the
    site is already on a trajectory that ends over the safety ceiling without
    anyone opening anything.
    """
    crowd = await _load_graph(db)
    states, stale = await _load_states(db, crowd)

    projection = crowd.simulate(
        states, release_into=next(iter(crowd.zones)), cohort=0.0,
        release_seconds=0.0, horizon_s=horizon_s,
    )
    body = _serialise(projection)

    body["provenance"] = await _provenance(db)
    body["status"] = outlook_status(
        projection.zones, stale, critical_density=CRITICAL_DENSITY
    )
    body["stale_zones"] = stale
    if stale:
        body["reasons"] = [
            f"{len(stale)} zone(s) have no metric in the last "
            f"{FRESH_WITHIN.total_seconds():.0f}s and were projected as empty. "
            f"Treat this outlook as incomplete."
        ]
    return body


@router.post("/forecast")
async def forecast(
    body: ReleaseRequest, user: CurrentUser, db: DB, request: Request
) -> dict:
    """Should this gate open, and for how many?"""
    crowd = await _load_graph(db)
    states, stale = await _load_states(db, crowd)

    if body.gate_zone in stale:
        raise HTTPException(
            status_code=409,
            detail=f"zone {body.gate_zone} has no recent metric; refusing to "
                   f"forecast a release into a zone whose occupancy is unknown",
        )

    try:
        result = crowd.evaluate_release(
            states,
            gate_zone=body.gate_zone,
            cohort=body.cohort,
            release_seconds=body.release_seconds,
            horizon_s=body.horizon_s,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    serialised = _serialise(result)
    serialised["stale_zones"] = stale
    serialised["provenance"] = await _provenance(db)
    if stale:
        serialised["reasons"] = list(result.reasons) + [
            f"{len(stale)} zone(s) were projected as empty for lack of a recent "
            f"metric, so this may under-state the risk."
        ]
    log.info(
        "release forecast: gate=%s cohort=%s → %s (safe %s)",
        body.gate_zone, body.cohort, result.verdict, result.safe_cohort,
    )

    # Audited even though it changes nothing, which is unlike every other call
    # to audit() in this codebase.
    #
    # This endpoint advises on moving a crowd, and the pair (what was
    # recommended, what the operator then did) is the only evidence that would
    # ever show the model was wrong. Without it there is no record that a gate
    # was opened against a 'deny', no way to review a decision after an
    # incident, and no dataset for calibrating the ceilings. The recommendation
    # has to be written down at the moment it is given.
    await audit(
        db, user, "crowd.forecast",
        object_type="zone", object_id=str(body.gate_zone),
        detail={
            "cohort": body.cohort,
            "release_seconds": body.release_seconds,
            "horizon_s": body.horizon_s,
            "verdict": result.verdict,
            "safe_cohort": result.safe_cohort,
            "admitted": round(result.admitted, 1),
            "worst_zone": result.worst.name if result.worst else None,
            "worst_peak_density": result.worst.peak_density if result.worst else None,
            "stale_zones": stale,
        },
        request=request,
    )
    await db.commit()
    return serialised
