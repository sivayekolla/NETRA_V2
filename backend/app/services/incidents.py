"""Event → incident correlation.

Raw detector events are noisy: one person loitering produces an event per
second. The console should show one incident, not sixty. This module folds a
stream of events into incidents using a per-(zone, kind) coalescing window,
and escalates severity when related signals stack up.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Event, Incident, Zone
from app.services.hub import hub

log = logging.getLogger(__name__)

# How long after the last event of a kind we keep folding into the same
# incident. Tuned per kind: a stampede precursor evolves fast and should not
# be merged across a long gap; loitering is inherently slow.
COALESCE_WINDOW = {
    "crowd_density": timedelta(minutes=2),
    "stampede_precursor": timedelta(seconds=45),
    "flow_anomaly": timedelta(minutes=2),
    "counter_flow": timedelta(minutes=2),
    "loitering": timedelta(minutes=5),
    "line_crossing": timedelta(seconds=30),
    "zone_intrusion": timedelta(minutes=1),
    "fallen_person": timedelta(minutes=1),
    "abandoned_object": timedelta(minutes=5),
    "face_match": timedelta(minutes=1),
    "acoustic_scream": timedelta(seconds=30),
    "acoustic_glass_break": timedelta(seconds=30),
    "acoustic_impact": timedelta(seconds=30),
    "tamper": timedelta(minutes=5),
    "gate_denied": timedelta(minutes=2),
    "gate_forced": timedelta(seconds=30),
    "device_offline": timedelta(minutes=10),
    "health_degraded": timedelta(minutes=10),
}
DEFAULT_WINDOW = timedelta(minutes=2)

SEVERITY_RANK = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}

TITLES = {
    "crowd_density": "Crowd density above threshold",
    "stampede_precursor": "Stampede precursor — density rising, flow stalled",
    "flow_anomaly": "Abnormal pedestrian flow",
    "counter_flow": "Counter-flow movement detected",
    "loitering": "Loitering detected",
    "line_crossing": "Tripwire crossing",
    "zone_intrusion": "Restricted zone intrusion",
    "fallen_person": "Person down",
    "abandoned_object": "Unattended object",
    "face_match": "Watchlist face match",
    "acoustic_scream": "Scream detected",
    "acoustic_glass_break": "Glass break detected",
    "acoustic_impact": "Impact sound detected",
    "tamper": "Device tamper",
    "gate_denied": "Repeated access denials",
    "gate_forced": "Gate forced open",
    "device_offline": "Device offline",
    "health_degraded": "Subsystem degraded",
}

# Which SOP card the console shows the operator.
SOP = {
    "stampede_precursor": "SOP-CROWD-01",
    "crowd_density": "SOP-CROWD-02",
    "fallen_person": "SOP-MED-01",
    "abandoned_object": "SOP-SEC-03",
    "face_match": "SOP-SEC-01",
    "acoustic_scream": "SOP-SEC-02",
    "acoustic_glass_break": "SOP-SEC-02",
    "gate_forced": "SOP-SEC-04",
    "zone_intrusion": "SOP-SEC-05",
    "tamper": "SOP-MNT-02",
    "device_offline": "SOP-MNT-01",
}


async def ingest_event(db: AsyncSession, event: Event) -> Incident | None:
    """Persist an event, fold it into an incident, and notify consoles.

    Returns the incident the event joined, or None for info-level events
    that don't warrant operator attention.
    """
    # Resolve the incident BEFORE the event joins the session, so the INSERT
    # carries incident_id. `events_bump_incident` (db/init/01_schema.sql:424)
    # is an AFTER INSERT trigger: it only ever sees the row as first written.
    #
    # Adding the event first looks harmless but is not. When this opens a new
    # incident, _attach_to_incident() flushes to obtain its id, and that flush
    # also writes the pending event — with incident_id still NULL. The trigger
    # fires, sees NULL, and declines to count it. Assigning incident_id
    # afterwards is an UPDATE, which the trigger does not watch. The result is
    # that the first event of every incident is never counted, so a
    # single-event incident reads "0 events" in the console and in the shift
    # handover brief the IncidentAgent builds.
    incident: Incident | None = None
    if SEVERITY_RANK.get(event.severity, 0) >= SEVERITY_RANK["low"]:
        incident = await _attach_to_incident(db, event)
        event.incident_id = incident.id

    db.add(event)
    await db.flush()

    await hub.broadcast(
        "event",
        {
            "id": str(event.id),
            "at": event.at.isoformat() if event.at else None,
            "kind": event.kind,
            "severity": event.severity,
            "device_id": event.device_id,
            "zone_id": event.zone_id,
            "confidence": event.confidence,
            "payload": event.payload,
            "incident_id": str(incident.id) if incident else None,
        },
    )
    return incident


async def _attach_to_incident(db: AsyncSession, event: Event) -> Incident:
    window = COALESCE_WINDOW.get(event.kind, DEFAULT_WINDOW)
    now = event.at or datetime.now(timezone.utc)
    cutoff = now - window

    stmt = (
        select(Incident)
        .where(
            Incident.kind == event.kind,
            Incident.zone_id.is_not_distinct_from(event.zone_id),
            Incident.state.in_(("new", "acknowledged", "dispatched")),
            Incident.opened_at >= cutoff,
        )
        .order_by(Incident.opened_at.desc())
        .limit(1)
    )
    incident = await db.scalar(stmt)

    if incident is not None:
        # Escalate if this event is more severe than what opened the incident.
        if SEVERITY_RANK[event.severity] > SEVERITY_RANK[incident.severity]:
            incident.severity = event.severity
            await hub.broadcast(
                "incident.escalated",
                {"id": str(incident.id), "severity": incident.severity},
            )
        return incident

    zone = await db.get(Zone, event.zone_id) if event.zone_id else None
    title = TITLES.get(event.kind, event.kind.replace("_", " ").title())
    if zone:
        title = f"{title} — {zone.name}"

    incident = Incident(
        kind=event.kind,
        severity=event.severity,
        zone_id=event.zone_id,
        title=title,
        summary=_summarise(event, zone),
        sop_key=SOP.get(event.kind),
        state="new",
    )
    db.add(incident)
    await db.flush()

    await hub.broadcast(
        "incident.opened",
        {
            "id": str(incident.id),
            "kind": incident.kind,
            "severity": incident.severity,
            "zone_id": incident.zone_id,
            "title": incident.title,
            "summary": incident.summary,
            "sop_key": incident.sop_key,
            "opened_at": incident.opened_at.isoformat()
            if incident.opened_at
            else now.isoformat(),
        },
    )
    log.info(
        "incident opened kind=%s severity=%s zone=%s",
        incident.kind, incident.severity, incident.zone_id,
    )
    return incident


def _summarise(event: Event, zone: Zone | None) -> str:
    p = event.payload or {}
    where = zone.name if zone else (event.device_id or "unknown location")

    if event.kind == "stampede_precursor" and p.get("rise_people") is not None:
        return (
            f"{where}: rapid crowd increase of +{p.get('rise_people')} people "
            f"in {p.get('rise_seconds', '?')} s from camera {event.device_id or 'unknown'}, "
            f"now {p.get('head_count', '?')} people at {p.get('density', '?')} p/m2."
        )
    match event.kind:
        case "crowd_density" | "stampede_precursor":
            return (
                f"{where}: {p.get('head_count', '?')} people, "
                f"density {p.get('density', '?')} p/m², "
                f"mean speed {p.get('mean_speed', '?')} m/s."
            )
        case "face_match":
            return (
                f"{where}: match on '{p.get('subject_name', 'unknown subject')}' "
                f"at distance {p.get('distance', '?')}."
            )
        case "acoustic_scream" | "acoustic_glass_break" | "acoustic_impact":
            bearing = p.get("bearing_deg")
            bearing_txt = f", bearing {bearing}°" if bearing is not None else ""
            return (
                f"{where}: {p.get('label', event.kind)} at "
                f"{p.get('spl_db', '?')} dB SPL{bearing_txt}."
            )
        case "abandoned_object":
            return f"{where}: object stationary for {p.get('dwell_s', '?')} s."
        case "loitering":
            return f"{where}: track {event.track_id} present {p.get('dwell_s', '?')} s."
        case _:
            return f"{where}: {event.kind.replace('_', ' ')} detected."
