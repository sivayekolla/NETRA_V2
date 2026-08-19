"""Serve a webcam to NETRA while publishing density metrics and threshold alarms.

The dashboard consumes /stream.mjpg after this process registers its URLs with
CAM-01. Use --enable-frs only after enabling FRS and enrolling subjects through
the consent-gated backend workflow.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import requests
from ultralytics import YOLO


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


class FrameStore:
    def __init__(self, preview_width: int) -> None:
        self.jpeg: bytes | None = None
        self.condition = threading.Condition()
        self.enabled = threading.Event()
        self.enabled.set()
        self.preview_width = preview_width

    def put(self, frame) -> None:
        # Keep the live stream lightweight so the browser stays responsive.
        if self.preview_width and frame.shape[1] > self.preview_width:
            height = round(frame.shape[0] * self.preview_width / frame.shape[1])
            frame = cv2.resize(frame, (self.preview_width, height), interpolation=cv2.INTER_AREA)
        ok, image = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
        if ok:
            with self.condition:
                self.jpeg = image.tobytes()
                self.condition.notify_all()

    def wait_for_frame(self, old: bytes | None = None) -> bytes | None:
        with self.condition:
            if self.jpeg is old:
                self.condition.wait(timeout=2)
            return self.jpeg


def start_server(store: FrameStore, host: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: object) -> None:
            return

        def _cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._cors()
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            if not self.path.startswith("/control"):
                self.send_error(404)
                return
            size = int(self.headers.get("Content-Length", "0"))
            try:
                import json
                enabled = bool(json.loads(self.rfile.read(size) or b"{}").get("enabled"))
            except ValueError:
                self.send_error(400, "invalid JSON")
                return
            if enabled:
                store.enabled.set()
            else:
                store.enabled.clear()
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"enabled": enabled}).encode())

        def do_GET(self) -> None:  # noqa: N802
            if self.path.startswith("/snapshot.jpg"):
                frame = store.wait_for_frame()
                if frame is None:
                    self.send_error(503, "waiting for webcam")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(frame)))
                self.end_headers()
                self.wfile.write(frame)
                return
            if not self.path.startswith("/stream.mjpg"):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            previous = None
            try:
                while True:
                    frame = store.wait_for_frame(previous)
                    if frame is None:
                        continue
                    previous = frame
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n")
                    self.wfile.write(f"Content-Length: {len(frame)}\r\n\r\n".encode())
                    self.wfile.write(frame + b"\r\n")
            except (BrokenPipeError, ConnectionResetError):
                return

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def open_camera(index: int) -> cv2.VideoCapture:
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(index)
    if not cap.isOpened():
        raise RuntimeError(f"could not open webcam index {index}")
    return cap


def resize_to_height(frame, height: int):
    """Return an even-sized frame suitable for a 320p MP4 encoder."""
    source_height, source_width = frame.shape[:2]
    if source_height == height:
        return frame
    width = max(2, round(source_width * height / source_height))
    width -= width % 2
    return cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)


def login(base_url: str, email: str, password: str) -> requests.Session:
    session = requests.Session()
    response = session.post(f"{base_url}/api/v1/auth/login", json={"email": email, "password": password}, timeout=10)
    response.raise_for_status()
    token = response.json().get("access_token")
    if not token:
        raise RuntimeError("login did not return an access token")
    session.headers["Authorization"] = f"Bearer {token}"
    return session


def post_with_refresh(session: requests.Session, base_url: str, email: str, password: str, path: str, payload: dict) -> requests.Response:
    response = session.post(f"{base_url}{path}", json=payload, timeout=10)
    if response.status_code == 401:
        renewed = login(base_url, email, password)
        session.headers.update(renewed.headers)
        response = session.post(f"{base_url}{path}", json=payload, timeout=10)
    response.raise_for_status()
    return response

def alarm() -> None:
    if sys.platform == "win32":
        import winsound
        winsound.Beep(880, 250)
        winsound.Beep(660, 350)
    else:
        print("ALARM: critical density threshold crossed", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=env("NETRA_API_URL", "http://localhost:8000"))
    parser.add_argument("--email", default=env("NETRA_EMAIL", env("BOOTSTRAP_ADMIN_EMAIL")))
    parser.add_argument("--password", default=env("NETRA_PASSWORD", env("BOOTSTRAP_ADMIN_PASSWORD")))
    parser.add_argument("--zone-id", type=int, default=int(env("NETRA_ZONE_ID", "1")))
    parser.add_argument("--device-id", default=env("NETRA_DEVICE_ID", "CAM-01"))
    parser.add_argument("--area-sqm", type=float, default=float(env("NETRA_AREA_SQM", "48")))
    parser.add_argument("--camera-index", type=int, default=int(env("NETRA_CAMERA_INDEX", "0")))
    parser.add_argument("--weights", default=env("NETRA_WEIGHTS", "yolov8n.pt"))
    parser.add_argument("--interval", type=float, default=float(env("NETRA_INTERVAL", "1")))
    parser.add_argument("--stream-host", default=env("NETRA_STREAM_HOST", "127.0.0.1"))
    parser.add_argument("--stream-port", type=int, default=int(env("NETRA_STREAM_PORT", "8765")))
    parser.add_argument("--stream-url", default=env("NETRA_STREAM_URL", "http://localhost:8765"))
    parser.add_argument("--alarm-repeat", type=float, default=float(env("NETRA_ALARM_REPEAT", "15")))
    parser.add_argument("--rise-window", type=float, default=float(env("NETRA_RISE_WINDOW", "10")))
    parser.add_argument("--rise-people", type=int, default=int(env("NETRA_RISE_PEOPLE", "4")))
    parser.add_argument("--rise-density", type=float, default=float(env("NETRA_RISE_DENSITY", "0.08")))
    parser.add_argument("--recordings-dir", default=env("NETRA_RECORDINGS_DIR", "_video/NETRA Review"))
    parser.add_argument("--recording-height", type=int, default=int(env("NETRA_RECORDING_HEIGHT", "320")))
    parser.add_argument("--recording-fps", type=float, default=float(env("NETRA_RECORDING_FPS", "15")))
    parser.add_argument("--pre-roll-seconds", type=float, default=float(env("NETRA_PRE_ROLL_SECONDS", "10")))
    parser.add_argument("--post-roll-seconds", type=float, default=float(env("NETRA_POST_ROLL_SECONDS", "15")))
    parser.add_argument("--analysis-interval", type=float, default=float(env("NETRA_ANALYSIS_INTERVAL", "0.5")))
    parser.add_argument("--preview-width", type=int, default=int(env("NETRA_PREVIEW_WIDTH", "960")))
    parser.add_argument("--enable-frs", action="store_true")
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()
    if not args.email or not args.password:
        raise SystemExit("NETRA_EMAIL/NETRA_PASSWORD or BOOTSTRAP_ADMIN_* must be set")
    if args.area_sqm <= 0:
        raise SystemExit("--area-sqm must be greater than zero")
    if args.recording_height < 120 or args.recording_height % 2:
        raise SystemExit("--recording-height must be an even value of at least 120")
    if args.recording_fps <= 0 or args.analysis_interval <= 0:
        raise SystemExit("--recording-fps and --analysis-interval must be greater than zero")

    base_url = args.base_url.rstrip("/")
    session = login(base_url, args.email, args.password)
    stream_url = args.stream_url.rstrip("/")
    response = session.patch(f"{base_url}/api/v1/devices/{args.device_id}/stream", json={"mjpeg": f"{stream_url}/stream.mjpg", "snapshot": f"{stream_url}/snapshot.jpg", "control": f"{stream_url}/control"}, timeout=10)
    response.raise_for_status()
    zone_response = session.get(f"{base_url}/api/v1/zones", timeout=10)
    zone_response.raise_for_status()
    zone = next((item for item in zone_response.json() if item["id"] == args.zone_id), None)
    if zone is None:
        raise SystemExit(f"zone {args.zone_id} not found")
    critical_threshold = float(zone["density_crit"])

    face_app = None
    if args.enable_frs:
        try:
            from insightface.app import FaceAnalysis
        except ImportError as exc:
            raise SystemExit("FRS requires insightface and onnxruntime from edge/requirements.txt") from exc
        face_app = FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"])
        face_app.prepare(ctx_id=0, det_size=(640, 640))

    model = YOLO(args.weights)
    cap = open_camera(args.camera_index)
    frames = FrameStore(args.preview_width)
    server = start_server(frames, args.stream_host, args.stream_port)
    print(f"Live stream: {stream_url}/stream.mjpg | zone {args.zone_id} critical at {critical_threshold:.2f} p/m2", flush=True)

    last_metric = last_alarm = last_rise_alarm = last_face_scan = last_analysis = 0.0
    was_critical = False
    recent_counts: deque[tuple[float, int, float]] = deque()
    faces = []
    recording_dir = Path(args.recordings_dir) / args.device_id
    recording_dir.mkdir(parents=True, exist_ok=True)
    writer = None
    recording_path: Path | None = None
    recording_until = 0.0
    pre_roll: deque[tuple[float, object]] = deque()
    last_buffered = last_recorded = 0.0
    latest_boxes: list[tuple[int, int, int, int]] = []
    latest_count = 0
    latest_density = 0.0
    latest_critical = False

    def write_recording(record_frame, at: float) -> None:
        nonlocal last_recorded
        if writer is not None and at - last_recorded >= 1 / args.recording_fps:
            writer.write(resize_to_height(record_frame, args.recording_height))
            last_recorded = at

    def start_recording(reason: str, at: float) -> str:
        nonlocal writer, recording_path, last_recorded
        if writer is not None and recording_path is not None:
            return str(recording_path.relative_to(Path(args.recordings_dir))).replace("\\", "/")
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        recording_path = recording_dir / f"{timestamp}_{reason}_320p.mp4"
        first = resize_to_height(pre_roll[0][1], args.recording_height)
        writer = cv2.VideoWriter(str(recording_path), cv2.VideoWriter_fourcc(*"mp4v"), args.recording_fps, (first.shape[1], first.shape[0]))
        for buffered_at, buffered in pre_roll:
            writer.write(resize_to_height(buffered, args.recording_height))
            last_recorded = buffered_at
        print(f"recording started: {recording_path} ({args.recording_height}p, {reason})", flush=True)
        return str(recording_path.relative_to(Path(args.recordings_dir))).replace("\\", "/")

    def stop_recording() -> None:
        nonlocal writer, recording_path
        if writer is not None:
            writer.release()
            # OpenCV's mp4v output is not consistently playable in browsers.
            # Finalize each local 320p alarm clip as H.264 with fast-start
            # metadata so the dashboard player opens it smoothly.
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg and recording_path is not None:
                browser_file = recording_path.with_name(f"{recording_path.stem}.browser.mp4")
                try:
                    subprocess.run(
                        [ffmpeg, "-y", "-i", str(recording_path), "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-movflags", "+faststart", str(browser_file)],
                        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    browser_file.replace(recording_path)
                except (OSError, subprocess.CalledProcessError):
                    browser_file.unlink(missing_ok=True)
            print(f"recording saved: {recording_path}", flush=True)
        writer = None
        recording_path = None

    try:
        while True:
            if not frames.enabled.is_set():
                if cap.isOpened():
                    cap.release()
                time.sleep(0.25)
                continue
            if not cap.isOpened():
                cap = open_camera(args.camera_index)
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.1)
                continue
            now = time.monotonic()
            raw_frame = frame.copy()
            # Stream immediately with the last known detections. This avoids
            # making the browser wait for a YOLO pass on every camera frame.
            preview = raw_frame.copy()
            for x1, y1, x2, y2 in latest_boxes:
                cv2.rectangle(preview, (x1, y1), (x2, y2), (0, 180, 0), 2)
            preview_color = (0, 0, 230) if latest_critical else (0, 180, 0)
            cv2.putText(preview, f"{latest_count} people | {latest_density:.2f} p/m2", (12, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.75, preview_color, 2)
            frames.put(preview)
            if now - last_buffered >= 1 / args.recording_fps:
                pre_roll.append((now, raw_frame))
                last_buffered = now
            while pre_roll and now - pre_roll[0][0] > args.pre_roll_seconds:
                pre_roll.popleft()
            if writer is not None:
                write_recording(raw_frame, now)
                if now >= recording_until:
                    stop_recording()
            if now - last_analysis < args.analysis_interval:
                continue
            last_analysis = now
            result = model(raw_frame, classes=[0], imgsz=320, verbose=False)[0]
            boxes = result.boxes
            count = len(boxes) if boxes is not None else 0
            density = count / args.area_sqm
            if face_app and now - last_face_scan >= 5:
                last_face_scan = now
                faces = face_app.get(frame)
                for face in faces:
                    embedding = getattr(face, "embedding", None)
                    if embedding is not None:
                        post_with_refresh(session, base_url, args.email, args.password, "/api/v1/frs/identify", {"device_id": args.device_id, "embedding": embedding.astype(float).tolist(), "quality": float(getattr(face, "det_score", 0))})

            is_critical = density >= critical_threshold
            latest_boxes = [tuple(map(int, box[:4])) for box in (boxes.xyxy if boxes is not None else [])]
            latest_count = count
            latest_density = density
            latest_critical = is_critical
            if now - last_metric >= args.interval:
                last_metric = now
                recent_counts.append((now, count, density))
                while recent_counts and now - recent_counts[0][0] > args.rise_window:
                    recent_counts.popleft()
                baseline_at, baseline_count, baseline_density = recent_counts[0]
                rise_people = count - baseline_count
                rise_density = density - baseline_density
                rise_seconds = max(1, round(now - baseline_at))
                sudden_rise = (
                    len(recent_counts) > 1
                    and rise_people >= args.rise_people
                    and rise_density >= args.rise_density
                )
                if sudden_rise or is_critical:
                    # Start on an alarm, keep writing while abnormal, then retain
                    # a small tail after the metric returns to normal.
                    recording_until = max(recording_until, now + args.post_roll_seconds)
                    clip_key = start_recording("stampede_precursor" if sudden_rise else "crowd_density", now)
                post_with_refresh(session, base_url, args.email, args.password, "/api/v1/metrics", {"zone_id": args.zone_id, "head_count": count, "density": density, "flow_in": 0, "flow_out": 0, "mean_speed": None, "flow_bearing": None, "at": datetime.now(timezone.utc).isoformat()})
                post_with_refresh(session, base_url, args.email, args.password, "/api/v1/devices/health", {"device_id": args.device_id, "fps": None, "dropped_frames": 0, "extra": {"source": "webcam_bridge", "camera_index": args.camera_index}})
                if sudden_rise and now - last_rise_alarm >= args.alarm_repeat:
                    last_rise_alarm = now
                    alarm()
                    post_with_refresh(session, base_url, args.email, args.password, "/api/v1/events", {"kind": "stampede_precursor", "severity": "high", "device_id": args.device_id, "zone_id": args.zone_id, "confidence": 0.9, "clip_key": clip_key, "payload": {"head_count": count, "density": round(density, 3), "rise_people": rise_people, "rise_density": round(rise_density, 3), "rise_seconds": rise_seconds, "mean_speed": None, "local_recording": clip_key}})
                if is_critical and (not was_critical or now - last_alarm >= args.alarm_repeat):
                    last_alarm = now
                    alarm()
                    post_with_refresh(session, base_url, args.email, args.password, "/api/v1/events", {"kind": "crowd_density", "severity": "critical", "device_id": args.device_id, "zone_id": args.zone_id, "confidence": 1.0, "clip_key": clip_key, "payload": {"head_count": count, "density": round(density, 3), "mean_speed": None, "local_recording": clip_key}})
                print(f"zone={args.zone_id} heads={count} density={density:.3f} critical={is_critical}", flush=True)
            was_critical = is_critical

            for box in boxes.xyxy if boxes is not None else []:
                x1, y1, x2, y2 = map(int, box[:4])
                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 180, 0), 2)
            color = (0, 0, 230) if is_critical else (0, 180, 0)
            cv2.putText(frame, f"{count} people | {density:.2f} p/m2", (12, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.75, color, 2)
            if face_app:
                cv2.putText(frame, f"FRS active | {len(faces)} faces", (12, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.65, color, 2)
            # The unannotated raw frame was already sent to the live stream.
            if args.show:
                cv2.imshow("NETRA Webcam Bridge", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    finally:
        stop_recording()
        cap.release()
        server.shutdown()
        if args.show:
            cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass