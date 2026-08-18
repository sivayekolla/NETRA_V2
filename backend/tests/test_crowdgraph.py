"""Crowd capacity forecasting.

The first backend tests in the repository. They need no database and no
running stack — `crowdgraph` is deliberately pure functions over dataclasses,
because the module that decides whether to hold a gate should be testable
without infrastructure.

Modelled on the Tirumala case: four camera zones around a queue complex, a
gate that releases a compartment toward darshan, and the question of whether
the receiving zone can absorb it.

    cd backend && python -m pytest tests -q
"""

from __future__ import annotations

import math

import pytest

from app.services.crowdgraph import (
    COMFORT_DENSITY,
    CRUSH_DENSITY,
    JAM_DENSITY,
    VERDICT_DENY,
    VERDICT_LIMIT,
    VERDICT_SAFE,
    CapacityZone,
    CrowdGraph,
    Link,
    ZoneState,
    level_of_service,
    link_flow_pps,
    specific_flow,
    walking_speed,
)

# ── The fundamental diagram ───────────────────────────────────────────────


class TestWalkingSpeed:
    def test_free_speed_on_an_empty_floor(self):
        assert walking_speed(0.0) == pytest.approx(1.34)

    def test_stops_at_jam_density(self):
        assert walking_speed(JAM_DENSITY) == 0.0
        assert walking_speed(JAM_DENSITY + 2) == 0.0

    def test_monotonically_decreasing(self):
        speeds = [walking_speed(d) for d in [0.5, 1.0, 2.0, 3.0, 4.0, 5.0]]
        assert speeds == sorted(speeds, reverse=True)

    def test_crush_density_is_a_shuffle(self):
        """At 4 p/m² people are barely moving — that is the point of the band."""
        assert 0.0 < walking_speed(CRUSH_DENSITY) < 0.35


class TestSpecificFlow:
    def test_zero_at_both_extremes(self):
        # Nobody to move, versus nobody able to move.
        assert specific_flow(0.0) == pytest.approx(0.0)
        assert specific_flow(JAM_DENSITY) == 0.0

    def test_peaks_in_the_middle_then_falls(self):
        """The counter-intuitive half of the curve, and the whole reason this
        module exists: a denser crowd passes FEWER people, not more."""
        densities = [i * 0.1 for i in range(1, 54)]
        flows = [specific_flow(d) for d in densities]
        peak = max(flows)
        peak_at = densities[flows.index(peak)]

        assert 1.0 < peak < 1.5, f"peak specific flow {peak} outside observed range"
        assert 1.5 < peak_at < 2.5, f"peak at {peak_at} p/m², expected near 2"
        # Past the peak, adding density costs throughput.
        assert specific_flow(4.0) < specific_flow(2.0)
        assert specific_flow(5.0) < specific_flow(4.0)


class TestLevelOfService:
    def test_walkway_bands(self):
        assert level_of_service(0.2) == "A"
        assert level_of_service(0.5) == "C"
        assert level_of_service(1.5) == "E"
        assert level_of_service(3.0) == "F"

    def test_queuing_areas_tolerate_more(self):
        """A pilgrim standing in a compartment expects to be closer to
        strangers than someone walking down a corridor.

        1.0 p/m² is Fruin queuing band B (0.9-1.2 m²/person) but walkway band
        D — the same density is comfortable standing and degraded walking.
        """
        assert level_of_service(1.0, queuing=True) == "B"
        assert level_of_service(1.0, queuing=False) == "D"
        assert level_of_service(0.5, queuing=True) == "A"


# ── A four-camera site ────────────────────────────────────────────────────


def tirumala_like() -> CrowdGraph:
    """Four zones: a holding compartment, two corridors, and the gate hall.

    Sized so the arithmetic is checkable by hand: the compartment is large,
    the corridors are narrow, and the hall is the bottleneck.
    """
    zones = [
        CapacityZone(1, "Compartment A", usable_area_sqm=600.0, queuing=True),
        CapacityZone(2, "Corridor B", usable_area_sqm=200.0),
        CapacityZone(3, "Corridor C", usable_area_sqm=200.0),
        CapacityZone(4, "Gate hall D", usable_area_sqm=150.0),
    ]
    links = [
        Link(1, 2, width_m=2.0, length_m=40.0),
        Link(1, 3, width_m=2.0, length_m=40.0),
        Link(2, 4, width_m=1.5, length_m=25.0),
        Link(3, 4, width_m=1.5, length_m=25.0),
    ]
    return CrowdGraph(zones, links)


def quiet() -> dict[int, ZoneState]:
    return {
        1: ZoneState(1, occupancy=200.0),
        2: ZoneState(2, occupancy=40.0),
        3: ZoneState(3, occupancy=40.0),
        # The hall drains toward darshan.
        4: ZoneState(4, occupancy=60.0, drain_pps=2.0),
    }


class TestTopology:
    def test_a_link_to_a_missing_zone_is_rejected(self):
        with pytest.raises(ValueError, match="unknown zone"):
            CrowdGraph([CapacityZone(1, "A", 100.0)], [Link(1, 99, 2.0, 10.0)])

    def test_releasing_into_an_unknown_zone_is_rejected(self):
        with pytest.raises(ValueError, match="unknown release zone"):
            tirumala_like().evaluate_release(quiet(), gate_zone=42, cohort=10)


class TestSafeRelease:
    def test_a_small_cohort_into_a_quiet_site_is_safe(self):
        forecast = tirumala_like().evaluate_release(
            quiet(), gate_zone=1, cohort=150, release_seconds=60
        )
        assert forecast.verdict == VERDICT_SAFE
        assert forecast.safe_cohort == 150
        assert forecast.reasons

    def test_every_zone_gets_an_outlook(self):
        forecast = tirumala_like().evaluate_release(
            quiet(), gate_zone=1, cohort=100, release_seconds=60
        )
        assert {z.zone_id for z in forecast.zones} == {1, 2, 3, 4}
        assert all(z.level_of_service in "ABCDEF" for z in forecast.zones)

    def test_outlooks_are_ordered_worst_first(self):
        forecast = tirumala_like().evaluate_release(
            quiet(), gate_zone=1, cohort=100, release_seconds=60
        )
        peaks = [z.peak_density for z in forecast.zones]
        assert peaks == sorted(peaks, reverse=True)
        assert forecast.worst is forecast.zones[0]


class TestLimitedRelease:
    def test_a_cohort_that_would_breach_is_limited_not_denied(self):
        """The operator's real question is 'how many', not 'yes or no'."""
        forecast = tirumala_like().evaluate_release(
            quiet(), gate_zone=1, cohort=4000, release_seconds=60
        )
        assert forecast.verdict == VERDICT_LIMIT
        assert forecast.safe_cohort is not None
        assert 0 < forecast.safe_cohort < 4000

    def test_the_recommended_cohort_actually_passes(self):
        """The bisection has to return a cohort that really is safe, or the
        advice is worse than useless."""
        graph = tirumala_like()
        forecast = graph.evaluate_release(
            quiet(), gate_zone=1, cohort=4000, release_seconds=60
        )
        assert forecast.safe_cohort is not None

        recheck = graph.simulate(
            quiet(), release_into=1, cohort=forecast.safe_cohort,
            release_seconds=60, horizon_s=300,
        )
        assert not any(z.breaches for z in recheck.zones)

    def test_one_more_than_the_recommendation_does_breach(self):
        """Tightness: the bisection should sit at the boundary, not far under
        it — an over-conservative limit gets ignored by operators."""
        graph = tirumala_like()
        forecast = graph.evaluate_release(
            quiet(), gate_zone=1, cohort=4000, release_seconds=60
        )
        over = graph.simulate(
            quiet(), release_into=1, cohort=forecast.safe_cohort + 40,
            release_seconds=60, horizon_s=300,
        )
        assert any(z.breaches for z in over.zones)

    def test_a_slower_release_permits_a_larger_cohort(self):
        """Metering is the lever. The same number of people is safe if they
        arrive slowly enough for the hall to drain."""
        graph = tirumala_like()
        fast = graph.evaluate_release(
            quiet(), gate_zone=1, cohort=4000, release_seconds=30
        )
        slow = graph.evaluate_release(
            quiet(), gate_zone=1, cohort=4000, release_seconds=240
        )
        assert slow.safe_cohort > fast.safe_cohort


