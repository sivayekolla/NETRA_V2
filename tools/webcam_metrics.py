"""Publish webcam crowd metrics into the NETRA backend.

Reads frames from a local webcam, counts people with YOLO, and posts valid
ZoneMetricIn payloads to POST /api/v1/metrics.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timezone

import cv2
import requests
from ultralytics import YOLO


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def login(base_url: str, email: str, password: str) -> str:
    response = requests.post(
        f"{base_url}/api/v1/auth/login",
        json={"email": email, "password": password},
        timeout=10,
    )
    response.raise_for_status()
    token = response.json().get("access_token")
    if not token:
        raise RuntimeError("login succeeded but no access_token was returned")
    return token


def open_camera(index: int) -> cv2.VideoCapture:
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(index)
    if not cap.isOpened():
        raise RuntimeError(f"could not open webcam index {index}")
    return cap


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=env("NETRA_API_URL", "http://localhost:8000"))
    parser.add_argument("--email", default=env("NETRA_EMAIL", env("BOOTSTRAP_ADMIN_EMAIL")))
    parser.add_argument("--password", default=env("NETRA_PASSWORD", env("BOOTSTRAP_ADMIN_PASSWORD")))
    parser.add_argument("--zone-id", type=int, default=int(env("NETRA_ZONE_ID", "1")))
    parser.add_argument("--area-sqm", type=float, default=float(env("NETRA_AREA_SQM", "48")))
    parser.add_argument("--camera-index", type=int, default=int(env("NETRA_CAMERA_INDEX", "0")))
    parser.add_argument("--weights", default=env("NETRA_WEIGHTS", "yolov8n.pt"))
    parser.add_argument("--interval", type=float, default=float(env("NETRA_INTERVAL", "1.0")))
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()

    if not args.email or not args.password:
        raise SystemExit("NETRA_EMAIL/NETRA_PASSWORD or BOOTSTRAP_ADMIN_* must be set")
    if args.area_sqm <= 0:
        raise SystemExit("--area-sqm must be greater than 0")

    token = login(args.base_url.rstrip("/"), args.email, args.password)
    headers = {"Authorization": f"Bearer {token}"}
    model = YOLO(args.weights)
    cap = open_camera(args.camera_index)

    print(
        f"publishing webcam metrics to zone {args.zone_id} every {args.interval:.1f}s",
        flush=True,
    )

    last_post = 0.0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.1)
                continue

            results = model(frame, classes=[0], verbose=False)
            boxes = results[0].boxes
            count = len(boxes) if boxes is not None else 0
            density = count / args.area_sqm

            now = time.monotonic()
            if now - last_post >= args.interval:
                last_post = now
                payload = {
                    "zone_id": args.zone_id,
                    "head_count": count,
                    "density": density,
                    "flow_in": 0,
                    "flow_out": 0,
                    "mean_speed": None,
                    "flow_bearing": None,
                    "at": datetime.now(timezone.utc).isoformat(),
                }
                response = requests.post(
                    f"{args.base_url.rstrip('/')}/api/v1/metrics",
                    json=payload,
                    headers=headers,
                    timeout=10,
                )
                if response.status_code == 401:
                    token = login(args.base_url.rstrip("/"), args.email, args.password)
                    headers = {"Authorization": f"Bearer {token}"}
                    response = requests.post(
                        f"{args.base_url.rstrip('/')}/api/v1/metrics",
                        json=payload,
                        headers=headers,
                        timeout=10,
                    )
                response.raise_for_status()
                print(f"zone={args.zone_id} heads={count} density={density:.3f}", flush=True)

            if args.show:
                for box in boxes.xyxy if boxes is not None else []:
                    x1, y1, x2, y2 = map(int, box[:4])
                    cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 180, 0), 2)
                cv2.putText(
                    frame,
                    f"NETRA zone {args.zone_id}: {count}",
                    (12, 32),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.9,
                    (0, 180, 0),
                    2,
                )
                cv2.imshow("NETRA Webcam Metrics", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    finally:
        cap.release()
        if args.show:
            cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        sys.exit(0)
