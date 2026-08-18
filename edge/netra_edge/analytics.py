"""Crowd analytics and the rule engine.

Takes tracked detections frame by frame and turns them into two things:

  metrics — per-zone head count, density, flow and mean speed, ~1 Hz
  events  — discrete detections worth an operator's attention

Every rule here is stateful across frames. The design rule of thumb: a single
frame never raises an event. Detectors flicker, boxes wobble, and a person
half-occluded by a pillar disappears for three frames. Each rule therefore
requires a condition to persist over time before it fires, and each fires at
most once per track until the condition clears.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np

from netra_edge.geometry import (
    Homography,
    bearing_degrees,
    foot_point,
    point_in_polygon,
    segment_side,
)


@dataclass
class Detection:
    track_id: int
    cls_name: str
    bbox: tuple[float, float, float, float]
    confidence: float


@dataclass
class Event:
    kind: str
    severity: str
    confidence: float | None = None
    track_id: int | None = None
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class TrackState:
    """Per-track history, in ground-plane metres."""

    track_id: int
    cls_name: str
    first_seen: float
    last_seen: float
    # (timestamp, ground_x, ground_y) samples, newest last.
    history: deque = field(default_factory=lambda: deque(maxlen=150))
    # Which side of each tripwire this track was last on.
    wire_side: dict[str, float] = field(default_factory=dict)
    # Rules already fired for this track, so we don't spam duplicates.
    fired: set[str] = field(default_factory=set)
    # Set when a person box first reads as horizontal.
    fallen_since: float | None = None
    # For objects: when it stopped moving.
    static_since: float | None = None
    # Set when this track first started moving against the dominant flow.
    counter_since: float | None = None

    @property
    def dwell(self) -> float:
        return self.last_seen - self.first_seen

    def position(self) -> tuple[float, float] | None:
        if not self.history:
            return None
        _t, x, y = self.history[-1]
        return (x, y)

    def speed(self, window: float = 2.0) -> float | None:
        """Mean speed over the trailing window, m/s."""
        if len(self.history) < 2:
            return None

        now = self.history[-1][0]
        samples = [s for s in self.history if now - s[0] <= window]
        if len(samples) < 2:
            return None

        elapsed = samples[-1][0] - samples[0][0]
        if elapsed < 1e-3:
            return None

        distance = 0.0
        for (t0, x0, y0), (t1, x1, y1) in zip(samples, list(samples)[1:]):
            distance += float(np.hypot(x1 - x0, y1 - y0))
        return distance / elapsed

    def displacement(self, window: float = 5.0) -> tuple[float, float] | None:
        if len(self.history) < 2:
            return None
        now = self.history[-1][0]
        samples = [s for s in self.history if now - s[0] <= window]
        if len(samples) < 2:
            return None
        return (samples[-1][1] - samples[0][1], samples[-1][2] - samples[0][2])

    def heading(self, window: float = 5.0) -> tuple[float, float] | None:
        """Unit direction of travel over the window, or None if barely moved.

        Normalising before averaging is what makes the crowd's direction
        independent of how fast individuals walk — otherwise one person
        running dominates the mean vector of twenty people strolling.
        """
        displacement = self.displacement(window)
        if displacement is None:
            return None
        dx, dy = displacement
        magnitude = float(np.hypot(dx, dy))
        # Below ~30 cm of net travel the direction is tracker jitter, not a
        # heading, and normalising it would amplify pure noise to unit length.
        if magnitude < 0.3:
            return None
        return (dx / magnitude, dy / magnitude)

    def wander_radius(self, window: float) -> float | None:
        """Max distance from the mean position over the window, metres.

        Small radius over a long dwell is the loitering signature — it
        separates someone standing around from someone walking through slowly.
        """
        if not self.history:
            return None
        now = self.history[-1][0]
        pts = np.array([(x, y) for t, x, y in self.history if now - t <= window])
        if len(pts) < 2:
            return None
        centre = pts.mean(axis=0)
        return float(np.max(np.linalg.norm(pts - centre, axis=1)))


@dataclass
class ZoneMetrics:
    zone_id: int
    head_count: int
    density: float
    flow_in: int
    flow_out: int
    mean_speed: float | None
    flow_bearing: int | None


PERSON = "person"
OBJECT_CLASSES = {"backpack", "handbag", "suitcase"}


class CameraAnalytics:
    """Rule engine for one camera."""

    def __init__(
        self,
        camera_id: str,
        zone_id: int,
        zone_area_sqm: float,
        homography: Homography,
        cfg: dict,
        tripwires: list[dict] | None = None,
        restricted: list[dict] | None = None,
    ) -> None:
        self.camera_id = camera_id
        self.zone_id = zone_id
        self.zone_area_sqm = max(zone_area_sqm, 1e-3)
        self.h = homography
        self.cfg = cfg
        self.tripwires = tripwires or []
        self.restricted = restricted or []

        self.tracks: dict[int, TrackState] = {}
        self._flow_in = 0
        self._flow_out = 0
        # (timestamp, density) trend samples for the stampede rule.
        self._density_trend: deque = deque(maxlen=120)
        self._last_stampede_alarm = 0.0

        # Dominant crowd direction (unit vector) and how tightly the crowd
        # agrees on it, recomputed every frame by _flow_field().
        self._flow_unit: tuple[float, float] | None = None
        self._coherence = 0.0
        # (timestamp, mean_speed, coherence) baseline samples for flow_anomaly.
        self._flow_baseline: deque = deque(maxlen=600)
        self._anomaly_since: float | None = None
        self._last_anomaly_alarm = 0.0

        # Metrics are only trustworthy with a real calibration.
        self.calibrated = not homography.is_identity

    @property
    def coherence(self) -> float:
        """How tightly the tracked crowd agrees on a direction, 0..1.

        Exposed because it is the most useful signal that needs no calibration:
        an orderly column breaking up into a mill shows here without anyone
        knowing the size of the room. `analyze.py` leans on it for exactly
        that reason.
        """
        return self._coherence

    # ── Main entry point ───────────────────────────────────────

    def update(
        self, detections: Iterable[Detection], now: float | None = None
    ) -> tuple[ZoneMetrics, list[Event]]:
        now = now or time.time()
        events: list[Event] = []
        seen: set[int] = set()

        people: list[TrackState] = []
        objects: list[tuple[TrackState, Detection]] = []

        for det in detections:
            seen.add(det.track_id)
            state = self._touch(det, now)

            if det.cls_name == PERSON:
                people.append(state)
                events.extend(self._check_tripwires(state, det, now))
                events.extend(self._check_restricted(state, det, now))
                events.extend(self._check_loitering(state, now))
                events.extend(self._check_fallen(state, det, now))
            elif det.cls_name in OBJECT_CLASSES:
                objects.append((state, det))

        # Objects are deliberately evaluated in a second pass, after every
        # person in the frame has been collected. _check_abandoned asks "is
        # anyone standing near this bag", and answering that from a
        # half-built list makes the verdict depend on the order the detector
        # happened to emit its boxes — a bag listed before its owner reads as
        # abandoned with the owner standing right beside it.
        for state, det in objects:
            events.extend(self._check_abandoned(state, det, now, people))

        self._expire(seen, now)

        metrics = self._metrics(people, now)
        events.extend(self._check_crowd(metrics, now))
        # Both of these read the flow field _metrics just computed, so they
        # have to run after it, not alongside the per-detection rules above.
        events.extend(self._check_counter_flow(people, now))
        events.extend(self._check_flow_anomaly(metrics, now))

        return metrics, events

    # ── Track bookkeeping ──────────────────────────────────────

    def _touch(self, det: Detection, now: float) -> TrackState:
        state = self.tracks.get(det.track_id)
        if state is None:
            state = TrackState(
                track_id=det.track_id,
                cls_name=det.cls_name,
                first_seen=now,
                last_seen=now,
            )
            self.tracks[det.track_id] = state

        state.last_seen = now
        gx, gy = self.h.project_point(*foot_point(det.bbox))
        if not (np.isnan(gx) or np.isnan(gy)):
            state.history.append((now, gx, gy))
        return state

    def _expire(self, seen: set[int], now: float) -> None:
        # Keep a track briefly after it disappears so a short occlusion
        # doesn't reset its dwell timer and re-fire loitering.
        grace = 3.0
        for tid in [
            t for t, s in self.tracks.items()
            if t not in seen and now - s.last_seen > grace
        ]:
            del self.tracks[tid]

    # ── Metrics ────────────────────────────────────────────────

    def _flow_field(self, people: list[TrackState]) -> None:
        """Recompute the dominant crowd direction and its coherence.

        Coherence is the magnitude of the mean *unit* heading, in [0, 1]: 1.0
        is everybody walking the same way, 0.0 is a scattered mill. It is the
        signal that separates a corridor from a concourse, and both the
        counter-flow and flow-anomaly rules are gated on it — calling someone
        a counter-flow when there is no flow to run counter to is meaningless.
        """
        window = self.cfg.get("flow_window", 5.0)
        headings = [h for h in (p.heading(window) for p in people) if h is not None]

        if not headings:
            self._flow_unit, self._coherence = None, 0.0
            return

        mx = float(np.mean([h[0] for h in headings]))
        my = float(np.mean([h[1] for h in headings]))
        coherence = float(np.hypot(mx, my))

        self._coherence = coherence
        self._flow_unit = (mx / coherence, my / coherence) if coherence > 1e-6 else None

    def _metrics(self, people: list[TrackState], now: float) -> ZoneMetrics:
        head_count = len(people)
        density = head_count / self.zone_area_sqm if self.calibrated else 0.0

        speeds = [s for s in (p.speed() for p in people) if s is not None]
        mean_speed = float(np.mean(speeds)) if speeds else None

        # Net displacement of the crowd gives the dominant flow direction.
        self._flow_field(people)
        vectors = [d for d in (p.displacement() for p in people) if d is not None]
        bearing = None
        if vectors:
            dx = float(np.mean([v[0] for v in vectors]))
            dy = float(np.mean([v[1] for v in vectors]))
            if np.hypot(dx, dy) > 0.5:  # ignore milling-about noise
                bearing = bearing_degrees(dx, dy)

        self._density_trend.append((now, density))
        if mean_speed is not None:
            self._flow_baseline.append((now, mean_speed, self._coherence))

        metrics = ZoneMetrics(
            zone_id=self.zone_id,
            head_count=head_count,
            density=round(density, 3),
            flow_in=self._flow_in,
            flow_out=self._flow_out,
            mean_speed=round(mean_speed, 2) if mean_speed is not None else None,
            flow_bearing=bearing,
        )
        # Flow counters are per-reporting-interval, so reset after reading.
        self._flow_in = self._flow_out = 0
        return metrics

    # ── Rules ──────────────────────────────────────────────────

    def _check_crowd(self, m: ZoneMetrics, now: float) -> list[Event]:
        """Density thresholds and the stampede precursor.

        The precursor is the combination that matters: a dense crowd that is
        still moving is a busy concourse, and a stationary sparse crowd is a
        queue. Dense *and* stalled *and* still getting denser is the state
        that precedes a crush.
        """
        if not self.calibrated:
            return []

        events: list[Event] = []
        sc = self.cfg["stampede"]

        base = {
            "camera_id": self.camera_id,
            "head_count": m.head_count,
            "density": m.density,
            "mean_speed": m.mean_speed,
        }

        dense = m.density >= sc["density_threshold"]
        stalled = m.mean_speed is not None and m.mean_speed < sc["speed_stall_mps"]
        enough = m.head_count >= sc["min_head_count"]
        rising = self._density_rising(now, sc["trend_window_s"])

        if dense and stalled and enough and rising:
            # Rate-limit: the incident engine coalesces, but there's no point
            # publishing this every frame either.
            if now - self._last_stampede_alarm > 10.0:
                self._last_stampede_alarm = now
                events.append(
                    Event(
                        kind="stampede_precursor",
                        severity="critical",
                        confidence=0.9,
                        payload={**base, "trend": "rising"},
                    )
                )
        elif dense:
            events.append(
                Event(kind="crowd_density", severity="medium", payload=base)
            )

        return events

    def _density_rising(self, now: float, window: float) -> bool:
        samples = [(t, d) for t, d in self._density_trend if now - t <= window]
        if len(samples) < 5:
            return False

        t = np.array([s[0] for s in samples])
        d = np.array([s[1] for s in samples])
        # Least-squares slope in persons/m² per second.
        slope = float(np.polyfit(t - t[0], d, 1)[0])
        return slope > 0.01

    def _check_counter_flow(
        self, people: list[TrackState], now: float
    ) -> list[Event]:
        """People walking against an established crowd flow.

        In a crush, counter-flow is the mechanism as much as the symptom:
        someone pushing back upstream against a dense moving column is what
        turns smooth movement into turbulence. It only means anything when
        there is a real flow to oppose, so the rule needs a crowd that is both
        big enough and coherent enough before it will look at any individual.
        """
        cfg = self.cfg.get("counter_flow")
        if cfg is None or self._flow_unit is None:
            return []

        if len(people) < cfg["min_crowd_tracks"]:
            return []
        if self._coherence < cfg["min_coherence"]:
            return []

        window = self.cfg.get("flow_window", 5.0)
        # cos of the opposition angle: -1 is dead against the flow, +1 with it.
        cos_limit = float(np.cos(np.radians(cfg["angle_threshold_deg"])))
        events: list[Event] = []

        for person in people:
            heading = person.heading(window)
            speed = person.speed(window)

            against = (
                heading is not None
                and speed is not None
                and speed >= cfg["min_speed_mps"]
                and (heading[0] * self._flow_unit[0]
                     + heading[1] * self._flow_unit[1]) <= cos_limit
            )

            if not against:
                person.counter_since = None
                person.fired.discard("counter_flow")
                continue

            if person.counter_since is None:
                person.counter_since = now
                continue
            if now - person.counter_since < cfg["confirm_seconds"]:
                continue
            if "counter_flow" in person.fired:
                continue

            person.fired.add("counter_flow")
            events.append(
                Event(
                    kind="counter_flow",
                    severity="medium",
                    track_id=person.track_id,
                    confidence=round(self._coherence, 3),
                    payload={
                        "camera_id": self.camera_id,
                        "crowd_bearing": bearing_degrees(*self._flow_unit),
                        "track_bearing": bearing_degrees(*heading),
                        "coherence": round(self._coherence, 3),
                        "against_for_s": round(now - person.counter_since, 1),
                        "crowd_size": len(people),
                    },
                )
            )

        return events

    def _check_flow_anomaly(self, m: ZoneMetrics, now: float) -> list[Event]:
        """The zone's own flow departing from its own recent normal.

        Deliberately relative rather than absolute: a temple corridor at 0.4
        m/s and a metro concourse at 1.4 m/s are both healthy, and no fixed
        threshold describes them both. What matters is that a zone which has
        been behaving one way suddenly stops — either the crowd slows sharply
        against its own baseline, or an orderly column breaks up into a mill.
        Both are upstream of a blockage or an obstruction, and both show up
        before density does.
        """
        cfg = self.cfg.get("flow_anomaly")
        if cfg is None or m.mean_speed is None:
            return []
        if m.head_count < cfg["min_head_count"]:
            self._anomaly_since = None
            return []

        # Baseline excludes the confirmation window, so a genuinely sustained
        # anomaly cannot slowly drag its own reference down and clear itself.
        window = cfg["baseline_window_s"]
        settle = cfg["confirm_seconds"]
        samples = [
            s for s in self._flow_baseline
            if settle < now - s[0] <= window
        ]
        if len(samples) < cfg["min_baseline_samples"]:
            return []

        base_speed = float(np.median([s[1] for s in samples]))
        base_coherence = float(np.median([s[2] for s in samples]))

        stalling = (
            base_speed > 1e-3
            and m.mean_speed <= base_speed * cfg["speed_drop_ratio"]
        )
        scattering = (
            base_coherence >= cfg["min_baseline_coherence"]
            and self._coherence <= base_coherence - cfg["coherence_drop"]
        )

        if not (stalling or scattering):
            self._anomaly_since = None
            return []

        if self._anomaly_since is None:
            self._anomaly_since = now
            return []
        if now - self._anomaly_since < settle:
            return []
        if now - self._last_anomaly_alarm < cfg["holdoff_s"]:
            return []

        self._last_anomaly_alarm = now
        reasons = []
        if stalling:
            reasons.append("speed collapse")
        if scattering:
            reasons.append("loss of directional coherence")

        return [
            Event(
                kind="flow_anomaly",
                severity="medium",
                confidence=0.75,
                payload={
                    "camera_id": self.camera_id,
                    "reason": " and ".join(reasons),
                    "head_count": m.head_count,
                    "mean_speed": m.mean_speed,
                    "baseline_speed": round(base_speed, 2),
                    "coherence": round(self._coherence, 3),
                    "baseline_coherence": round(base_coherence, 3),
                    "sustained_s": round(now - self._anomaly_since, 1),
                },
            )
        ]

    def _check_tripwires(
        self, state: TrackState, det: Detection, now: float
    ) -> list[Event]:
        events: list[Event] = []
        cx, cy = foot_point(det.bbox)

        for wire in self.tripwires:
            wid = wire["id"]
            p1, p2 = tuple(wire["p1"]), tuple(wire["p2"])
            side = segment_side(cx, cy, p1, p2)
            previous = state.wire_side.get(wid)
            state.wire_side[wid] = side

            if previous is None or previous == 0:
                continue
            if (previous > 0) == (side > 0):
                continue

            # Sign flipped: the track crossed the line.
            positive = side > 0
            if positive:
                self._flow_in += 1
            else:
                self._flow_out += 1

            events.append(
                Event(
                    kind="line_crossing",
                    severity="info",
                    track_id=state.track_id,
                    confidence=det.confidence,
                    payload={
                        "camera_id": self.camera_id,
                        "tripwire_id": wid,
                        "tripwire_name": wire.get("name", wid),
                        "direction": "in" if positive else "out",
                    },
                )
            )
        return events

    def _check_restricted(
        self, state: TrackState, det: Detection, now: float
    ) -> list[Event]:
        events: list[Event] = []
        cx, cy = foot_point(det.bbox)

        for zone in self.restricted:
            zid = zone["id"]
            key = f"intrusion:{zid}"
            inside = point_in_polygon(cx, cy, zone["polygon"])

            if inside and key not in state.fired:
                state.fired.add(key)
                events.append(
                    Event(
                        kind="zone_intrusion",
                        severity="high",
                        track_id=state.track_id,
                        confidence=det.confidence,
                        payload={
                            "camera_id": self.camera_id,
                            "restricted_id": zid,
                            "restricted_name": zone.get("name", zid),
                        },
                    )
                )
            elif not inside:
                state.fired.discard(key)

        return events

    def _check_loitering(self, state: TrackState, now: float) -> list[Event]:
        cfg = self.cfg["loitering"]
        if "loitering" in state.fired:
            return []
        if state.dwell < cfg["dwell_seconds"]:
            return []

        radius = state.wander_radius(cfg["dwell_seconds"])
        if radius is None or radius > cfg["radius_m"]:
            return []

        state.fired.add("loitering")
        return [
            Event(
                kind="loitering",
                severity="low",
                track_id=state.track_id,
                payload={
                    "camera_id": self.camera_id,
                    "dwell_s": round(state.dwell, 1),
                    "radius_m": round(radius, 2),
                },
            )
        ]

    def _check_fallen(
        self, state: TrackState, det: Detection, now: float
    ) -> list[Event]:
        """A person box that turns horizontal and stays that way.

        Requires the aspect ratio to hold for a few seconds — people bend
        over, sit down and crouch constantly, and a single frame of a wide
        box is far more often someone tying a shoelace than a medical event.
        """
        cfg = self.cfg["fallen_person"]
        x1, y1, x2, y2 = det.bbox
        height = max(y2 - y1, 1e-6)
        horizontal = (x2 - x1) / height >= cfg["aspect_ratio"]

        if not horizontal:
            state.fallen_since = None
            state.fired.discard("fallen")
            return []

        if state.fallen_since is None:
            state.fallen_since = now
            return []

        if now - state.fallen_since < cfg["confirm_seconds"]:
            return []
        if "fallen" in state.fired:
            return []

        state.fired.add("fallen")
        return [
            Event(
                kind="fallen_person",
                severity="high",
                track_id=state.track_id,
                confidence=det.confidence,
                payload={
                    "camera_id": self.camera_id,
                    "down_for_s": round(now - state.fallen_since, 1),
                },
            )
        ]

    def _check_abandoned(
        self,
        state: TrackState,
        det: Detection,
        now: float,
        people: list[TrackState],
    ) -> list[Event]:
        """A bag that stops moving and has no person near it."""
        cfg = self.cfg["abandoned_object"]

        speed = state.speed(window=3.0)
        if speed is None:
            return []

        if speed > 0.15:
            state.static_since = None
            state.fired.discard("abandoned")
            return []

        if state.static_since is None:
            state.static_since = now
            return []

        if now - state.static_since < cfg["dwell_seconds"]:
            return []
        if "abandoned" in state.fired:
            return []

        position = state.position()
        if position is None:
            return []

        nearest = self._nearest_person_distance(position, people)
        if nearest is not None and nearest < cfg["min_person_distance_m"]:
            # Someone is standing with it — not abandoned, just put down.
            return []

        state.fired.add("abandoned")
        return [
            Event(
                kind="abandoned_object",
                severity="high",
                track_id=state.track_id,
                confidence=det.confidence,
                payload={
                    "camera_id": self.camera_id,
                    "object_class": det.cls_name,
                    "dwell_s": round(now - state.static_since, 1),
                    "nearest_person_m": round(nearest, 2)
                    if nearest is not None
                    else None,
                },
            )
        ]

    @staticmethod
    def _nearest_person_distance(
        position: tuple[float, float], people: list[TrackState]
    ) -> float | None:
        distances = []
        for person in people:
            p = person.position()
            if p is None:
                continue
            distances.append(float(np.hypot(p[0] - position[0], p[1] - position[1])))
        return min(distances) if distances else None
