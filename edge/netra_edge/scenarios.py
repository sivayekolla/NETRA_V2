"""Ground-truth scenarios for validating the stampede verdict.

    python -m netra_edge.scenarios          # print the score sheet

Five synthetic crowds with known answers, fed straight into the real rule
engine and the real `_decide()`. No footage, no detector, no YOLO.

Why bother when there is a video analyser
─────────────────────────────────────────
Because "does it predict correctly" and "does YOLO see people" are different
questions, and mixing them makes both unanswerable. A clip that returns the
wrong verdict might have wrong rules, or might just have a detector that lost
half the crowd. Here the detections are exact, so a wrong verdict can only be
the rules or the decision logic.

What this does NOT test: detection and tracking. That still needs real footage.

The pair that matters
─────────────────────
V1 and V2 are near-identical crowds — same area, same head count, same rising
occupancy — differing only in whether motion stops. If the engine separates
them, the precursor logic is real. If it calls both a precursor it is a density
alarm with extra steps, and if it calls neither it is inert. Every other
scenario is a boundary check around that pair.

Track ids are never reused and nobody teleports. An earlier version of
tools/simulate.py wrapped walkers with `y % height`, which moves a track across
the zone in one frame; the engine correctly read that as motion against the
crowd and raised counter_flow on half the pedestrians. The bug was in the
scenario, not the rules, but a fixture that produces the right answer for the
wrong reason is worse than no fixture.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Callable, Iterator

import numpy as np

from netra_edge.analytics import CameraAnalytics, Detection
from netra_edge.analyze import (
    VERDICT_CLEAR,
    VERDICT_ELEVATED,
    VERDICT_INCONCLUSIVE,
    VERDICT_PRECURSOR,
    load_analytics_config,
    run_engine,
)
from netra_edge.geometry import Homography

# The synthetic frame. Square keeps the metres-per-pixel scale isotropic, so
# the approximate homography below is exact for these fixtures rather than an
# overhead assumption.
FRAME = 1000.0
DT = 0.5   # simulated seconds per engine update


def scale_for(area_sqm: float) -> tuple[float, Homography]:
    """Metres per pixel such that the frame covers `area_sqm`."""
    metres_per_px = float(np.sqrt(area_sqm / (FRAME * FRAME)))
    return metres_per_px, Homography.from_list(
        [metres_per_px, 0, 0, 0, metres_per_px, 0, 0, 0, 1.0]
    )


@dataclass
class Walker:
    tid: int
    x: float          # metres
    y: float          # metres
    vy: float         # metres/second
    vx: float = 0.0


@dataclass
class Scenario:
    key: str
    title: str
    area_sqm: float | None
    expect: str
    duration: float
    tests: str
    build: Callable[["Scenario"], Iterator[tuple[float, list[Detection]]]] = field(
        repr=False, default=None  # type: ignore[assignment]
    )

    @property
    def mode(self) -> str:
        return "approximate" if self.area_sqm else "uncalibrated"

    def extent(self) -> float:
        """Frame side length in metres."""
        return float(np.sqrt(self.area_sqm)) if self.area_sqm else FRAME


def person(tid: int, x_m: float, y_m: float, metres_per_px: float) -> Detection:
    """A standing person at (x, y) metres, as a pixel-space box.

    Width and height are physical (0.45 m by 1.7 m) converted through the same
    scale, so the fallen-person aspect rule sees a plausible upright figure
    rather than whatever the pixel arithmetic happens to produce.
    """
    cx = x_m / metres_per_px
    feet = y_m / metres_per_px
    half = (0.45 / metres_per_px) / 2
    height = 1.7 / metres_per_px
    return Detection(tid, "person", (cx - half, feet - height, cx + half, feet), 0.92)


class Crowd:
    """Spawns, moves and retires walkers. Ids are never reused."""

    def __init__(self, metres_per_px: float, extent: float, base_id: int = 1000):
        self.mpp = metres_per_px
        self.extent = extent
        self._next = base_id
        self.walkers: list[Walker] = []

    def spawn(self, x: float, y: float, vy: float, vx: float = 0.0) -> Walker:
        walker = Walker(self._next, x, y, vy, vx)
        self._next += 1
        self.walkers.append(walker)
        return walker

    def step(self, dt: float, speed_scale: float = 1.0, *, pile_at: float | None = None):
        for w in self.walkers:
            w.y += w.vy * speed_scale * dt
            w.x += w.vx * speed_scale * dt
            # A bottleneck: people arriving at the constriction stop there and
            # stack up rather than leaving frame, which is what makes density
            # rise while tracks stay alive.
            if pile_at is not None and w.y > pile_at:
                w.y = pile_at
        self.walkers = [w for w in self.walkers if -0.5 <= w.y <= self.extent + 0.5]

    @property
    def count(self) -> int:
        return len(self.walkers)

    def detections(self) -> list[Detection]:
        return [person(w.tid, w.x, w.y, self.mpp) for w in self.walkers]


def _lattice_x(index: int, extent: float, columns: int) -> float:
    margin = extent * 0.06
    span = extent - 2 * margin
    return margin + span * ((index % columns) / max(columns - 1, 1))


# ── V1 · true positive ────────────────────────────────────────────────────

def build_precursor(s: Scenario):
    """Gate throat filling until it jams. Dense AND stalled AND rising.

    68 people in 20 m² is 3.4 p/m², past the 3.0 threshold. Speed decays to
    near zero while occupancy keeps climbing, which is the only combination
    that should fire.
    """
    mpp, _ = scale_for(s.area_sqm)
    extent = s.extent()
    crowd = Crowd(mpp, extent, base_id=1000)
    pile = extent * 0.92
    next_spawn = 0.0
    t = 0.0

    while t < s.duration:
        # Occupancy target climbs the whole way; speed collapses over the
        # second half.
        progress = t / s.duration
        target = int(18 + 52 * progress)
        speed_scale = max(0.02, (1.0 - progress) ** 2)

        while crowd.count < target and t >= next_spawn:
            crowd.spawn(_lattice_x(crowd._next, extent, 9), -0.3, 0.85)
            next_spawn = t + 0.05

        crowd.step(DT, speed_scale, pile_at=pile)
        yield t, crowd.detections()
        t += DT


# ── V2 · hard negative: dense but flowing ─────────────────────────────────

def build_dense_flowing(s: Scenario):
    """The same crowd at the same density, never stopping.

    This is the false positive the precursor rule exists to reject. Identical
    area and comparable head count to V1 — the only difference is that motion
    never stops, so people leave frame and are replaced by new tracks.
    """
    mpp, _ = scale_for(s.area_sqm)
    extent = s.extent()
    crowd = Crowd(mpp, extent, base_id=2000)
    next_spawn = 0.0
    t = 0.0

    while t < s.duration:
        target = int(18 + 50 * min(1.0, t / (s.duration * 0.5)))
        while crowd.count < target and t >= next_spawn:
            crowd.spawn(_lattice_x(crowd._next, extent, 9), -0.3, 0.85)
            next_spawn = t + 0.04

        crowd.step(DT, 1.0)   # no pile-up, no slowdown
        yield t, crowd.detections()
        t += DT


# ── V3 · hard negative: stalled but sparse ────────────────────────────────

def build_sparse_queue(s: Scenario):
    """Twelve people standing in a large hall. Stationary is not a crush."""
    mpp, _ = scale_for(s.area_sqm)
    extent = s.extent()
    crowd = Crowd(mpp, extent, base_id=3000)
    for i in range(12):
        crowd.spawn(extent * (0.3 + 0.15 * (i % 2)), extent * (0.2 + 0.05 * i), 0.0)

    t = 0.0
    while t < s.duration:
        crowd.step(DT, 0.0)
        yield t, crowd.detections()
        t += DT


# ── V4 · scale-free: counter-flow then coherence collapse ─────────────────

def build_counter_flow(s: Scenario):
    """An orderly column, two salmon, then the column breaks into a mill.

    Runs with no scale at all, so the density rules are inert by construction
    and only the scale-free signals can produce the verdict.
    """
    extent = 12.0
    mpp = extent / FRAME
    crowd = Crowd(mpp, extent, base_id=4000)
    next_spawn = 0.0
    scatter_from = s.duration * 0.55
    salmon: list[Walker] = []
    t = 0.0

    while t < s.duration:
        if crowd.count < 20 and t >= next_spawn:
            crowd.spawn(_lattice_x(crowd._next, extent, 6), -0.3, 0.7)
            next_spawn = t + 0.5

        # Two individuals turn and push back upstream.
        if t >= s.duration * 0.3 and len(salmon) < 2:
            salmon.append(crowd.spawn(extent * 0.5, extent * 0.9, -0.7))

        if t >= scatter_from:
            # The column loses its direction: give each walker its own heading
            # so the mean unit vector — and therefore coherence — collapses.
            for i, w in enumerate(crowd.walkers):
                angle = (i * 2.399)   # golden-angle spread, deterministic
                w.vx, w.vy = 0.6 * np.cos(angle), 0.6 * np.sin(angle)

        crowd.step(DT, 1.0)
        yield t, crowd.detections()
        t += DT


# ── V5 · negative control ─────────────────────────────────────────────────

def build_near_empty(s: Scenario):
    """Three people in a large corridor. Must refuse to give a clean bill."""
    mpp, _ = scale_for(s.area_sqm)
    extent = s.extent()
    crowd = Crowd(mpp, extent, base_id=5000)
    for i in range(3):
        crowd.spawn(extent * (0.2 + 0.3 * i), 0.0, 0.6)

    t = 0.0
    while t < s.duration:
        if crowd.count < 3:
            crowd.spawn(extent * 0.5, -0.3, 0.6)
        crowd.step(DT, 1.0)
        yield t, crowd.detections()
        t += DT


SCENARIOS: list[Scenario] = [
    Scenario(
        "V1", "Gate throat jams — dense, stalled, rising",
        area_sqm=20.0, expect=VERDICT_PRECURSOR, duration=90.0,
        tests="the three conditions together; none alone should fire",
        build=build_precursor,
    ),
    Scenario(
        "V2", "Busy concourse — dense but never stops",
        area_sqm=20.0, expect=VERDICT_ELEVATED, duration=90.0,
        tests="the false positive the precursor rule exists to reject",
        build=build_dense_flowing,
    ),
    Scenario(
        "V3", "Ticket hall queue — stalled but sparse",
        area_sqm=120.0, expect=VERDICT_CLEAR, duration=60.0,
        tests="stationary alone is not a crush",
        build=build_sparse_queue,
    ),
    Scenario(
        "V4", "Walkway — counter-flow then the column breaks up",
        area_sqm=None, expect=VERDICT_ELEVATED, duration=90.0,
        tests="the scale-free path, with density rules inert",
        build=build_counter_flow,
    ),
    Scenario(
        "V5", "Night corridor — almost nobody",
        area_sqm=200.0, expect=VERDICT_INCONCLUSIVE, duration=40.0,
        tests="refuses a verdict rather than issuing a clean bill",
        build=build_near_empty,
    ),
]

BY_KEY = {s.key: s for s in SCENARIOS}


def evaluate(scenario: Scenario, config_path=None) -> dict:
    """Run one scenario through the real engine and return its report body."""
    if scenario.area_sqm:
        _, homography = scale_for(scenario.area_sqm)
    else:
        homography = Homography.identity()

    engine = CameraAnalytics(
        camera_id=scenario.key,
        zone_id=0,
        zone_area_sqm=scenario.area_sqm or 100.0,
        homography=homography,
        cfg=load_analytics_config(config_path),
        tripwires=None,
        restricted=None,
    )

    run = run_engine(engine, scenario.build(scenario), mode=scenario.mode)
    verdict, confidence, reasons = run.decide(scenario.mode)

    return {
        "scenario": scenario,
        "verdict": verdict,
        "confidence": confidence,
        "reasons": reasons,
        "peak_count": run.peak_count,
        "peak_density": round(run.peak_density, 3),
        "min_speed": round(min(run.speeds), 3) if run.speeds else None,
        "max_speed": round(max(run.speeds), 3) if run.speeds else None,
        "min_coherence": round(min(run.coherences), 3) if run.coherences else None,
        "max_coherence": round(max(run.coherences), 3) if run.coherences else None,
        "findings": {
            k: sum(1 for f in run.findings if f.kind == k)
            for k in sorted({f.kind for f in run.findings})
        },
        "passed": verdict == scenario.expect,
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    print("=" * 78)
    print("  STAMPEDE VERDICT — GROUND-TRUTH SCORE SHEET")
    print("=" * 78)
    print("  Real rule engine, exact synthetic detections. Detection and")
    print("  tracking are NOT exercised — that still needs real footage.\n")

    results = [evaluate(s) for s in SCENARIOS]

    print(f"  {'':<4}{'EXPECTED':<20}{'GOT':<20}{'':<6}SCENARIO")
    for r in results:
        s = r["scenario"]
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"  {s.key:<4}{s.expect:<20}{r['verdict']:<20}{mark:<6}{s.title}")

    print("\n" + "-" * 78)
    for r in results:
        s = r["scenario"]
        print(f"\n  {s.key} · {s.title}")
        print(f"     tests        {s.tests}")
        print(f"     calibration  {s.mode}"
              + (f" · {s.area_sqm:.0f} m²" if s.area_sqm else ""))
        print(f"     peak         {r['peak_count']} people"
              f" · {r['peak_density']} p/m²"
              f" · speed {r['min_speed']}–{r['max_speed']} m/s"
              f" · coherence {r['min_coherence']}–{r['max_coherence']}")
        print(f"     findings     {r['findings'] or 'none'}")
        print(f"     verdict      {r['verdict']} ({r['confidence']:.2f})")
        for reason in r["reasons"]:
            print(f"        · {reason}")

    failed = [r for r in results if not r["passed"]]
    print("\n" + "=" * 78)
    print(f"  {len(results) - len(failed)}/{len(results)} scenarios matched their"
          f" expected verdict")
    if failed:
        for r in failed:
            print(f"    FAIL {r['scenario'].key}: expected"
                  f" {r['scenario'].expect}, got {r['verdict']}")
    print("=" * 78)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
