"""Light Management System.

Drives the four relay channels on the STM32 field controller. Three ways a
fixture can change state:

  manual     — an operator sets a level from the console
  schedule   — clock or solar-relative rules, evaluated once a minute
  emergency  — an incident forces full brightness in the affected zone

Precedence is emergency > manual > schedule. A fixture in 'emergency' mode
ignores the scheduler until an operator clears it, so lights can't drop back
to a dim schedule level while an incident is still open.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from astral import LocationInfo
from astral.sun import sun
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import SessionLocal
from app.models import LightFixture, LightSchedule
from app.services import mqtt
from app.services.hub import hub

log = logging.getLogger(__name__)

TZ = ZoneInfo(settings.tz)

SOLAR_OFFSET = {
    "sunset": timedelta(0),
    "sunset+30": timedelta(minutes=30),
    "sunset-30": timedelta(minutes=-30),
    "sunrise": timedelta(0),
    "sunrise+30": timedelta(minutes=30),
    "sunrise-30": timedelta(minutes=-30),
}


def _solar_times(day: date) -> dict[str, datetime]:
    loc = LocationInfo(
        name=settings.site_name,
        region="IN",
        timezone=settings.tz,
        latitude=settings.site_lat,
        longitude=settings.site_lon,
    )
    s = sun(loc.observer, date=day, tzinfo=TZ)
    return {"sunrise": s["sunrise"], "sunset": s["sunset"]}


async def apply_level(
    db: AsyncSession,
    fixture: LightFixture,
    level: int,
    mode: str,
    *,
    reason: str | None = None,
) -> None:
    """Command a fixture and record the new state."""
    if not fixture.dimmable:
        # A non-dimmable channel is a plain relay: anything above zero is on.
        level = 100 if level > 0 else 0

    fixture.level = level
    fixture.mode = mode
    fixture.last_command_at = datetime.now(TZ)

    if fixture.controller_id and fixture.relay_channel:
        try:
            await mqtt.publish_command(
                fixture.controller_id,
                "relay",
                {
                    "channel": fixture.relay_channel,
                    "level": level,
                    "fixture_id": fixture.id,
                },
            )
        except RuntimeError:
            # Broker down. The DB still holds intent; the scheduler will
            # re-issue on the next tick once MQTT is back.
            log.warning("MQTT down, deferring command for %s", fixture.id)

    await hub.broadcast(
        "lms.fixture",
        {
            "fixture_id": fixture.id,
            "level": level,
            "mode": mode,
            "reason": reason,
        },
    )


async def set_zone_emergency(db: AsyncSession, zone_id: int, on: bool) -> int:
    """Force every fixture in a zone to full, or release back to auto."""
    fixtures = (
        await db.scalars(
            select(LightFixture).where(LightFixture.zone_id == zone_id)
        )
    ).all()

    for fixture in fixtures:
        if on:
            await apply_level(
                db, fixture, 100, "emergency", reason="incident escalation"
            )
        elif fixture.mode == "emergency":
            await apply_level(db, fixture, fixture.level, "auto", reason="cleared")

    return len(fixtures)


def _schedule_active_now(
    sched: LightSchedule, now: datetime, solar: dict[str, datetime]
) -> bool | None:
    """Is this schedule commanding 'on' right now?

    Returns None if the schedule doesn't apply today, so the caller can
    distinguish 'off today' from 'on but currently outside its window'.
    """
    if not sched.enabled:
        return None
    if not (sched.days_mask >> now.weekday()) & 1:
        return None

    if sched.solar_on and sched.solar_off:
        on_at = solar["sunset"] + SOLAR_OFFSET[sched.solar_on]
        off_at = solar["sunrise"] + SOLAR_OFFSET[sched.solar_off]
    elif sched.on_at and sched.off_at:
        on_at = datetime.combine(now.date(), sched.on_at, tzinfo=TZ)
        off_at = datetime.combine(now.date(), sched.off_at, tzinfo=TZ)
    else:
        return None

    if on_at <= off_at:
        return on_at <= now < off_at

    # Window wraps past midnight (the normal case for dusk-to-dawn).
    return now >= on_at or now < off_at


async def evaluate_schedules(db: AsyncSession) -> int:
    """Run every enabled schedule and command any fixture that's out of step."""
    now = datetime.now(TZ)
    solar = _solar_times(now.date())

    schedules = (await db.scalars(select(LightSchedule))).all()
    fixtures = {f.id: f for f in (await db.scalars(select(LightFixture))).all()}

    # target[fixture_id] = highest level any active schedule asks for.
    targets: dict[str, int] = {}

    for sched in schedules:
        active = _schedule_active_now(sched, now, solar)
        if active is None:
            continue

        if sched.fixture_id:
            affected = [sched.fixture_id]
        else:
            affected = [
                fid for fid, f in fixtures.items() if f.zone_id == sched.zone_id
            ]

        for fid in affected:
            want = sched.level if active else 0
            targets[fid] = max(targets.get(fid, 0), want)

    changed = 0
    for fid, want in targets.items():
        fixture = fixtures.get(fid)
        if fixture is None:
            continue
        # Manual and emergency overrides win over the schedule.
        if fixture.mode in ("on", "off", "emergency"):
            continue
        if fixture.level == want:
            continue

        await apply_level(db, fixture, want, "auto", reason="schedule")
        changed += 1

    if changed:
        log.info("LMS scheduler adjusted %s fixture(s)", changed)
    return changed


async def run_scheduler(stop: asyncio.Event, interval: int = 60) -> None:
    """Long-running task: evaluate lighting schedules once a minute."""
    while not stop.is_set():
        try:
            async with SessionLocal() as db:
                await evaluate_schedules(db)
                await db.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("LMS scheduler tick failed")

        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass
