"""Start a NETRA bridge for a USB webcam when it is connected.

The primary bridge owns camera index 0. This watcher waits for index 1 and
starts CAM-02 in zone 2 on its own stream port without interrupting CAM-01.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]


def camera_available(index: int) -> bool:
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    available = cap.isOpened()
    cap.release()
    return available


def main() -> int:
    index = int(os.environ.get("NETRA_SECOND_CAMERA_INDEX", "1"))
    process: subprocess.Popen | None = None
    while True:
        if process is not None and process.poll() is not None:
            process = None
        if process is None and camera_available(index):
            child_env = os.environ.copy()
            child_env.update({
                "NETRA_CAMERA_INDEX": str(index),
                "NETRA_DEVICE_ID": "CAM-02",
                "NETRA_ZONE_ID": "2",
                "NETRA_AREA_SQM": os.environ.get("NETRA_SECOND_AREA_SQM", "180"),
                "NETRA_STREAM_PORT": "8766",
                "NETRA_STREAM_URL": "http://localhost:8766",
            })
            log_dir = ROOT / "_logs"
            log_dir.mkdir(exist_ok=True)
            stdout = (log_dir / "webcam_cam02.out.log").open("ab")
            stderr = (log_dir / "webcam_cam02.err.log").open("ab")
            process = subprocess.Popen(
                [sys.executable, "tools/webcam_bridge.py"], cwd=ROOT,
                env=child_env, stdout=stdout, stderr=stderr,
            )
            print(f"CAM-02 started for webcam index {index}, pid={process.pid}", flush=True)
        time.sleep(5)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass