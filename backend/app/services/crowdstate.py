"""Turning what the cameras reported into what the capacity graph consumes.

This is the layer where D-26 and D-27 lived, and both were logic errors rather
than query errors: a field read as though it meant something it does not, and a
status computed from a projection of absent data. Neither would ever have been
caught by testing the SQL.

So the interpretation is here, pure and free of ORM, session and framework, and
`routers/crowd.py` is left holding nothing but the queries. Everything below is
a total function of its arguments and is covered by `tests/test_crowdstate.py`.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass

from app.services.crowdgraph import ZoneOutlook, ZoneState

# A metric older than this tells us nothing about current occupancy.
FRESH_WITHIN_S = 60.0

STATUS_CLEAR = "clear"
STATUS_WATCH = "watch"
STATUS_UNKNOWN = "unknown"
STATUS_BREACH = "breach"


@dataclass(frozen=True)
class MetricReading:
    """The latest thing a camera said about one zone.

    `age_s` rather than a timestamp so the interpretation has no clock in it and
    cannot be flaky.
    """

    head_count: float
    flow_out: float
    age_s: float


def drain_for(flow_out: float, *, modelled_outflow: bool) -> float:
    """The drain rate the graph should use, given a measured total outflow.

    `flow_out` is everyone the camera saw leave. `ZoneState.drain_pps` means only
    those leaving by routes the graph does *not* model. Where the graph already
    has an outbound link it is walking those people down it, so passing the
    measured total subtracts them twice — and the second copy is destroyed rather
    than delivered, so both ends of the link read emptier than they will be.

    That error is optimistic, and optimism is the one direction a gate decision
    must not lean. Hence zero for any zone whose outflow is already modelled.

    A zone with a modelled link *and* real unmodelled exits therefore reads
    slightly pessimistic. That is the safe direction; the fix is to model the
    exit as a sink zone and a link, not to smuggle it through this number.
    """
    if modelled_outflow:
        return 0.0
    return max(0.0, float(flow_out))


def interpret(
    zone_id: int,
    reading: MetricReading | None,
    *,
    sink: bool,
    modelled_outflow: bool,
    fresh_within_s: float = FRESH_WITHIN_S,
) -> tuple[ZoneState, bool]:
    """One zone's state, and whether its data was too old to use.

    Returns `(state, stale)`. A stale zone is reported as empty *and* flagged;
    the caller must not present the emptiness without the flag.
    """
    # An exit has no camera and holds nobody, so it has no metric to be stale.
    # Holding it to the freshness rule would park the whole site on 'unknown'
    # for ever, over a zone that is empty by definition.
    if sink:
        return ZoneState(zone_id, occupancy=0.0), False

    if reading is None or reading.age_s > fresh_within_s:
        return ZoneState(zone_id, occupancy=0.0), True

    return (
        ZoneState(
            zone_id,
            occupancy=max(0.0, float(reading.head_count)),
            drain_pps=drain_for(reading.flow_out, modelled_outflow=modelled_outflow),
        ),
        False,
    )


def outlook_status(
    zones: Iterable[ZoneOutlook],
    stale: Collection[int],
    *,
    critical_density: float,
) -> str:
    """The single word a wall display colours on.

    Precedence is deliberate and load-bearing:

      breach   outranks everything. It came from a zone that DID report, and it
               is the most urgent fact available.
      unknown  outranks watch and clear. Stale zones are projected as EMPTY, so
               'clear' here would be a green light computed from absent data —
               the one thing a control-room display must never show (D-27).
      watch    some zone reaches the density where throughput starts to fall.
      clear    everything reported, nothing near that density.
    """
    outlooks = list(zones)
    if any(z.breaches for z in outlooks):
        return STATUS_BREACH
    if stale:
        return STATUS_UNKNOWN
    if any(
        not z.sink and z.peak_density >= critical_density for z in outlooks
    ):
        return STATUS_WATCH
    return STATUS_CLEAR
