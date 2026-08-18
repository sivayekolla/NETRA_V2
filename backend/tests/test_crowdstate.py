"""Interpreting camera metrics for the capacity graph.

This file exists because of D-26 and D-27. Both were defects in *this*
interpretation, both were optimistic — a forecast more generous than the physics
supports, and a green status computed from absent data — and neither was covered
by anything. The capacity model had 37 tests while the code deciding what to feed
it had none, so reverting either fix left the suite green.

Every test below fails if its fix is reverted. That is the point of them.
"""

from __future__ import annotations

import pytest

from app.services.crowdgraph import ZoneOutlook
from app.services.crowdstate import (
    STATUS_BREACH,
    STATUS_CLEAR,
    STATUS_UNKNOWN,
    STATUS_WATCH,
    MetricReading,
    drain_for,
    interpret,
    outlook_status,
)

CRITICAL = 1.75


def reading(head=100.0, flow_out=3.0, age_s=1.0) -> MetricReading:
    return MetricReading(head_count=head, flow_out=flow_out, age_s=age_s)


def outlook(
    zone_id=1, *, peak=0.0, breaches=False, sink=False, name="Zone"
) -> ZoneOutlook:
    return ZoneOutlook(
        zone_id=zone_id,
        name=name,
        start_density=0.0,
        peak_density=peak,
        peak_at_s=0.0,
        level_of_service="A",
        breaches=breaches,
        breach_at_s=0.0 if breaches else None,
        headroom_persons=None if sink else 10.0,
        sink=sink,
    )


# ── drain semantics (D-26) ────────────────────────────────────────────────


class TestDrainFor:
    def test_a_terminal_zone_contributes_its_whole_measured_outflow(self):
        """Nothing models where these people went, so the number is honest."""
        assert drain_for(2.5, modelled_outflow=False) == 2.5

    def test_a_zone_with_a_modelled_link_contributes_nothing(self):
        """The defect. Those people are already being walked down the link, so
        counting them here removes them twice and destroys the second copy."""
        assert drain_for(2.5, modelled_outflow=True) == 0.0

    def test_a_negative_reading_cannot_add_people(self):
        """A drain is an exit, not a source. Whatever produced a negative count,
        it is not licence to invent occupancy."""
        assert drain_for(-5.0, modelled_outflow=False) == 0.0


# ── freshness and sinks (D-27, D-30) ─────────────────────────────────────


class TestInterpret:
    def test_a_fresh_reading_is_used_as_given(self):
        state, stale = interpret(
            1, reading(head=240.0, flow_out=2.0),
            sink=False, modelled_outflow=False,
        )
        assert not stale
        assert state.occupancy == 240.0
        assert state.drain_pps == 2.0

    def test_a_zone_with_an_outbound_link_keeps_its_occupancy_but_loses_its_drain(self):
        state, stale = interpret(
            1, reading(head=240.0, flow_out=9.0),
            sink=False, modelled_outflow=True,
        )
        assert not stale
        assert state.occupancy == 240.0, "occupancy is measured and must survive"
        assert state.drain_pps == 0.0

    def test_a_reading_older_than_the_window_is_stale(self):
        state, stale = interpret(
            1, reading(head=240.0, age_s=61.0),
            sink=False, modelled_outflow=False, fresh_within_s=60.0,
        )
        assert stale
        assert state.occupancy == 0.0, "projected empty — the caller must flag it"

    def test_a_reading_exactly_at_the_window_is_still_fresh(self):
        _, stale = interpret(
            1, reading(age_s=60.0), sink=False, modelled_outflow=False,
            fresh_within_s=60.0,
        )
        assert not stale

    def test_no_reading_at_all_is_stale(self):
        state, stale = interpret(1, None, sink=False, modelled_outflow=False)
        assert stale
        assert state.occupancy == 0.0

    def test_an_exit_is_empty_and_never_stale(self):
        """A sink has no camera, so it can never satisfy a freshness rule. Held
        to one, a single exit row would park the whole site on 'unknown' for
        ever — over a zone that is empty by definition."""
        state, stale = interpret(4, None, sink=True, modelled_outflow=False)
        assert not stale
        assert state.occupancy == 0.0

    def test_an_exit_stays_empty_even_if_something_reports_for_it(self):
        state, stale = interpret(
            4, reading(head=500.0, flow_out=4.0),
            sink=True, modelled_outflow=False,
        )
        assert not stale
        assert state.occupancy == 0.0
        assert state.drain_pps == 0.0

    def test_a_negative_head_count_cannot_produce_negative_occupancy(self):
        state, _ = interpret(
            1, reading(head=-10.0), sink=False, modelled_outflow=False,
        )
        assert state.occupancy == 0.0


# ── the status word a wall display colours on (D-27) ─────────────────────


class TestOutlookStatus:
    def test_everything_reporting_and_quiet_is_clear(self):
        status = outlook_status(
            [outlook(1, peak=0.4), outlook(2, peak=1.0)], [],
            critical_density=CRITICAL,
        )
        assert status == STATUS_CLEAR

    def test_reaching_the_critical_density_is_a_watch(self):
        status = outlook_status(
            [outlook(1, peak=0.4), outlook(2, peak=CRITICAL)], [],
            critical_density=CRITICAL,
        )
        assert status == STATUS_WATCH

    def test_missing_data_is_never_clear(self):
        """The whole of D-27. Stale zones are projected as EMPTY, so a status
        derived from that projection reported 'clear' for a site whose cameras
        had all gone quiet — a green light computed from absent data."""
        status = outlook_status(
            [outlook(1, peak=0.0), outlook(2, peak=0.0)], [1, 2],
            critical_density=CRITICAL,
        )
        assert status == STATUS_UNKNOWN

    def test_missing_data_outranks_a_watch(self):
        """'watch' would imply the rest of the site is accounted for."""
        status = outlook_status(
            [outlook(1, peak=CRITICAL), outlook(2, peak=0.0)], [2],
            critical_density=CRITICAL,
        )
        assert status == STATUS_UNKNOWN

    def test_a_real_breach_outranks_missing_data(self):
        """A breach came from a zone that DID report, and is the more urgent
        fact. Downgrading it to 'unknown' because a different camera is quiet
        would bury the one thing worth acting on."""
        status = outlook_status(
            [outlook(1, peak=4.2, breaches=True), outlook(2, peak=0.0)], [2],
            critical_density=CRITICAL,
        )
        assert status == STATUS_BREACH

    def test_an_exit_never_triggers_a_watch(self):
        """A sink's density is zero by construction, so it cannot be near the
        critical density — but it also must not be read as a quiet zone that
        proves the site is fine."""
        status = outlook_status(
            [outlook(4, peak=0.0, sink=True)], [], critical_density=CRITICAL,
        )
        assert status == STATUS_CLEAR

    def test_no_zones_at_all_is_not_reported_as_clear_when_stale(self):
        assert outlook_status([], [1], critical_density=CRITICAL) == STATUS_UNKNOWN


# ── the property that ties it together ───────────────────────────────────


class TestNoOptimisticReading:
    @pytest.mark.parametrize("age", [0.0, 30.0, 59.9, 60.0])
    def test_fresh_data_is_trusted(self, age):
        _, stale = interpret(
            1, reading(age_s=age), sink=False, modelled_outflow=False
        )
        assert not stale

    @pytest.mark.parametrize("age", [60.1, 120.0, 3600.0])
    def test_old_data_is_never_trusted(self, age):
        _, stale = interpret(
            1, reading(age_s=age), sink=False, modelled_outflow=False
        )
        assert stale

    @pytest.mark.parametrize("modelled", [True, False])
    def test_drain_is_never_larger_than_the_measured_outflow(self, modelled):
        """The one-directional guarantee: this layer may discard outflow it
        cannot justify, and may never invent any."""
        measured = 4.0
        assert drain_for(measured, modelled_outflow=modelled) <= measured