class TestDenial:
    def test_an_already_breached_downstream_zone_denies_the_gate(self):
        """This is the Tirumala scenario: the lines are over capacity before
        the gate opens. The answer must be 'hold', with a reason."""
        states = quiet()
        states[4] = ZoneState(4, occupancy=700.0, drain_pps=2.0)   # 4.7 p/m²

        forecast = tirumala_like().evaluate_release(
            states, gate_zone=1, cohort=500, release_seconds=60
        )
        assert forecast.verdict == VERDICT_DENY
        assert forecast.safe_cohort == 0.0
        joined = " ".join(forecast.reasons)
        assert "Hold the gate" in joined
        assert "Gate hall D" in joined

    def test_the_denial_explains_the_throughput_trap(self):
        """An operator told only 'no' will override it. Told *why* adding
        people slows the drain, they have something to act on."""
        states = quiet()
        states[4] = ZoneState(4, occupancy=700.0, drain_pps=2.0)
        forecast = tirumala_like().evaluate_release(
            states, gate_zone=1, cohort=500, release_seconds=60
        )
        assert "slow the drain" in " ".join(forecast.reasons)


class TestBackPressure:
    def test_link_flow_falls_as_the_receiving_zone_congests(self):
        """Back-pressure at the link, which is the mechanism.

        This is the assertion that pins the bug this module had: capacity was
        derived from the destination density via the *rising* half of the
        fundamental diagram, so a filling downstream zone appeared to pull
        harder and congestion propagated forwards. Flow past the critical
        density must fall.
        """
        gate = 1.5   # metres of clear width
        free = link_flow_pps(gate, 3.0, 0.5)
        congested = link_flow_pps(gate, 3.0, 4.5)
        jammed = link_flow_pps(gate, 3.0, 5.2)

        assert free > congested > jammed
        assert jammed < free * 0.2

    def test_a_blocked_exit_backs_congestion_upstream(self):
        """The mechanism behind most crowd disasters: the blockage is
        downstream, the crush happens upstream of it.

        Needs a cohort large enough to press. With only 800 people across a
        600 m² compartment and two 200 m² corridors the system is
        supply-limited upstream — nothing is dense enough to queue, so the
        back-pressure is real but invisible in the corridor densities.
        """
        graph = tirumala_like()
        draining = graph.simulate(
            quiet(), release_into=1, cohort=3000, release_seconds=60, horizon_s=300
        )

        blocked = dict(quiet())
        blocked[4] = ZoneState(4, occupancy=60.0, drain_pps=0.0)   # darshan stops
        stalled = graph.simulate(
            blocked, release_into=1, cohort=3000, release_seconds=60, horizon_s=300
        )

        def peak(forecast, zone_id):
            return next(z.peak_density for z in forecast.zones if z.zone_id == zone_id)

        # The hall fills, and the corridors feeding it fill behind it.
        assert peak(stalled, 4) > peak(draining, 4)
        assert peak(stalled, 2) > peak(draining, 2)
        assert peak(stalled, 3) > peak(draining, 3)

    def test_occupancy_is_capped_by_physics_not_by_the_safety_limit(self):
        """The two ceilings are different numbers and must stay different.

        `max_density` (4.0) is the safety threshold breaches are judged
        against. The simulation is clamped at the *jam* density (5.4), because
        people can physically pack past 4.0 — that is precisely the event
        worth predicting. Clamping at 4.0 instead makes a zone pin at 3.99 and
        never register a breach, so a release that would drive a hall to a
        lethal density reports as safe.
        """
        graph = tirumala_like()
        forecast = graph.simulate(
            quiet(), release_into=1, cohort=5000, release_seconds=10, horizon_s=600
        )
        worst = forecast.zones[0]

        assert worst.peak_density > CRUSH_DENSITY, "should exceed the safety ceiling"
        assert worst.breaches and worst.breach_at_s is not None
        for outlook in forecast.zones:
            # Nobody occupies floor that does not exist.
            assert outlook.peak_density <= JAM_DENSITY * 1.01

    def test_a_cohort_too_large_to_fit_is_reported_not_hidden(self):
        """'Safe' because most of them never got in is not safe."""
        graph = tirumala_like()
        forecast = graph.evaluate_release(
            quiet(), gate_zone=4, cohort=5000, release_seconds=30
        )
        assert forecast.not_admitted > 0
        assert forecast.verdict in (VERDICT_LIMIT, VERDICT_DENY)
        assert "still be outside" in " ".join(forecast.reasons) or \
               "Hold the gate" in " ".join(forecast.reasons)


class TestDrainSemantics:
    """`drain_pps` counts ONLY what leaves by routes the graph does not model.

    Getting this wrong is not a rounding error. A camera's `flow_out` is the
    zone's *total* outflow, and feeding that in for a zone that also has a
    modelled link subtracts those people twice — once as drain, once along the
    link — while the drained copy is destroyed instead of delivered. Both sides
    of the link then read emptier than they will be, which makes the forecast
    optimistic. These tests pin the distinction so the loader in
    `routers/crowd.py` cannot quietly go back to the measured total.
    """

    def test_has_outbound_distinguishes_terminal_zones(self):
        graph = tirumala_like()
        assert graph.has_outbound(1)
        assert graph.has_outbound(2)
        assert graph.has_outbound(3)
        # The gate hall empties toward darshan, which this graph does not
        # model, so its whole measured outflow is legitimately drain.
        assert not graph.has_outbound(4)

    def test_a_drain_on_a_linked_zone_steals_its_downstream_arrivals(self):
        graph = tirumala_like()

        def corridor_peak(states):
            forecast = graph.simulate(
                states, release_into=1, cohort=0.0,
                release_seconds=0.0, horizon_s=120,
            )
            return next(z.peak_density for z in forecast.zones if z.zone_id == 2)

        honest = corridor_peak({1: ZoneState(1, occupancy=900.0)})
        double_counted = corridor_peak(
            {1: ZoneState(1, occupancy=900.0, drain_pps=3.0)}
        )

        # The drain deletes people the link was about to deliver, so the
        # corridor downstream is under-forecast — the dangerous direction.
        assert double_counted < honest

    def test_a_drain_on_a_terminal_zone_is_legitimate(self):
        """The same number on a zone with no modelled exit is correct, and has
        to keep working — this is how the gate hall empties at all."""
        graph = tirumala_like()

        def hall_headroom(states):
            forecast = graph.simulate(
                states, release_into=1, cohort=0.0,
                release_seconds=0.0, horizon_s=120,
            )
            return next(z.headroom_persons for z in forecast.zones if z.zone_id == 4)

        still = hall_headroom({4: ZoneState(4, occupancy=500.0)})
        draining = hall_headroom({4: ZoneState(4, occupancy=500.0, drain_pps=2.0)})

        assert draining > still


