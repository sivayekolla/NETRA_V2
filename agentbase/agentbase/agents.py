"""The maintenance agent fleet.

  HealthAgent      watches subsystem and device health, escalates outages
  LmsAgent         finds failed lamps and re-asserts drifted relay state
  IncidentAgent    summarises the open queue, flags alarm storms
  RetentionAgent   enforces storage retention and reports headroom
  CalibrationAgent notices when a camera's density figures stop being credible
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

from agentbase.base import Action, Agent, Finding, summarise

log = logging.getLogger(__name__)


class HealthAgent(Agent):
    name = "health"
    interval_seconds = 60
    ALLOWED_ACTIONS = frozenset({"notify"})

    async def observe(self) -> dict[str, Any]:
        health = await self.api.get("/health/full")
        devices = await self.api.get("/devices")
        return {"health": health, "devices": devices}

    async def decide(self, facts):
        findings: list[Finding] = []
        actions: list[Action] = []

        health = facts["health"]
        for subsystem in ("database", "mqtt", "object_store", "vector_store"):
            if not health.get(subsystem, True):
                findings.append(
                    Finding("error", f"{subsystem} is unreachable", {"subsystem": subsystem})
                )
                actions.append(
                    Action("notify", subsystem, {"message": f"{subsystem} down"})
                )

        offline = [d for d in facts["devices"] if d["state"] == "offline"]
        for device in offline:
            findings.append(
                Finding(
                    "error",
                    f"{device['id']} ({device['name']}) is offline",
                    {"device_id": device["id"], "last_seen": device["last_seen_at"]},
                )
            )

        # A single camera dropping is a maintenance ticket. Everything in a
        # zone dropping at once is a power or switch failure, and that needs
        # a different response — so say so explicitly rather than emitting
        # three identical device tickets.
        if len(offline) >= 2:
            zones = {d["zone_id"] for d in offline}
            if len(zones) == 1:
                findings.append(
                    Finding(
                        "error",
                        "Whole-zone outage — suspect the PoE switch or UPS, "
                        "not the individual devices",
                        {"zone_id": zones.pop(), "devices": [d["id"] for d in offline]},
                    )
                )
                actions.append(
                    Action("notify", "zone-outage", {"count": len(offline)})
                )

        return findings, actions

    async def act(self, action: Action) -> None:
        log.warning("NOTIFY: %s — %s", action.target, action.detail)


class LmsAgent(Agent):
    name = "lms"
    interval_seconds = 300
    ALLOWED_ACTIONS = frozenset({"reassert_level"})

    async def observe(self) -> dict[str, Any]:
        return {
            "faults": await self.api.get("/lms/faults"),
            "fixtures": await self.api.get("/lms/fixtures"),
        }

    async def decide(self, facts):
        findings: list[Finding] = []
        actions: list[Action] = []

        for fault in facts["faults"]:
            findings.append(
                Finding(
                    "warn",
                    f"{fault['fixture_id']} commanded to "
                    f"{fault['commanded_level']}% but drawing "
                    f"{fault['measured_watts']} W — likely a failed lamp",
                    dict(fault),
                )
            )
            # Re-assert once before calling it a hardware failure: a missed
            # MQTT command looks identical to a dead lamp from up here.
            actions.append(
                Action(
                    "reassert_level",
                    fault["fixture_id"],
                    {"level": fault["commanded_level"]},
                )
            )

        by_mode: dict[str, int] = {}
        for fixture in facts["fixtures"]:
            by_mode[fixture["mode"]] = by_mode.get(fixture["mode"], 0) + 1

        stuck = by_mode.get("emergency", 0)
        if stuck:
            findings.append(
                Finding(
                    "warn",
                    f"{stuck} fixture(s) still in emergency mode — a supervisor "
                    f"must clear these; the scheduler will not.",
                    {"count": stuck},
                )
            )

        return findings, actions

    async def act(self, action: Action) -> None:
        await self.api.post(
            f"/lms/fixtures/{action.target}/command",
            {
                "level": action.detail["level"],
                "mode": "auto",
                "reason": "agent re-assert after fault",
            },
        )


class IncidentAgent(Agent):
    name = "incident"
    interval_seconds = 120
    ALLOWED_ACTIONS = frozenset()   # observe and report only

    # More than this many new incidents in the window means the detector is
    # mis-tuned or something systemic is happening, not that the site really
    # had that many separate events.
    STORM_THRESHOLD = 20
    STORM_WINDOW_MINUTES = 10

    async def observe(self) -> dict[str, Any]:
        incidents = await self.api.get("/incidents?open_only=true&limit=200")

        async with self.session_factory() as db:
            row = await db.execute(
                text(
                    """
                    SELECT kind, COUNT(*) AS n
                      FROM incidents
                     WHERE opened_at >= now() - make_interval(mins => :window)
                     GROUP BY kind
                     ORDER BY n DESC
                    """
                ),
                {"window": self.STORM_WINDOW_MINUTES},
            )
            recent = [{"kind": r[0], "count": r[1]} for r in row.all()]

        return {"open": incidents, "recent": recent}

    async def decide(self, facts):
        findings: list[Finding] = []

        open_incidents = facts["open"]
        unacked = [i for i in open_incidents if i["state"] == "new"]

        stale_cutoff = datetime.now(timezone.utc) - timedelta(minutes=5)
        stale = [
            i
            for i in unacked
            if datetime.fromisoformat(i["opened_at"]) < stale_cutoff
            and i["severity"] in ("high", "critical")
        ]

        if stale:
            findings.append(
                Finding(
                    "error",
                    f"{len(stale)} high/critical alarm(s) unacknowledged for "
                    f"over 5 minutes",
                    {"ids": [i["id"] for i in stale]},
                )
            )

        total_recent = sum(r["count"] for r in facts["recent"])
        if total_recent >= self.STORM_THRESHOLD:
            top = facts["recent"][0] if facts["recent"] else {}
            findings.append(
                Finding(
                    "warn",
                    f"Alarm storm: {total_recent} incidents in "
                    f"{self.STORM_WINDOW_MINUTES} min, mostly "
                    f"'{top.get('kind', '?')}' — check detector thresholds "
                    f"before treating these as real",
                    {"breakdown": facts["recent"]},
                )
            )

        # Ask the model for an operator-readable brief. Purely additive: if
        # the router is down the findings above still stand on their own.
        if open_incidents:
            brief = await summarise(
                "Summarise these open incidents in two sentences for a shift "
                "handover. State the most urgent one first.\n\n"
                + "\n".join(
                    f"- [{i['severity']}] {i['title']} ({i['state']}, "
                    f"{i['event_count']} events)"
                    for i in open_incidents[:15]
                ),
                system=(
                    "You are a control-room assistant. Be terse and factual. "
                    "Never invent detail that is not in the input."
                ),
            )
            if brief:
                findings.append(Finding("info", brief.strip(), {"kind": "handover"}))

        return findings, []


class RetentionAgent(Agent):
    name = "retention"
    interval_seconds = 3600
    ALLOWED_ACTIONS = frozenset()

    async def observe(self) -> dict[str, Any]:
        async with self.session_factory() as db:
            size = await db.execute(
                text("SELECT pg_database_size(current_database())")
            )
            chunks = await db.execute(
                text(
                    """
                    SELECT hypertable_name,
                           pg_size_pretty(SUM(total_bytes)) AS total
                      FROM timescaledb_information.chunks c
                      JOIN chunks_detailed_size(
                               format('%I.%I', c.hypertable_schema,
                                      c.hypertable_name)::regclass) d ON true
                     GROUP BY hypertable_name
                    """
                )
            )
            tables = [{"table": r[0], "size": r[1]} for r in chunks.all()]

            oldest = await db.execute(
                text("SELECT MIN(at) FROM events")
            )
            oldest_event = oldest.scalar()

        return {
            "db_bytes": size.scalar() or 0,
            "tables": tables,
            "oldest_event": oldest_event,
        }

    async def decide(self, facts):
        findings: list[Finding] = []

        gb = facts["db_bytes"] / (1024**3)
        severity = "warn" if gb > 40 else "info"
        findings.append(
            Finding(
                severity,
                f"Database is {gb:.1f} GB",
                {"tables": facts["tables"]},
            )
        )

        if facts["oldest_event"]:
            age_days = (
                datetime.now(timezone.utc) - facts["oldest_event"]
            ).days
            if age_days > 120:
                findings.append(
                    Finding(
                        "warn",
                        f"Oldest event is {age_days} days old — the compression "
                        f"or retention policy may not be running",
                        {"oldest": facts["oldest_event"].isoformat()},
                    )
                )

        return findings, []


class CalibrationAgent(Agent):
    name = "calibration"
    interval_seconds = 1800
    ALLOWED_ACTIONS = frozenset()

    async def observe(self) -> dict[str, Any]:
        return {"zones": await self.api.get("/zones/live")}

    async def decide(self, facts):
        findings: list[Finding] = []

        for zone in facts["zones"]:
            if zone["status"] == "stale":
                findings.append(
                    Finding(
                        "error",
                        f"{zone['name']} has no recent metrics — the camera or "
                        f"the edge pipeline for this zone has stopped",
                        {"zone_id": zone["zone_id"]},
                    )
                )
                continue

            # An exactly-zero density with people counted means the
            # homography is missing, not that the floor is empty.
            if zone["head_count"] > 0 and zone["density"] == 0:
                findings.append(
                    Finding(
                        "error",
                        f"{zone['name']} reports {zone['head_count']} people at "
                        f"zero density — camera is uncalibrated, so every crowd "
                        f"rule for this zone is currently inert",
                        {"zone_id": zone["zone_id"]},
                    )
                )

            # Density that implies less than a quarter square metre per person
            # is beyond a real crush; almost always a bad homography.
            if zone["density"] > 8.0:
                findings.append(
                    Finding(
                        "warn",
                        f"{zone['name']} density {zone['density']} p/m² is "
                        f"physically implausible — re-check the calibration",
                        {"zone_id": zone["zone_id"], "density": zone["density"]},
                    )
                )

        return findings, []


ALL_AGENTS = [
    HealthAgent,
    LmsAgent,
    IncidentAgent,
    RetentionAgent,
    CalibrationAgent,
]
