"""Offline stampede analysis of a recorded video.

    python -m netra_edge.analyze --video crowd.mp4 --area 400 --json out.json

Runs the *same* detector, tracker and rule engine the live edge node runs —
`Detector`, `CameraAnalytics` and the thresholds in `edge/config/edge.yaml` —
over a file instead of a camera. Nothing here reimplements detection logic, so
a rule that fires on this video fires on site for the same reason.

─────────────────────────────────────────────────────────────────────────────
What this can and cannot tell you
─────────────────────────────────────────────────────────────────────────────

**It detects a stampede PRECURSOR, not a stampede.** The precursor is the
state that precedes a crush: a dense crowd that has stopped moving and is
still getting denser. That is the actionable signal — by the time a crush is
visible, detection is forensics. This tool does not classify "a stampede
occurred"; it reports whether the precursor pattern is present, and when.

**Density in persons/m² needs to know the scene's real-world size.** Head
count comes free from the detector, but p/m² does not: 40 people is a quiet
concourse or a lethal crush depending on whether they occupy 400 m² or 20 m².
A video downloaded from the web carries no scale. So there are three modes,
and the report always says which one ran:

  calibrated    --homography h0..h8 from tools/calibrate.py. Full fidelity.
                Every rule active, density and speed in real units.

  approximate   --area SQM. Assumes the frame covers a flat rectangle of that
                area viewed roughly overhead, giving a single uniform
                metres-per-pixel scale. Density is then an estimate. This is
                wrong for an oblique view — a person at the top of a corridor
                shot occupies far fewer pixels than one at the bottom — so
                treat the numbers as indicative and the verdict as a triage,
                not evidence.

  uncalibrated  neither. Density-based rules (crowd_density,
                stampede_precursor) are INERT and reported as such. What still
                works are the scale-free signals: head count, directional
                coherence, and speed measured against the clip's own
                baseline — which is exactly what flow_anomaly and counter_flow
                are built on. A crowd that stops dead and loses its direction
                is detectable without knowing the room size.

Timestamps come from the video's own frame index and fps, never the wall
clock. Every rule in the engine is time-based — dwell seconds, confirmation
windows, trend slopes — and feeding it processing time would make a 240 s clip
analysed in 12 s look like a 12 s clip.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np

from netra_edge.analytics import CameraAnalytics
from netra_edge.geometry import Homography

log = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parent.parent

# Verdicts, worst first. Also the display order in the console.
VERDICT_PRECURSOR = "precursor_detected"
VERDICT_ELEVATED = "elevated_risk"
VERDICT_CLEAR = "no_precursor"
VERDICT_INCONCLUSIVE = "inconclusive"

# Rules that cannot run without a real-world scale.
DENSITY_RULES = {"crowd_density", "stampede_precursor"}

DEFAULT_ANALYTICS: dict[str, Any] = {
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
        "min_baseline_samples": 15,
        "speed_drop_ratio": 0.40,
        "min_baseline_coherence": 0.45,
        "coherence_drop": 0.35,
        "min_head_count": 8,
        "confirm_seconds": 4.0,
        "holdoff_s": 30.0,
    },
    "loitering": {"dwell_seconds": 120, "radius_m": 3.0},
    "abandoned_object": {"dwell_seconds": 60, "min_person_distance_m": 3.0},
    "fallen_person": {"aspect_ratio": 1.4, "confirm_seconds": 3.0},
}

DEFAULT_DETECTOR: dict[str, Any] = {
    # n rather than s: this runs on CPU for most people, and a missed frame
    # hurts the trend more than a slightly lower mAP does.
    "weights": "yolov8n.pt",
    "conf_threshold": 0.30,
    "iou_threshold": 0.50,
    "stride": 1,
    "classes": {"person": 0, "backpack": 24, "handbag": 26, "suitcase": 28},
}


@dataclass
class Finding:
    kind: str
    severity: str
    at_s: float
    payload: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "severity": self.severity,
            "at_s": round(self.at_s, 2),
            "payload": self.payload,
        }


@dataclass
class EngineRun:
    """What accumulated while the rule engine consumed a stream."""

    findings: list[Finding]
    samples: list[dict[str, Any]]
    peak_count: int
    peak_density: float
    speeds: list[float]
    coherences: list[float]
    analysed: int

    def decide(self, mode: str) -> tuple[str, float, list[str]]:
        return _decide(
            self.findings, self.samples, mode, self.peak_count,
            self.peak_density, self.speeds, self.coherences,
        )


def run_engine(
    engine: CameraAnalytics,
    stream: "Iterable[tuple[float, list[Any]]]",
    *,
    mode: str,
    sample_interval: float = 1.0,
) -> EngineRun:
    """Feed `(video_time, detections)` pairs through the rule engine.

    Separated from video decoding so the same accumulation runs over synthetic
    detections — `netra_edge/scenarios.py` uses this to assert verdicts against
    known ground truth without needing footage, and the detector is then the
    only untested link rather than the whole chain.
    """
    findings: list[Finding] = []
    samples: list[dict[str, Any]] = []
    peak_count = 0
    peak_density = 0.0
    speeds: list[float] = []
    coherences: list[float] = []
    analysed = 0
    last_emit = -1.0

    for t, detections in stream:
        metrics, events = engine.update(detections, now=t)
        analysed += 1

        for event in events:
            if mode == "uncalibrated" and event.kind in DENSITY_RULES:
                continue   # cannot fire without a scale; skip rather than lie
            findings.append(Finding(event.kind, event.severity, t, event.payload))

        peak_count = max(peak_count, metrics.head_count)
        peak_density = max(peak_density, metrics.density)
        if metrics.mean_speed is not None:
            speeds.append(metrics.mean_speed)
        coherences.append(engine.coherence)

        if t - last_emit >= sample_interval:
            last_emit = t
            samples.append(
                {
                    "t": round(t, 2),
                    "head_count": metrics.head_count,
                    "density": metrics.density,
                    "mean_speed": metrics.mean_speed,
                    "coherence": round(engine.coherence, 3),
                }
            )

    return EngineRun(
        findings, samples, peak_count, peak_density, speeds, coherences, analysed
    )


def load_analytics_config(path: Path | None) -> dict[str, Any]:
    """Prefer the shipped thresholds so this agrees with the live node."""
    candidate = path or (REPO / "config" / "edge.yaml")
    try:
        import yaml

        cfg = yaml.safe_load(candidate.read_text(encoding="utf-8"))
        analytics = cfg.get("analytics")
        if analytics:
            log.info("thresholds from %s", candidate)
            return analytics
    except Exception as exc:
        log.warning("could not read %s (%s); using built-in defaults", candidate, exc)
    return DEFAULT_ANALYTICS


def _mode_and_homography(
    width: int,
    height: int,
    area_sqm: float | None,
    homography: list[float] | None,
) -> tuple[str, Homography, float | None]:
    """Decide the calibration mode. Returns (mode, homography, area)."""
    if homography:
        h = Homography.from_list(homography)
        if not h.is_identity:
            # Ground area covered by the frame, from the projected corners.
            corners = np.array(
                [[0, height], [width, height], [width, 0], [0, 0]], dtype=float
            )
            g = h.project(corners)
            if not np.isnan(g).any():
                x, y = g[:, 0], g[:, 1]
                area = float(
                    0.5 * abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1)))
                )
            else:
                area = area_sqm
            return "calibrated", h, area

    if area_sqm and area_sqm > 0:
        # One uniform scale for the whole frame: metres per pixel such that
        # width*height pixels cover area_sqm square metres.
        scale = float(np.sqrt(area_sqm / max(width * height, 1)))
        return (
            "approximate",
            Homography.from_list([scale, 0, 0, 0, scale, 0, 0, 0, 1.0]),
            area_sqm,
        )

    # Identity homography — CameraAnalytics reads this as uncalibrated and
    # zeroes density itself, which is exactly the behaviour we want.
    return "uncalibrated", Homography.identity(), None


def analyze_video(
    video: Path,
    *,
    area_sqm: float | None = None,
    homography: list[float] | None = None,
    config_path: Path | None = None,
    weights: str | None = None,
    sample_every: int = 2,
    max_seconds: float | None = None,
    progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    """Analyse one video file and return a report dict."""
    import cv2

    from netra_edge.detect import Detector

    if not video.exists():
        raise FileNotFoundError(video)

    capture = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        raise RuntimeError(f"cannot open {video} — unsupported container or codec")

    fps = capture.get(cv2.CAP_PROP_FPS) or 0.0
    if not (1.0 <= fps <= 240.0):
        # A malformed or variable-frame-rate file reports 0 or nonsense. 25 is
        # a reasonable assumption and the report says we assumed it, because
        # every time-based threshold depends on this number.
        log.warning("implausible fps %.3f in metadata; assuming 25", fps)
        fps_assumed, fps = True, 25.0
    else:
        fps_assumed = False

    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)) or 1
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 1
    total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    duration = total_frames / fps if total_frames else 0.0

    mode, h, area = _mode_and_homography(width, height, area_sqm, homography)
    analytics_cfg = load_analytics_config(config_path)

    detector_cfg = dict(DEFAULT_DETECTOR)
    if weights:
        detector_cfg["weights"] = weights
    detector = Detector(detector_cfg)

    engine = CameraAnalytics(
        camera_id=video.name,
        zone_id=0,
        # Uncalibrated: the area is unused because density is forced to 0.
        zone_area_sqm=area or 100.0,
        homography=h,
        cfg=analytics_cfg,
        tripwires=None,
        restricted=None,
    )

    sample_every = max(1, int(sample_every))

    def frames() -> Iterable[tuple[float, list[Any]]]:
        """Decode, skip and detect, yielding (video_time, detections).

        grab() then retrieve() rather than read(): skipped frames only need
        demuxing, not decoding, which is most of the saving from --sample-every.
        """
        frame_index = -1
        while True:
            if not capture.grab():
                return
            frame_index += 1

            # Timestamps come from the frame index, so skipping frames costs
            # resolution but never shifts the timeline.
            t = frame_index / fps
            if max_seconds is not None and t > max_seconds:
                return
            if frame_index % sample_every:
                continue

            ok, frame = capture.retrieve()
            if not ok or frame is None:
                continue

            if progress and total_frames:
                progress(min(1.0, frame_index / total_frames), f"{t:.0f}s")

            yield t, detector(frame)

    try:
        run = run_engine(engine, frames(), mode=mode)
    finally:
        capture.release()

    findings = run.findings
    samples = run.samples
    peak_count = run.peak_count
    peak_density = run.peak_density
    speeds = run.speeds
    coherences = run.coherences
    analysed = run.analysed

    verdict, confidence, reasons = run.decide(mode)

    return {
        "video": video.name,
        "verdict": verdict,
        "confidence": confidence,
        "reasons": reasons,
        "calibration": {
            "mode": mode,
            "area_sqm": area,
            "inert_rules": sorted(DENSITY_RULES) if mode == "uncalibrated" else [],
            "note": {
                "calibrated": "Real homography. Density and speed are in real units.",
                "approximate": (
                    "Uniform scale from the supplied area, assuming a roughly "
                    "overhead view. Density is an estimate; an oblique camera "
                    "needs a real homography from tools/calibrate.py."
                ),
                "uncalibrated": (
                    "No scale supplied, so persons/m² is unknowable and the "
                    "density-based rules could not run. Only scale-free "
                    "signals were evaluated."
                ),
            }[mode],
        },
        "source": {
            "fps": round(fps, 3),
            "fps_assumed": fps_assumed,
            "resolution": f"{width}x{height}",
            "duration_s": round(duration, 2),
            "frames_total": total_frames,
            "frames_analysed": analysed,
            "sample_every": sample_every,
            "detector": detector_cfg["weights"],
        },
        "peak": {
            "head_count": peak_count,
            "density": round(peak_density, 3),
            "min_mean_speed": round(min(speeds), 3) if speeds else None,
            "max_mean_speed": round(max(speeds), 3) if speeds else None,
            "min_coherence": round(min(coherences), 3) if coherences else None,
            "max_coherence": round(max(coherences), 3) if coherences else None,
        },
        "findings": [f.as_dict() for f in findings],
        "finding_counts": _counts(findings),
        "samples": samples,
    }


def _counts(findings: list[Finding]) -> dict[str, int]:
    out: dict[str, int] = {}
    for f in findings:
        out[f.kind] = out.get(f.kind, 0) + 1
    return out


def _decide(
    findings: list[Finding],
    samples: list[dict[str, Any]],
    mode: str,
    peak_count: int,
    peak_density: float,
    speeds: list[float],
    coherences: list[float],
) -> tuple[str, float, list[str]]:
    """Turn the findings into one verdict, with its reasoning stated.

    Confidence is about how well the *evidence* supports the verdict, not how
    severe the situation is — an uncalibrated clip caps out lower because the
    strongest available signal is weaker, and that ceiling is the honest part.
    """
    kinds = _counts(findings)
    reasons: list[str] = []

    if kinds.get("stampede_precursor"):
        first = next(f for f in findings if f.kind == "stampede_precursor")
        reasons.append(
            f"Stampede precursor fired at {first.at_s:.0f}s: dense, stalled and "
            f"still rising simultaneously."
        )
        reasons.append(
            f"Peak {peak_density:.2f} p/m² at {peak_count} people"
            + (" (estimated scale)" if mode == "approximate" else "")
        )
        return VERDICT_PRECURSOR, 0.9 if mode == "calibrated" else 0.7, reasons

    # Too few people for any crowd rule to mean anything. Say so rather than
    # returning a confident "no stampede" from a clip of an empty corridor.
    if peak_count < 8:
        reasons.append(
            f"Only {peak_count} people were ever tracked at once — below the "
            f"minimum any crowd rule needs. This clip cannot support a verdict."
        )
        return VERDICT_INCONCLUSIVE, 0.0, reasons

    elevated = []
    if kinds.get("flow_anomaly"):
        first = next(f for f in findings if f.kind == "flow_anomaly")
        elevated.append(
            f"Flow anomaly at {first.at_s:.0f}s — "
            f"{first.payload.get('reason', 'departure from the clip baseline')}."
        )
    if kinds.get("crowd_density"):
        elevated.append(
            f"Density crossed the warning threshold (peak {peak_density:.2f} p/m²) "
            f"without the flow stalling."
        )
    if kinds.get("counter_flow"):
        elevated.append(
            f"{kinds['counter_flow']} counter-flow track(s) against a coherent crowd."
        )

    if coherences and min(coherences) < 0.25 and max(coherences) > 0.6:
        elevated.append(
            f"Directional coherence collapsed from {max(coherences):.2f} to "
            f"{min(coherences):.2f} — an orderly column breaking into a mill."
        )
    if speeds and len(speeds) > 5:
        baseline = float(np.median(speeds))
        if baseline > 0.05 and min(speeds) < baseline * 0.35:
            elevated.append(
                f"Mean speed fell to {min(speeds):.2f} m/s against a clip median "
                f"of {baseline:.2f} m/s."
            )

    if elevated:
        reasons.extend(elevated)
        if mode == "uncalibrated":
            reasons.append(
                "The full precursor test could not run without a scale, so this "
                "is the strongest verdict the evidence supports. Supply --area "
                "or a homography to test for the precursor itself."
            )
        return (
            VERDICT_ELEVATED,
            0.6 if mode == "calibrated" else 0.45,
            reasons,
        )

    reasons.append(
        f"No precursor and no flow anomaly across {len(samples)}s of tracked "
        f"crowd, peaking at {peak_count} people."
    )
    if mode == "uncalibrated":
        reasons.append(
            "Density-based rules were inert (no scale supplied), so this clears "
            "the scale-free tests only."
        )
    return VERDICT_CLEAR, 0.7 if mode == "calibrated" else 0.5, reasons


# ── CLI ───────────────────────────────────────────────────────────────────

VERDICT_TEXT = {
    VERDICT_PRECURSOR: "STAMPEDE PRECURSOR DETECTED",
    VERDICT_ELEVATED: "ELEVATED RISK",
    VERDICT_CLEAR: "NO PRECURSOR DETECTED",
    VERDICT_INCONCLUSIVE: "INCONCLUSIVE",
}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Analyse a recorded video for stampede precursors",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Density in persons/m² requires knowing the scene's real size.\n"
            "  --homography  exact, from tools/calibrate.py\n"
            "  --area        approximate, assumes a roughly overhead view\n"
            "  neither       density rules are skipped and reported as inert"
        ),
    )
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument(
        "--area", type=float, default=None,
        help="approximate ground area the frame covers, m²",
    )
    parser.add_argument(
        "--homography", type=float, nargs=9, default=None,
        help="9 row-major values from tools/calibrate.py",
    )
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--weights", default=None, help="YOLO weights")
    parser.add_argument(
        "--sample-every", type=int, default=2,
        help="analyse every Nth frame (timestamps stay true either way)",
    )
    parser.add_argument("--max-seconds", type=float, default=None)
    parser.add_argument("--json", type=Path, default=None, help="write the report")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(levelname)-7s %(message)s",
    )
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    def show(fraction: float, label: str) -> None:
        if not args.quiet:
            bar = "█" * int(fraction * 30)
            print(f"\r  [{bar:<30}] {fraction * 100:5.1f}%  {label}", end="", flush=True)

    report = analyze_video(
        args.video,
        area_sqm=args.area,
        homography=args.homography,
        config_path=args.config,
        weights=args.weights,
        sample_every=args.sample_every,
        max_seconds=args.max_seconds,
        progress=show,
    )
    if not args.quiet:
        print()

    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nreport → {args.json}")

    source, peak, cal = report["source"], report["peak"], report["calibration"]
    print("\n" + "=" * 72)
    print(f"  {VERDICT_TEXT[report['verdict']]}   (confidence {report['confidence']:.2f})")
    print("=" * 72)
    print(f"\n  {report['video']} · {source['resolution']} · {source['fps']} fps"
          f" · {source['duration_s']}s")
    if source["fps_assumed"]:
        print("  ! frame rate was not readable; 25 fps assumed, so every"
              " time-based\n    threshold is approximate")
    print(f"  {source['frames_analysed']} frames analysed"
          f" (every {source['sample_every']}) via {source['detector']}")
    print(f"\n  calibration: {cal['mode']}"
          + (f" · {cal['area_sqm']:.0f} m²" if cal["area_sqm"] else ""))
    print(f"    {cal['note']}")
    if cal["inert_rules"]:
        print(f"    inert: {', '.join(cal['inert_rules'])}")

    print(f"\n  peak {peak['head_count']} people"
          f" · density {peak['density']} p/m²"
          f" · speed {peak['min_mean_speed']}–{peak['max_mean_speed']} m/s"
          f" · coherence {peak['min_coherence']}–{peak['max_coherence']}")

    print("\n  Why:")
    for reason in report["reasons"]:
        print(f"    · {reason}")

    if report["finding_counts"]:
        print("\n  Findings:")
        for kind, count in sorted(report["finding_counts"].items()):
            first = next(f for f in report["findings"] if f["kind"] == kind)
            print(f"    {kind:<22} {count:>3}   first at {first['at_s']:.0f}s")
    else:
        print("\n  Findings: none")

    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