class TestSideExits:
    """An exit is a zone-and-link, not a drain rate.

    The distinction is the whole point. A `drain_pps` removes people at a fixed
    rate however dense the crowd at the door; a link removes them at what the
    door's clear width can pass, which *falls* once the crowd in front of it
    packs past the critical density. Modelling exits the second way is what lets
    the forecast see a door that stops coping exactly when it is needed.
    """

    def with_exit(self, width_m: float = 1.8) -> CrowdGraph:
        """The same site, with street doors off the gate hall."""
        zones = [
            CapacityZone(1, "Compartment A", usable_area_sqm=600.0, queuing=True),
            CapacityZone(2, "Corridor B", usable_area_sqm=200.0),
            CapacityZone(3, "Corridor C", usable_area_sqm=200.0),
            CapacityZone(4, "Gate hall D", usable_area_sqm=150.0),
            CapacityZone(5, "Street", usable_area_sqm=1.0, sink=True),
        ]
        links = [
            Link(1, 2, width_m=2.0, length_m=40.0),
            Link(1, 3, width_m=2.0, length_m=40.0),
            Link(2, 4, width_m=1.5, length_m=25.0),
            Link(3, 4, width_m=1.5, length_m=25.0),
            Link(4, 5, width_m=width_m, length_m=10.0),
        ]
        return CrowdGraph(zones, links)

    def sealed(self) -> dict[int, ZoneState]:
        """Quiet, but with no unmodelled drain — every exit is in the graph."""
        states = quiet()
        states[4] = ZoneState(4, occupancy=60.0, drain_pps=0.0)
        return states

    def test_a_sink_has_no_density_however_many_arrive(self):
        zone = CapacityZone(9, "Street", usable_area_sqm=1.0, sink=True)
        assert zone.density(5000.0) == 0.0
        assert zone.jam_capacity == math.inf

    def test_a_sink_never_breaches_and_reports_no_headroom(self):
        graph = self.with_exit()
        forecast = graph.simulate(
            self.sealed(), release_into=1, cohort=2000,
            release_seconds=60, horizon_s=300,
        )
        street = next(z for z in forecast.zones if z.zone_id == 5)

        assert street.sink
        assert not street.breaches
        assert street.peak_density == 0.0
        # Not 0.0 — that would read as 'full'.
        assert street.headroom_persons is None
        assert street.egress_persons > 0

    def test_modelling_the_exit_relieves_the_hall_it_serves(self):
        """The payoff. Leave the doors out of the graph and the only way out of
        the hall is the turnstile, so the forecast over-states its density."""
        sealed = self.sealed()
        without = tirumala_like().simulate(
            sealed, release_into=1, cohort=2000, release_seconds=60, horizon_s=300,
        )
        with_doors = self.with_exit().simulate(
            sealed, release_into=1, cohort=2000, release_seconds=60, horizon_s=300,
        )

        def hall_peak(forecast):
            return next(z.peak_density for z in forecast.zones if z.zone_id == 4)

        assert hall_peak(with_doors) < hall_peak(without)

    def test_a_wider_door_clears_more_people(self):
        narrow = self.with_exit(width_m=0.9).simulate(
            self.sealed(), release_into=1, cohort=2000,
            release_seconds=60, horizon_s=300,
        )
        wide = self.with_exit(width_m=3.6).simulate(
            self.sealed(), release_into=1, cohort=2000,
            release_seconds=60, horizon_s=300,
        )

        def egressed(forecast):
            return next(z.egress_persons for z in forecast.zones if z.zone_id == 5)

        assert egressed(wide) > egressed(narrow)

    def test_nobody_is_lost_between_the_compartment_and_the_street(self):
        """Conservation: everyone is either still inside a zone or out through a
        door. Nothing in this model may quietly delete a person — that is how
        the drain double-count stayed invisible as long as it did.
        """
        graph = self.with_exit()
        states = self.sealed()
        forecast = graph.simulate(
            states, release_into=1, cohort=1500,
            release_seconds=60, horizon_s=600,
        )

        inside = egressed = 0.0
        for outlook in forecast.zones:
            zone = graph.zones[outlook.zone_id]
            if zone.sink:
                egressed += outlook.egress_persons
            else:
                # headroom is the ceiling capacity less whoever is still there.
                inside += (
                    zone.capacity_at(zone.max_density) - outlook.headroom_persons
                )

        started = sum(state.occupancy for state in states.values())
        assert inside + egressed == pytest.approx(
            started + forecast.admitted, abs=1.0
        )

    def test_releasing_people_into_an_exit_is_rejected(self):
        with pytest.raises(ValueError, match="is an exit"):
            self.with_exit().evaluate_release(self.sealed(), gate_zone=5, cohort=100)


class TestRouteAllocation:
    """People are shared across outbound routes by what each can pass.

    An even split ignores width, which strands people behind a narrow route
    while a wide one beside it goes unused.
    """

    def two_exits(self, narrow: float, wide: float) -> CrowdGraph:
        return CrowdGraph(
            [
                CapacityZone(1, "Hall", usable_area_sqm=200.0),
                CapacityZone(2, "Narrow way out", usable_area_sqm=1.0, sink=True),
                CapacityZone(3, "Wide way out", usable_area_sqm=1.0, sink=True),
            ],
            [
                Link(1, 2, width_m=narrow, length_m=10.0),
                Link(1, 3, width_m=wide, length_m=10.0),
            ],
        )

    def test_the_wider_route_takes_more_people(self):
        graph = self.two_exits(narrow=1.0, wide=3.0)
        forecast = graph.simulate(
            {1: ZoneState(1, occupancy=400.0)}, release_into=1, cohort=0.0,
            release_seconds=0.0, horizon_s=120,
        )
        egress = {z.zone_id: z.egress_persons for z in forecast.zones if z.sink}

        # Three times the clear width, so roughly three times the people —
        # not the half-and-half an even split would give.
        assert egress[3] > egress[2] * 2

    def test_equal_widths_still_share_equally(self):
        graph = self.two_exits(narrow=2.0, wide=2.0)
        forecast = graph.simulate(
            {1: ZoneState(1, occupancy=400.0)}, release_into=1, cohort=0.0,
            release_seconds=0.0, horizon_s=120,
        )
        egress = {z.zone_id: z.egress_persons for z in forecast.zones if z.sink}
        assert egress[2] == pytest.approx(egress[3], rel=0.01)

    def test_nobody_is_stranded_behind_a_blocked_route(self):
        """A route into a zone that can accept nobody must not be allocated a
        share of the crowd.

        Tested differentially: a blocked route present must clear the hall at the
        same rate as no second route at all. Under an even split the blocked
        version cleared roughly half as many, because half the crowd was assigned
        to a door they could not pass and waited there.
        """
        zones = [
            CapacityZone(1, "Hall", usable_area_sqm=200.0),
            # Full to the physical limit: it can take nobody.
            CapacityZone(2, "Full room", usable_area_sqm=10.0),
            CapacityZone(3, "Street", usable_area_sqm=1.0, sink=True),
        ]
        states = {
            1: ZoneState(1, occupancy=100.0),
            2: ZoneState(2, occupancy=JAM_DENSITY * 10.0),
        }

        def egressed(links) -> float:
            forecast = CrowdGraph(zones, links).simulate(
                states, release_into=1, cohort=0.0,
                release_seconds=0.0, horizon_s=200,
            )
            return next(z.egress_persons for z in forecast.zones if z.zone_id == 3)

        open_route = Link(1, 3, width_m=2.0, length_m=10.0)
        blocked_route = Link(1, 2, width_m=2.0, length_m=10.0)

        assert egressed([open_route]) == pytest.approx(
            egressed([blocked_route, open_route]), rel=0.001
        )

    def test_a_blocked_route_receives_nobody(self):
        graph = CrowdGraph(
            [
                CapacityZone(1, "Hall", usable_area_sqm=200.0),
                CapacityZone(2, "Full room", usable_area_sqm=10.0),
            ],
            [Link(1, 2, width_m=2.0, length_m=10.0)],
        )
        packed = JAM_DENSITY * 10.0
        forecast = graph.simulate(
            {1: ZoneState(1, occupancy=100.0), 2: ZoneState(2, occupancy=packed)},
            release_into=1, cohort=0.0, release_seconds=0.0, horizon_s=200,
        )
        full = next(z for z in forecast.zones if z.zone_id == 2)

        # Nobody may be packed past the physical limit.
        assert full.peak_density <= JAM_DENSITY * 1.001

    def test_conservation_holds_under_proportional_allocation(self):
        graph = self.two_exits(narrow=1.0, wide=3.0)
        forecast = graph.simulate(
            {1: ZoneState(1, occupancy=400.0)}, release_into=1, cohort=0.0,
            release_seconds=0.0, horizon_s=300,
        )
        hall = next(z for z in forecast.zones if z.zone_id == 1)
        inside = graph.zones[1].capacity_at(graph.zones[1].max_density) - (
            hall.headroom_persons or 0.0
        )
        out = sum(z.egress_persons for z in forecast.zones if z.sink)
        assert inside + out == pytest.approx(400.0, abs=1.0)


class TestMonotonicity:
    def test_a_bigger_cohort_is_never_less_dense(self):
        """The property bisection relies on. If it fails, the recommended
        cohort is meaningless."""
        graph = tirumala_like()
        peaks = []
        for cohort in (0, 200, 500, 1000, 2000):
            forecast = graph.simulate(
                quiet(), release_into=1, cohort=cohort,
                release_seconds=60, horizon_s=300,
            )
            peaks.append(max(z.peak_density for z in forecast.zones))
        assert peaks == sorted(peaks)


class TestZoneArithmetic:
    def test_density_uses_usable_area_not_gross(self):
        zone = CapacityZone(1, "Hall", usable_area_sqm=100.0)
        assert zone.density(250.0) == pytest.approx(2.5)

    def test_capacity_at_a_density(self):
        zone = CapacityZone(1, "Hall", usable_area_sqm=150.0)
        assert zone.capacity_at(CRUSH_DENSITY) == pytest.approx(600.0)

    def test_link_capacity_falls_as_the_receiving_zone_fills(self):
        """A 1.5 m gate passes fewer people into a packed hall than an empty
        one — the receiving density meters the flow, not the gate width."""
        link = Link(1, 2, width_m=1.5, length_m=20.0)
        assert link.capacity_pps(4.5) < link.capacity_pps(1.8)

    def test_travel_time_is_infinite_in_a_jam(self):
        link = Link(1, 2, width_m=2.0, length_m=50.0)
        assert link.travel_time_s(JAM_DENSITY) == math.inf
        assert link.travel_time_s(COMFORT_DENSITY) < 60
