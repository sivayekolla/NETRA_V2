"""Site-wide crowd capacity reasoning — the "can B absorb A's release?" question.

This is the deterministic core of multi-camera coordination. Cameras publish
zone state; this module answers, for the whole site at once:

    If gate G releases N people over T seconds, does any downstream zone
    breach a safe density within the forecast horizon — and if so, what is
    the largest cohort that would not?

Why it is physics and not a trained model
─────────────────────────────────────────
There is no large corpus of labelled stampedes. Crowd disasters are rare, the
footage that exists is fragmentary and uncalibrated, and training a classifier
on a handful of events would produce a model that has memorised eleven video
clips. Pedestrian *dynamics*, by contrast, has been measured empirically for
fifty years and is well characterised:

  · Fruin's Level of Service bands for walkways and queuing areas
  · Weidmann's fundamental diagram — walking speed as a function of density
  · specific flow — the persons per metre of clear width per second a
    corridor can actually pass, which peaks around 2 p/m² and *falls* above it

That last point is the one that matters and the one intuition gets wrong: a
denser crowd does not move more people through a gate. Throughput peaks and
then collapses, so releasing more people into a congested corridor reduces
the rate at which it drains. That is the mechanism behind progressive crowd
collapse, and it is arithmetic, not a pattern to be learned.

So: this module decides. A learned model belongs upstream (estimating counts
and flows from pixels, where training data is abundant) and downstream
(narrating and prioritising for operators). Not here, in the safety loop.

Units are SI throughout: persons, metres, seconds, persons/m².
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable

# ── Empirical constants ───────────────────────────────────────────────────

# Weidmann (1993) fundamental diagram for pedestrians.
FREE_SPEED_MPS = 1.34        # unimpeded walking speed
JAM_DENSITY = 5.4            # persons/m² at which movement stops
WEIDMANN_GAMMA = 1.913

# Fruin Level of Service, walkway, upper density bound per band.
FRUIN_WALKWAY = (
    (0.31, "A"), (0.43, "B"), (0.72, "C"),
    (1.08, "D"), (2.17, "E"), (math.inf, "F"),
)
# Fruin queuing/waiting areas tolerate more — people expect to stand still
# close to strangers. Inverted from Fruin's m²/person bands
# (A ≥1.2, B 0.9–1.2, C 0.7–0.9, D 0.3–0.7, E 0.2–0.3, F <0.2).
FRUIN_QUEUE = (
    (0.83, "A"), (1.11, "B"), (1.43, "C"),
    (3.33, "D"), (5.00, "E"), (math.inf, "F"),
)

# Above this, people lose control of their own movement and pressure waves
# propagate through the crowd. Treated as the hard ceiling for any zone.
CRUSH_DENSITY = 4.0
# Below this a zone is comfortable regardless of type.
COMFORT_DENSITY = 1.0

VERDICT_SAFE = "safe"
VERDICT_LIMIT = "limit"
VERDICT_DENY = "deny"


def walking_speed(density: float) -> float:
    """Weidmann's speed-density relation, m/s.

    Free speed at zero density, falling to zero at the jam density. The
    exponential form fits observed data far better than a linear decay, which
    over-predicts speed in the 2-4 p/m² band that matters most here.
    """
    if density <= 1e-6:
        return FREE_SPEED_MPS
    if density >= JAM_DENSITY:
        return 0.0
    return FREE_SPEED_MPS * (
        1.0 - math.exp(-WEIDMANN_GAMMA * (1.0 / density - 1.0 / JAM_DENSITY))
    )


def specific_flow(density: float) -> float:
    """Persons per metre of clear width per second.

    The product of density and speed, so it rises, peaks near 2 p/m², and
    falls away as the crowd jams. Everything counter-intuitive about crowd
    management follows from the falling half of this curve.
    """
    return max(0.0, density * walking_speed(density))


# The density at which specific flow peaks — the ridge of the fundamental
# diagram. Below it a crowd is supply-limited (only as many people as are
# walking); above it, demand-limited (everyone wants through, the gate meters
# them). Solved numerically so it stays consistent if the constants change.
CRITICAL_DENSITY: float = max(
    (i * 0.01 for i in range(1, int(JAM_DENSITY * 100))),
    key=lambda d: d * (
        FREE_SPEED_MPS
        * (1.0 - math.exp(-WEIDMANN_GAMMA * (1.0 / d - 1.0 / JAM_DENSITY)))
    ),
)


def max_specific_flow() -> float:
    return specific_flow(CRITICAL_DENSITY)


def link_flow_pps(width_m: float, density_up: float, density_down: float) -> float:
    """Persons per second a route of `width_m` can pass — Daganzo supply/demand.

    Two half-curves, and getting this wrong inverts the whole model:

      demand  what the upstream crowd offers. On the free branch it is
              whatever is actually walking; once upstream is past the critical
              density everyone is pressing forward, so demand saturates at
              the route's capacity.

      supply  what the downstream can accept. Free-flowing, it accepts the
              full capacity. *Past* the critical density its acceptance falls
              along the congested branch — which is what makes a blockage
              propagate backwards and turn into a crush upstream of itself.

    An earlier version of this module set capacity from the destination's
    density alone. Because specific flow *rises* up to ~2 p/m², a filling
    downstream zone appeared to pull harder, and congestion propagated the
    wrong way: blocking the exit made the feeding corridors emptier. The
    supply half has to use the falling branch only.
    """
    capacity = width_m * max_specific_flow()

    demand = (
        capacity if density_up >= CRITICAL_DENSITY
        else width_m * specific_flow(density_up)
    )
    supply = (
        capacity if density_down <= CRITICAL_DENSITY
        else width_m * specific_flow(density_down)
    )
    return max(0.0, min(demand, supply))


def level_of_service(density: float, *, queuing: bool = False) -> str:
    bands = FRUIN_QUEUE if queuing else FRUIN_WALKWAY
    for upper, letter in bands:
        if density <= upper:
            return letter
    return "F"


# ── Topology ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class CapacityZone:
    """A zone as a capacity node, not a camera view.

    `usable_area_sqm` is floor a person can actually stand on — gross area
    minus pillars, barriers, planters and the dead space against walls. Using
    gross area is the most common way a capacity model flatters itself.
    """

    id: int
    name: str
    usable_area_sqm: float
    queuing: bool = False
    # The SAFETY ceiling — the density we refuse to let a zone reach. Override
    # where a local authority sets a lower one.
    max_density: float = CRUSH_DENSITY
    # A way out of the site rather than a piece of it: a fire exit, a side
    # passage, a set of doors onto the street. People who reach a sink have
    # left, so it never fills, never congests and never breaches — which is
    # what makes it a sink and not just a very large zone.
    #
    # Modelling an exit this way rather than as a `drain_pps` on the zone it
    # serves is not bookkeeping. A scalar drain removes people at a fixed rate
    # however dense the crowd at the door; a link removes them at the rate the
    # door's clear width can actually pass, which falls once the crowd in front
    # of it goes past the critical density. Doors that stop coping precisely
    # when they are needed most is the failure this module exists to see.
    sink: bool = False

    def density(self, occupancy: float) -> float:
        # Outside has no meaningful density, and giving a sink one would let it
        # back-pressure the door it represents — an exit that throttles itself
        # as people use it.
        if self.sink:
            return 0.0
        return occupancy / max(self.usable_area_sqm, 1e-6)

    def capacity_at(self, density: float) -> float:
        return density * self.usable_area_sqm

    @property
    def jam_capacity(self) -> float:
        """The PHYSICAL limit — people cannot pack denser than the jam density.

        Distinct from `max_density`, and conflating the two hides exactly the
        event this module exists to predict. Clamping occupancy at the safety
        ceiling means a zone pins at 3.99 p/m² and never registers a breach,
        so a release that would drive a hall to a lethal 5 p/m² reports as
        safe. The simulation is clamped here, at the physical limit; breaches
        are judged against `max_density`, well below it.

        Unbounded for a sink: the street does not fill up, and a finite value
        here would eventually make an exit refuse people.
        """
        if self.sink:
            return math.inf
        return JAM_DENSITY * self.usable_area_sqm


@dataclass(frozen=True)
class Link:
    """A directed route between two zones.

    `width_m` is the *clear* width at the narrowest point — a 4 m corridor with
    a 1.2 m gate in it is a 1.2 m link, because the gate is what meters the
    flow. Getting this wrong is the difference between a forecast that is
    useful and one that is reassuring.
    """

    src: int
    dst: int
    width_m: float
    length_m: float

    def capacity_pps(
        self, downstream_density: float, upstream_density: float = math.inf
    ) -> float:
        """Persons per second this link can pass. See `link_flow_pps`.

        Upstream defaults to saturated, which is the conservative reading for
        a standalone query: it asks what the route could pass if everyone
        upstream were pressing forward.
        """
        return link_flow_pps(self.width_m, upstream_density, downstream_density)

    def travel_time_s(self, downstream_density: float) -> float:
        speed = walking_speed(downstream_density)
        if speed <= 1e-6:
            return math.inf
        return self.length_m / speed


@dataclass
class ZoneState:
    """What the cameras currently report for one zone."""

    zone_id: int
    occupancy: float
    # Net rate people are leaving by routes this graph does not model —
    # exits, darshan throughput, side passages.
    drain_pps: float = 0.0


# ── Forecast ──────────────────────────────────────────────────────────────

@dataclass
class ZoneOutlook:
    zone_id: int
    name: str
    start_density: float
    peak_density: float
    peak_at_s: float
    level_of_service: str
    breaches: bool
    breach_at_s: float | None
    # None for a sink: headroom is how many more people a zone can take before
    # its ceiling, and an exit has neither. Reporting 0.0 would read as "full".
    headroom_persons: float | None
    sink: bool = False
    # For a sink, how many people left through it within the horizon. This is
    # the number that says whether opening an exit actually helped.
    egress_persons: float = 0.0


@dataclass
class Forecast:
    verdict: str
    released: float
    horizon_s: float
    zones: list[ZoneOutlook]
    reasons: list[str] = field(default_factory=list)
    safe_cohort: float | None = None
    # How many of `released` physically got through the gate within the
    # horizon. Tracked because a forecast that reports 'safe' when most of the
    # cohort never fit through is not safe, it is unfinished — the remainder
    # are still outside the gate, which is its own hazard and one this graph
    # does not see.
    admitted: float = 0.0

    @property
    def not_admitted(self) -> float:
        return max(0.0, self.released - self.admitted)

    @property
    def worst(self) -> ZoneOutlook | None:
        return max(self.zones, key=lambda z: z.peak_density, default=None)


class CrowdGraph:
    """The site as capacity nodes and metered routes between them."""

    def __init__(self, zones: Iterable[CapacityZone], links: Iterable[Link]) -> None:
        self.zones = {z.id: z for z in zones}
        self.links = list(links)
        self._out: dict[int, list[Link]] = {}
        for link in self.links:
            if link.src not in self.zones or link.dst not in self.zones:
                raise ValueError(f"link {link.src}→{link.dst} references an unknown zone")
            self._out.setdefault(link.src, []).append(link)

    def has_outbound(self, zone_id: int) -> bool:
        """Does this graph already model a route out of `zone_id`?

        Anything deriving `ZoneState.drain_pps` from a measured outflow needs
        this. A camera counts *everyone* who leaves a zone; `drain_pps` means
        only those leaving by routes the graph does not model. For a zone with
        an outbound link, `simulate()` is already walking those people down it,
        so feeding the measured total in as drain removes them twice — and the
        second copy is deleted rather than delivered, so the zone reads emptier
        than it is and the zone downstream never sees the arrivals.
        """
        return bool(self._out.get(zone_id))

    # -- core simulation --

    def simulate(
        self,
        states: dict[int, ZoneState],
        *,
        release_into: int,
        cohort: float,
        release_seconds: float,
        horizon_s: float = 300.0,
        dt: float = 1.0,
    ) -> Forecast:
        """Forward-propagate a released cohort and watch every zone's density.

        Explicit discrete time rather than a closed form because the link
        capacities depend on the densities they are feeding, which change as
        the cohort moves — the system is coupled, and the coupling is the
        interesting part.
        """
        if release_into not in self.zones:
            raise ValueError(f"unknown release zone {release_into}")
        if self.zones[release_into].sink:
            raise ValueError(
                f"zone {release_into} is an exit, not a zone people can be "
                f"released into"
            )

        occupancy = {
            zid: float(states[zid].occupancy) if zid in states else 0.0
            for zid in self.zones
        }
        drain = {
            zid: float(states[zid].drain_pps) if zid in states else 0.0
            for zid in self.zones
        }

        peak = {zid: self.zones[zid].density(occupancy[zid]) for zid in self.zones}
        peak_at = {zid: 0.0 for zid in self.zones}
        breach_at: dict[int, float | None] = {zid: None for zid in self.zones}
        start = dict(peak)

        egress = {zid: 0.0 for zid in self.zones}

        # Flag a zone that is already over its ceiling before anything is
        # released — the answer is then 'deny' regardless of cohort size.
        for zid, zone in self.zones.items():
            if not zone.sink and start[zid] > zone.max_density:
                breach_at[zid] = 0.0

        release_rate = cohort / release_seconds if release_seconds > 0 else 0.0
        remaining = float(cohort)
        t = 0.0

        while t < horizon_s:
            # Admit part of the cohort, metered by the room actually available.
            # Without the room clamp a gate could inject 5000 people into a
            # compartment that physically holds 2400, and the forecast would
            # report a density no floor can produce. People who do not fit
            # stay in `remaining` — they are still outside, waiting.
            if remaining > 0 and (release_seconds <= 0 or t < release_seconds):
                entry = self.zones[release_into]
                room = max(0.0, entry.jam_capacity - occupancy[release_into])
                wanted = remaining if release_seconds <= 0 else release_rate * dt
                admitted = min(remaining, wanted, room)
                occupancy[release_into] += admitted
                remaining -= admitted

            # Move people along links. Computed against the state at the start
            # of the step so the order zones are visited cannot change the
            # result.
            moves: list[tuple[int, int, float]] = []
            for zid in self.zones:
                outbound = self._out.get(zid, [])
                if not outbound or occupancy[zid] <= 0:
                    continue
                available = occupancy[zid]
                src_density = self.zones[zid].density(available)

                # What each route could pass this step, on its own.
                capacities: list[tuple[Link, float]] = []
                for link in outbound:
                    dst = self.zones[link.dst]
                    dst_density = dst.density(occupancy[link.dst])
                    # A receiving zone at its ceiling stops accepting outright;
                    # short of that, the supply half of link_flow_pps() already
                    # tapers the flow as it congests.
                    room = max(0.0, dst.jam_capacity - occupancy[link.dst])
                    capacities.append((
                        link,
                        max(0.0, min(
                            link_flow_pps(link.width_m, src_density, dst_density) * dt,
                            room,
                        )),
                    ))

                total = sum(capacity for _, capacity in capacities)
                if total <= 0:
                    continue

                # Share the people who are here across the routes in proportion
                # to what those routes can actually pass.
                #
                # An earlier version gave each link `available / len(outbound)`,
                # which ignores width entirely: with a jammed 1.2 m turnstile and
                # open 1.8 m doors side by side, half the crowd was allocated to
                # the turnstile, could not pass, and waited there while capacity
                # went unused next to them. Only binding when people are scarce
                # relative to capacity — above that every route runs flat out,
                # which `scale` capping at 1.0 preserves.
                scale = min(1.0, available / total)
                for link, capacity in capacities:
                    moved = capacity * scale
                    if moved > 0:
                        moves.append((zid, link.dst, moved))

            for src, dst, amount in moves:
                occupancy[src] -= amount
                occupancy[dst] += amount

            # Anyone who reached a sink has left the site. Flush it, so it is
            # empty again at the top of the next step and the door it stands
            # for keeps passing people at its full width.
            for zid, zone in self.zones.items():
                if zone.sink and occupancy[zid] > 0:
                    egress[zid] += occupancy[zid]
                    occupancy[zid] = 0.0

            # Unmodelled exits.
            for zid in self.zones:
                occupancy[zid] = max(0.0, occupancy[zid] - drain[zid] * dt)

            t += dt

            for zid, zone in self.zones.items():
                if zone.sink:
                    continue
                density = zone.density(occupancy[zid])
                if density > peak[zid]:
                    peak[zid], peak_at[zid] = density, t
                if breach_at[zid] is None and density > zone.max_density:
                    breach_at[zid] = t

        outlooks = [
            ZoneOutlook(
                zone_id=zid,
                name=zone.name,
                start_density=round(start[zid], 3),
                peak_density=round(peak[zid], 3),
                peak_at_s=peak_at[zid],
                level_of_service=level_of_service(peak[zid], queuing=zone.queuing),
                breaches=breach_at[zid] is not None,
                breach_at_s=breach_at[zid],
                headroom_persons=(
                    None if zone.sink
                    else round(zone.capacity_at(zone.max_density) - occupancy[zid], 1)
                ),
                sink=zone.sink,
                egress_persons=round(egress[zid], 1),
            )
            for zid, zone in self.zones.items()
        ]
        outlooks.sort(key=lambda o: o.peak_density, reverse=True)

        return Forecast(
            verdict=VERDICT_DENY if any(o.breaches for o in outlooks) else VERDICT_SAFE,
            released=float(cohort),
            horizon_s=horizon_s,
            zones=outlooks,
            admitted=float(cohort) - remaining,
        )

    # -- the question an operator actually asks --

    def evaluate_release(
        self,
        states: dict[int, ZoneState],
        *,
        gate_zone: int,
        cohort: float,
        release_seconds: float = 60.0,
        horizon_s: float = 300.0,
    ) -> Forecast:
        """Should this gate open, and for how many?

        Returns `safe`, or `limit` with the largest cohort that clears the
        horizon, or `deny` when no cohort is safe because a zone is already
        over its ceiling.
        """
        forecast = self.simulate(
            states,
            release_into=gate_zone,
            cohort=cohort,
            release_seconds=release_seconds,
            horizon_s=horizon_s,
        )

        def with_remainder(result: Forecast) -> Forecast:
            """Note anyone who never got through, whatever the verdict.

            A forecast that reports on the people inside the gate and says
            nothing about the thousands still outside it is answering half the
            question — and the half it omits is where the crowd actually is.
            """
            if result.not_admitted > 1.0:
                result.reasons.append(
                    f"{result.not_admitted:.0f} of {cohort:.0f} would not pass the "
                    f"gate within {horizon_s:.0f}s and would still be outside it. "
                    f"That queue is a hazard this graph does not model — give it "
                    f"its own zone."
                )
            return result

        # 'Safe' but most of them never got through is not an answer. Downgrade
        # to a limit at what actually fits.
        if forecast.verdict == VERDICT_SAFE and forecast.not_admitted > 1.0:
            forecast.verdict = VERDICT_LIMIT
            forecast.safe_cohort = math.floor(forecast.admitted)
            forecast.reasons.append(
                f"Only {forecast.admitted:.0f} of {cohort:.0f} could pass the gate "
                f"within {horizon_s:.0f}s — the receiving zone is physically full "
                f"before the rest arrive."
            )
            return with_remainder(forecast)

        if forecast.verdict == VERDICT_SAFE:
            forecast.reasons.append(
                f"{cohort:.0f} people over {release_seconds:.0f}s clears the "
                f"{horizon_s:.0f}s horizon."
            )
            worst = forecast.worst
            if worst:
                forecast.reasons.append(
                    f"Worst case {worst.name} reaches {worst.peak_density:.2f} p/m² "
                    f"(LoS {worst.level_of_service}) at +{worst.peak_at_s:.0f}s."
                )
            forecast.safe_cohort = cohort
            return forecast

        # Something breaches. Is it already breached with nothing released?
        empty = self.simulate(
            states, release_into=gate_zone, cohort=0.0,
            release_seconds=0.0, horizon_s=horizon_s,
        )
        if any(o.breaches for o in empty.zones):
            already = [o for o in empty.zones if o.breaches]
            forecast.verdict = VERDICT_DENY
            forecast.safe_cohort = 0.0
            forecast.reasons.append(
                "Hold the gate. "
                + ", ".join(
                    f"{o.name} is already at {o.peak_density:.2f} p/m² "
                    f"(LoS {o.level_of_service})"
                    for o in already
                )
                + " with nothing released."
            )
            forecast.reasons.append(
                "Throughput falls above about 2 p/m², so adding people now "
                "would slow the drain rather than speed it."
            )
            return with_remainder(forecast)

        safe = self._largest_safe_cohort(
            states, gate_zone, cohort, release_seconds, horizon_s
        )
        forecast.verdict = VERDICT_LIMIT
        forecast.safe_cohort = safe
        blocked = [o for o in forecast.zones if o.breaches]
        forecast.reasons.append(
            f"Release at most {safe:.0f} — {cohort:.0f} would put "
            + ", ".join(
                f"{o.name} over {self.zones[o.zone_id].max_density:.1f} p/m² "
                f"at +{o.breach_at_s:.0f}s"
                for o in blocked
            )
            + "."
        )
        if release_seconds > 0 and safe > 0:
            forecast.reasons.append(
                f"Equivalently, hold the release rate at or below "
                f"{safe / release_seconds:.2f} persons/second."
            )
        return with_remainder(forecast)

    def _largest_safe_cohort(
        self,
        states: dict[int, ZoneState],
        gate_zone: int,
        upper: float,
        release_seconds: float,
        horizon_s: float,
        *,
        tolerance: float = 1.0,
    ) -> float:
        """Bisect for the biggest cohort that breaches nothing.

        Monotone in cohort size — a larger release cannot make a zone less
        dense — so bisection is exact to the tolerance rather than a heuristic.
        """
        low, high = 0.0, float(upper)
        while high - low > tolerance:
            mid = (low + high) / 2
            result = self.simulate(
                states, release_into=gate_zone, cohort=mid,
                release_seconds=release_seconds, horizon_s=horizon_s,
            )
            if any(o.breaches for o in result.zones):
                high = mid
            else:
                low = mid
        return math.floor(low)
