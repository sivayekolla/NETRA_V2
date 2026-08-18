"""The rule engine.

Every rule in analytics.py is stateful across frames by design — a single
frame must never raise an event, because detectors flicker and boxes wobble.
That makes the rules exactly the code least likely to be exercised correctly
by eyeballing it, and the most expensive to get wrong: a false stampede
precursor empties a concourse, and a missed one is the reason the system
exists.

These tests drive CameraAnalytics over simulated time with synthetic tracks
and assert both that each rule fires when it should and, just as importantly,
that it stays quiet when it should not.
"""

from __future__ import annotations

import pytest

from netra_edge.analytics import CameraAnalytics, Detection
from netra_edge.geometry import Homography

# 100 px per metre, no rotation or perspective — ground metres are pixels/100.
PIXELS_PER_METRE = 100.0
CALIBRATED = Homography.from_list(
    [1 / PIXELS_PER_METRE, 0, 0, 0, 1 / PIXELS_PER_METRE, 0, 0, 0, 1.0]
)


def config(**overrides) -> dict:
    cfg = {
        "metrics_interval": 1.0,
        "flow_window": 5.0,
        "stampede": {
            "density_threshold": 3.0,
            "speed_stall_mps": 0.25,
            "trend_window_s": 20.0,
            "min_head_count": 15,
        },
        "counter_flow": {
            "min_crowd_tracks": 5,
            "min_coherence": 0.50,
            "min_speed_mps": 0.30,
            "angle_threshold_deg": 120,
            "confirm_seconds": 3.0,
        },
        "flow_anomaly": {
            "baseline_window_s": 60.0,
            "min_baseline_samples": 10,
            "speed_drop_ratio": 0.40,
            "min_baseline_coherence": 0.45,
            "coherence_drop": 0.35,
            "min_head_count": 3,
            "confirm_seconds": 2.0,
            "holdoff_s": 30.0,
        },
        "loitering": {"dwell_seconds": 10.0, "radius_m": 3.0},
        "abandoned_object": {"dwell_seconds": 10.0, "min_person_distance_m": 3.0},
        "fallen_person": {"aspect_ratio": 1.4, "confirm_seconds": 3.0},
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(cfg.get(key), dict):
            cfg[key].update(value)
        else:
            cfg[key] = value
    return cfg


def make_analytics(*, calibrated=True, area=100.0, **cfg_overrides) -> CameraAnalytics:
    return CameraAnalytics(
        camera_id="CAM-TEST",
        zone_id=1,
        zone_area_sqm=area,
        homography=CALIBRATED if calibrated else Homography.identity(),
        cfg=config(**cfg_overrides),
        tripwires=cfg_overrides.pop("_tripwires", None),
        restricted=cfg_overrides.pop("_restricted", None),
    )


def person(track_id: int, x_m: float, y_m: float, *, width=0.5, height=1.7) -> Detection:
    """A person standing at (x, y) metres, as a pixel-space detection."""
    cx = x_m * PIXELS_PER_METRE
    feet = y_m * PIXELS_PER_METRE
    half = width * PIXELS_PER_METRE / 2
    return Detection(
        track_id=track_id,
        cls_name="person",
        bbox=(cx - half, feet - height * PIXELS_PER_METRE, cx + half, feet),
        confidence=0.9,
    )


def kinds(events) -> list[str]:
    return [e.kind for e in events]


def run(analytics, frames, *, dt=0.5, start=1000.0):
    """Drive the engine over a list of per-frame detection lists.

    Returns every event raised, in order.
    """
    collected = []
    for index, detections in enumerate(frames):
        _metrics, events = analytics.update(detections, now=start + index * dt)
        collected.extend(events)
    return collected


# ── Tripwires ─────────────────────────────────────────────────────────────

class TestTripwires:
    WIRE = [{"id": "TW-1", "name": "Entry", "p1": [0, 500], "p2": [1000, 500]}]

    def test_crossing_raises_one_event_with_a_direction(self):
        analytics = CameraAnalytics(
            "CAM-TEST", 1, 100.0, CALIBRATED, config(), tripwires=self.WIRE
        )
        # Walk from y=4 m to y=6 m, i.e. across the wire at y=5 m.
        events = run(analytics, [[person(1, 2.0, y)] for y in (4.0, 4.5, 5.5, 6.0)])

        crossings = [e for e in events if e.kind == "line_crossing"]
        assert len(crossings) == 1
        assert crossings[0].payload["tripwire_id"] == "TW-1"
        assert crossings[0].payload["direction"] in ("in", "out")

    def test_walking_parallel_never_crosses(self):
        analytics = CameraAnalytics(
            "CAM-TEST", 1, 100.0, CALIBRATED, config(), tripwires=self.WIRE
        )
        events = run(analytics, [[person(1, x, 3.0)] for x in (1.0, 2.0, 3.0, 4.0)])
        assert "line_crossing" not in kinds(events)

    def test_crossing_back_and_forth_counts_both_ways(self):
        analytics = CameraAnalytics(
            "CAM-TEST", 1, 100.0, CALIBRATED, config(), tripwires=self.WIRE
        )
        events = run(
            analytics,
            [[person(1, 2.0, y)] for y in (4.0, 6.0, 4.0, 6.0)],
        )
        directions = [
            e.payload["direction"] for e in events if e.kind == "line_crossing"
        ]
        assert len(directions) == 3
        assert directions[0] != directions[1]   # reversal flips the direction


# ── Restricted zones ──────────────────────────────────────────────────────

class TestRestrictedZone:
    ZONE = [
        {
            "id": "RZ-1",
            "name": "Plant room",
            "polygon": [[400, 400], [800, 400], [800, 800], [400, 800]],
        }
    ]

    def test_intrusion_fires_once_while_inside(self):
        analytics = CameraAnalytics(
            "CAM-TEST", 1, 100.0, CALIBRATED, config(), restricted=self.ZONE
        )
        events = run(analytics, [[person(1, 6.0, 6.0)] for _ in range(6)])
        assert kinds(events).count("zone_intrusion") == 1

    def test_leaving_and_re_entering_re_arms(self):
        analytics = CameraAnalytics(
            "CAM-TEST", 1, 100.0, CALIBRATED, config(), restricted=self.ZONE
        )
        positions = [(6.0, 6.0), (6.0, 6.0), (1.0, 1.0), (1.0, 1.0), (6.0, 6.0)]
        events = run(analytics, [[person(1, x, y)] for x, y in positions])
        assert kinds(events).count("zone_intrusion") == 2

    def test_outside_never_fires(self):
        analytics = CameraAnalytics(
            "CAM-TEST", 1, 100.0, CALIBRATED, config(), restricted=self.ZONE
        )
        events = run(analytics, [[person(1, 1.0, 1.0)] for _ in range(6)])
        assert "zone_intrusion" not in kinds(events)


# ── Loitering ─────────────────────────────────────────────────────────────

class TestLoitering:
    def test_standing_still_past_the_dwell_fires_once(self):
        analytics = make_analytics()
        events = run(analytics, [[person(1, 5.0, 5.0)] for _ in range(40)])
        assert kinds(events).count("loitering") == 1

    def test_walking_through_slowly_does_not_fire(self):
        """The radius test is what separates loitering from a slow walk."""
        analytics = make_analytics()
        frames = [[person(1, 1.0 + 0.4 * i, 5.0)] for i in range(40)]
        assert "loitering" not in kinds(run(analytics, frames))

    def test_below_the_dwell_threshold_is_silent(self):
        analytics = make_analytics()
        events = run(analytics, [[person(1, 5.0, 5.0)] for _ in range(10)])
        assert "loitering" not in kinds(events)


# ── Fallen person ─────────────────────────────────────────────────────────

class TestFallenPerson:
    @staticmethod
    def horizontal(track_id: int) -> Detection:
        # 2.0 m wide, 0.5 m tall → aspect 4.0, well past the 1.4 threshold.
        return Detection(
            track_id=track_id,
            cls_name="person",
            bbox=(300.0, 450.0, 500.0, 500.0),
            confidence=0.8,
        )

    def test_requires_the_aspect_to_persist(self):
        analytics = make_analytics()
        # 3 s confirm at dt=0.5 → needs more than 6 frames.
        early = run(analytics, [[self.horizontal(1)] for _ in range(4)])
        assert "fallen_person" not in kinds(early)

        later = run(analytics, [[self.horizontal(1)] for _ in range(10)],
                    start=1002.0)
        assert kinds(later).count("fallen_person") == 1

    def test_standing_back_up_clears_the_state(self):
        analytics = make_analytics()
        frames = [[self.horizontal(1)] for _ in range(4)]
        frames += [[person(1, 4.0, 5.0)] for _ in range(4)]
        frames += [[self.horizontal(1)] for _ in range(4)]
        # Neither horizontal run is long enough on its own, and the upright
        # frames in between must reset the timer rather than accumulate.
        assert "fallen_person" not in kinds(run(analytics, frames))

    def test_crouching_briefly_is_not_a_fall(self):
        analytics = make_analytics()
        frames = [[person(1, 5.0, 5.0)] for _ in range(4)]
        frames += [[self.horizontal(1)] for _ in range(2)]   # 1 s only
        frames += [[person(1, 5.0, 5.0)] for _ in range(4)]
        assert "fallen_person" not in kinds(run(analytics, frames))


# ── Abandoned object ──────────────────────────────────────────────────────

class TestAbandonedObject:
    @staticmethod
    def bag(track_id: int, x_m: float, y_m: float) -> Detection:
        cx, cy = x_m * PIXELS_PER_METRE, y_m * PIXELS_PER_METRE
        return Detection(
            track_id=track_id,
            cls_name="backpack",
            bbox=(cx - 15, cy - 30, cx + 15, cy),
            confidence=0.7,
        )

    def test_stationary_bag_alone_is_abandoned(self):
        analytics = make_analytics()
        frames = [[self.bag(9, 5.0, 5.0)] for _ in range(40)]
        events = run(analytics, frames)
        assert kinds(events).count("abandoned_object") == 1

    def test_bag_with_its_owner_beside_it_is_not_abandoned(self):
        analytics = make_analytics()
        frames = [
            [self.bag(9, 5.0, 5.0), person(1, 5.5, 5.0)] for _ in range(40)
        ]
        assert "abandoned_object" not in kinds(run(analytics, frames))

    def test_a_moving_bag_is_not_abandoned(self):
        analytics = make_analytics()
        frames = [[self.bag(9, 1.0 + 0.3 * i, 5.0)] for i in range(40)]
        assert "abandoned_object" not in kinds(run(analytics, frames))


# ── Crowd density and the stampede precursor ──────────────────────────────

class TestCrowd:
    @staticmethod
    def standing_crowd(count: int, *, jitter=0.0, frame=0) -> list[Detection]:
        return [
            person(i, (i % 6) * 1.0 + jitter * frame, (i // 6) * 1.0)
            for i in range(count)
        ]

    def test_density_is_head_count_over_area(self):
        analytics = make_analytics(area=10.0)
        metrics, _ = analytics.update(self.standing_crowd(20), now=1000.0)
        assert metrics.head_count == 20
        assert metrics.density == pytest.approx(2.0)

    def test_uncalibrated_camera_reports_zero_density_and_no_crowd_rules(self):
        """An uncalibrated camera must go quiet, not guess.

        This is the failure the CalibrationAgent looks for: people counted at
        exactly zero density means the homography is missing, and every crowd
        rule for the zone is inert.
        """
        analytics = make_analytics(calibrated=False, area=10.0)
        events = run(analytics, [self.standing_crowd(30) for _ in range(30)])
        metrics, _ = analytics.update(self.standing_crowd(30), now=2000.0)
        assert metrics.density == 0.0
        assert "crowd_density" not in kinds(events)
        assert "stampede_precursor" not in kinds(events)

    def test_dense_and_stalled_and_rising_gives_a_precursor(self):
        analytics = make_analytics(area=10.0)
        # Ramp the crowd up so density is measurably rising, and keep everyone
        # essentially stationary so mean speed stays under the stall threshold.
        frames = [self.standing_crowd(16 + i) for i in range(30)]
        events = run(analytics, frames)
        assert "stampede_precursor" in kinds(events)

    def test_dense_but_moving_is_not_a_precursor(self):
        """A dense crowd that is still moving is a busy concourse."""
        analytics = make_analytics(area=10.0)
        frames = [
            [person(i, (i % 6) * 1.0, (i // 6) * 1.0 + 0.6 * f) for i in range(30)]
            for f in range(30)
        ]
        events = run(analytics, frames)
        assert "stampede_precursor" not in kinds(events)

    def test_precursor_is_rate_limited(self):
        analytics = make_analytics(area=10.0)
        frames = [self.standing_crowd(16 + min(i, 20)) for i in range(60)]
        events = run(analytics, frames)
        # 30 s of simulated time at a 10 s rate limit → at most 4.
        assert 1 <= kinds(events).count("stampede_precursor") <= 4


# ── Counter-flow ──────────────────────────────────────────────────────────

class TestCounterFlow:
    @staticmethod
    def frames(*, counter_walker: bool, steps=40, speed=0.5):
        """A coherent crowd walking +y, optionally with one walking -y."""
        out = []
        for f in range(steps):
            people = [person(i, i * 1.2, 2.0 + speed * f) for i in range(6)]
            if counter_walker:
                people.append(person(99, 8.0, 20.0 - speed * f))
            out.append(people)
        return out

    def test_someone_walking_against_the_crowd_is_flagged_once(self):
        analytics = make_analytics()
        events = run(analytics, self.frames(counter_walker=True))
        counter = [e for e in events if e.kind == "counter_flow"]
        assert len(counter) == 1
        assert counter[0].track_id == 99
        assert counter[0].payload["crowd_size"] >= 5

    def test_a_crowd_all_going_the_same_way_raises_nothing(self):
        analytics = make_analytics()
        events = run(analytics, self.frames(counter_walker=False))
        assert "counter_flow" not in kinds(events)

    def test_no_flow_means_no_counter_flow(self):
        """With everyone milling about there is no direction to run against."""
        analytics = make_analytics()
        frames = []
        for f in range(40):
            # Each person walks a different way — coherence stays near zero.
            offsets = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1)]
            frames.append([
                person(i, 8.0 + dx * 0.4 * f, 8.0 + dy * 0.4 * f)
                for i, (dx, dy) in enumerate(offsets)
            ])
        assert "counter_flow" not in kinds(run(analytics, frames))

    def test_too_few_people_is_not_a_crowd(self):
        analytics = make_analytics()
        frames = [
            [person(0, 0.0, 2.0 + 0.5 * f), person(99, 8.0, 20.0 - 0.5 * f)]
            for f in range(40)
        ]
        assert "counter_flow" not in kinds(run(analytics, frames))

    def test_standing_still_against_the_flow_is_not_counter_flow(self):
        analytics = make_analytics()
        frames = []
        for f in range(40):
            people = [person(i, i * 1.2, 2.0 + 0.5 * f) for i in range(6)]
            people.append(person(99, 8.0, 9.0))   # stationary
            frames.append(people)
        assert "counter_flow" not in kinds(run(analytics, frames))


# ── Flow anomaly ──────────────────────────────────────────────────────────

class TestFlowAnomaly:
    def test_a_sudden_stall_against_the_zones_own_baseline_fires(self):
        analytics = make_analytics()
        frames = []
        # 40 s of steady walking establishes the baseline.
        for f in range(80):
            frames.append([person(i, i * 1.2, 2.0 + 0.5 * f) for i in range(8)])
        # Then everyone stops dead.
        held = 2.0 + 0.5 * 79
        for _ in range(20):
            frames.append([person(i, i * 1.2, held) for i in range(8)])

        events = run(analytics, frames)
        anomalies = [e for e in events if e.kind == "flow_anomaly"]
        assert anomalies, "a crowd stopping dead should raise flow_anomaly"
        assert "speed collapse" in anomalies[0].payload["reason"]
        assert anomalies[0].payload["baseline_speed"] > 0

    def test_steady_walking_never_fires(self):
        analytics = make_analytics()
        frames = [
            [person(i, i * 1.2, 2.0 + 0.5 * f) for i in range(8)]
            for f in range(120)
        ]
        assert "flow_anomaly" not in kinds(run(analytics, frames))

    def test_a_slow_zone_is_not_an_anomaly(self):
        """Relative, not absolute: a slow corridor is healthy at its own pace."""
        analytics = make_analytics()
        frames = [
            [person(i, i * 1.2, 2.0 + 0.08 * f) for i in range(8)]
            for f in range(120)
        ]
        assert "flow_anomaly" not in kinds(run(analytics, frames))

    def test_too_few_people_is_not_evaluated(self):
        analytics = make_analytics()
        frames = [[person(0, 0.0, 2.0 + 0.5 * f)] for f in range(80)]
        frames += [[person(0, 0.0, 41.5)] for _ in range(20)]
        assert "flow_anomaly" not in kinds(run(analytics, frames))


# ── Track lifecycle ───────────────────────────────────────────────────────

class TestTrackLifecycle:
    def test_tracks_expire_after_the_occlusion_grace(self):
        analytics = make_analytics()
        run(analytics, [[person(1, 5.0, 5.0)] for _ in range(4)])
        assert 1 in analytics.tracks

        # Nothing detected for well past the 3 s grace period.
        run(analytics, [[] for _ in range(12)], start=1010.0)
        assert 1 not in analytics.tracks

    def test_a_brief_occlusion_does_not_reset_the_dwell_timer(self):
        """Losing a track for two frames must not re-arm loitering."""
        analytics = make_analytics()
        # 30 frames at dt=0.5 spans 14.5 s, comfortably past the 10 s dwell.
        frames = [[person(1, 5.0, 5.0)] for _ in range(30)]
        frames[8] = []
        frames[9] = []   # 1.0 s gap, inside the 3 s occlusion grace
        events = run(analytics, frames)
        assert kinds(events).count("loitering") == 1

    def test_flow_counters_reset_each_reporting_interval(self):
        wire = [{"id": "TW-1", "name": "Entry", "p1": [0, 500], "p2": [1000, 500]}]
        analytics = CameraAnalytics(
            "CAM-TEST", 1, 100.0, CALIBRATED, config(), tripwires=wire
        )
        analytics.update([person(1, 2.0, 4.0)], now=1000.0)
        metrics, _ = analytics.update([person(1, 2.0, 6.0)], now=1000.5)
        assert metrics.flow_in + metrics.flow_out == 1

        # Counters are per-interval, so the next read starts from zero.
        metrics, _ = analytics.update([person(1, 2.0, 6.2)], now=1001.0)
        assert metrics.flow_in + metrics.flow_out == 0
