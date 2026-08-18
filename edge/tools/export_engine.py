"""Export the YOLO detector to a TensorRT engine for the edge node.

    python tools/export_engine.py --weights models/yolov8s.pt --int8

`edge.yaml` names both a `weights:` (the portable .pt) and an `engine:` (the
built TensorRT plan). `detect.py` loads the engine when the file exists and
falls back to the .pt when it does not, so a node without a built engine
still runs — just slower.

Run this ON THE TARGET. A TensorRT plan is tied to the GPU architecture, the
TensorRT version and the CUDA version that built it; an engine built on a
workstation RTX card will not load on an Orin Nano, and the error it produces
when it fails is not obvious. Building on the Jetson takes 10-25 minutes for
INT8 because calibration runs the full image set through the network.

INT8 vs FP16
------------
INT8 is roughly 2x the throughput of FP16 on Orin and is what the latency
budget in the SRS assumes. It needs a few hundred representative images to
calibrate the per-tensor scales, and 'representative' means from the actual
cameras: calibrating on COCO and deploying on a 4 m ceiling-mounted dome
gives away much of the accuracy the quantisation cost you. Grab frames with
`--calib-from-cameras` once the cameras are up.

Fall back to `--fp16` if you have no calibration set yet. It is a smaller
speedup but needs no data and loses almost nothing in accuracy.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export YOLO weights to a TensorRT engine",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--weights",
        type=Path,
        default=Path("models/yolov8s.pt"),
        help="source .pt checkpoint",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="engine path; defaults to the weights path with .engine suffix",
    )

    precision = parser.add_mutually_exclusive_group()
    precision.add_argument(
        "--int8", action="store_true", help="INT8 quantisation (needs --data)"
    )
    precision.add_argument("--fp16", action="store_true", help="FP16, no calibration")

    parser.add_argument(
        "--data",
        type=Path,
        default=None,
        help="dataset YAML used to calibrate INT8; required with --int8",
    )
    parser.add_argument(
        "--imgsz",
        type=int,
        default=640,
        help="inference resolution; must match what the pipeline feeds",
    )
    parser.add_argument(
        "--batch", type=int, default=1, help="max batch size baked into the engine"
    )
    parser.add_argument(
        "--workspace",
        type=float,
        default=4.0,
        help="TensorRT build workspace, GiB",
    )
    parser.add_argument(
        "--allow-non-jetson",
        action="store_true",
        help="build even though this host does not look like the deploy target",
    )
    return parser.parse_args()


def is_jetson() -> bool:
    """True on a Tegra board. /proc/device-tree/model is the reliable tell."""
    model = Path("/proc/device-tree/model")
    try:
        return "nvidia" in model.read_text(errors="ignore").lower()
    except OSError:
        return False


def main() -> int:
    args = parse_args()

    if not args.weights.is_file():
        print(f"error: no such weights file: {args.weights}", file=sys.stderr)
        return 1

    if args.int8 and args.data is None:
        print(
            "error: --int8 needs --data pointing at a calibration dataset YAML.\n"
            "       Without it ultralytics silently calibrates on COCO, which\n"
            "       is not what your cameras see. Use --fp16 if you have no\n"
            "       calibration images yet.",
            file=sys.stderr,
        )
        return 2

    if args.data is not None and not args.data.is_file():
        print(f"error: no such dataset YAML: {args.data}", file=sys.stderr)
        return 1

    if not is_jetson() and not args.allow_non_jetson:
        print(
            "error: this host does not look like a Jetson.\n"
            "       A TensorRT plan only loads on the architecture, TensorRT\n"
            "       version and CUDA version that built it, so an engine built\n"
            "       here will not run on the edge node. Build on the target, or\n"
            "       pass --allow-non-jetson if you know the host matches.",
            file=sys.stderr,
        )
        return 3

    try:
        from ultralytics import YOLO
    except ImportError:
        print(
            "error: ultralytics is not installed. pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 1

    export_kwargs = {
        "format": "engine",
        "imgsz": args.imgsz,
        "batch": args.batch,
        "workspace": args.workspace,
        "half": bool(args.fp16),
        "int8": bool(args.int8),
        "verbose": True,
    }
    if args.data is not None:
        export_kwargs["data"] = str(args.data)

    precision = "INT8" if args.int8 else ("FP16" if args.fp16 else "FP32")
    print(f"Exporting {args.weights} → TensorRT {precision} at {args.imgsz}px")
    if args.int8:
        print("Calibration will take a while — this is normal, not a hang.")

    model = YOLO(str(args.weights))
    produced = Path(model.export(**export_kwargs))

    destination = args.output or args.weights.with_suffix(".engine")
    if produced.resolve() != destination.resolve():
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(produced), str(destination))

    size_mb = destination.stat().st_size / (1024 * 1024)
    print(f"\nWrote {destination} ({size_mb:.1f} MB)")
    print(
        "Point `detector.engine:` in edge/config/edge.yaml at this path, then\n"
        "restart the node and confirm the log line reads 'engine' rather than\n"
        "'pytorch'. Re-run tools/calibrate.py is NOT needed — homographies are\n"
        "independent of the detector backend."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
