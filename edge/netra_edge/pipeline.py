"""Per-camera capture → detect → track → analyse → publish loop."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import deque

import cv2
import httpx
import numpy as np

from netra_edge.analytics import CameraAnalytics
from netra_edge.detect import Detector
from netra_edge.frs import FaceWorker
from netra_edge.geometry import Homography
from netra_edge.publisher import Publisher

log = logging.getLogger(__name__)

# Zone areas in m², keyed by zone id. Mirrors db/init/02_seed.sql; the edge
# needs them locally so density still works when the uplink is down.
ZONE_AREA_SQM = {1: 48.0, 2: 180.0, 3: 22.0}

# Consecutive read failures before we tear the capture down and reopen.
# RTSP sources drop frames routinely; a handful of misses is not an outage.
MAX_READ_FAILURES = 30


class CameraPipeline:
    def __init__(
        self,
        camera: dict,
        cfg: dict,
        publisher: Publisher,
        detector: Detector,
        face_worker: FaceWorker | None = None,
    ) -> None:
        self.camera = camera
        self.cfg = cfg
        self.publisher = publisher
        self.detector = detector
        self.face_worker = face_worker

        self.camera_id = camera["id"]
        self.zone_id = camera["zone_id"]
        self.role = camera.get("role", "flow")

        homography = (
            Homography.from_list(camera["homography"])
            if camera.get("homography")
            else Homography.identity()
        )
        if homography.is_identity:
            log.warning(
                "%s has no homography — density and speed will be reported "
                "as zero until it is calibrated",
                self.camera_id,
            )

        self.analytics = CameraAnalytics(
            camera_id=self.camera_id,
            zone_id=self.zone_id,
            zone_area_sqm=ZONE_AREA_SQM.get(self.zone_id, 100.0),
            homography=homography,
            cfg=cfg["analytics"],
            tripwires=camera.get("tripwires"),
            restricted=camera.get("restricted"),
        )

        # Ring buffer of recent frames for event clip pre-roll.
        pre = cfg["clips"]["pre_seconds"]
        self._ring: deque = deque(maxlen=int(pre * camera.get("fps", 15)))

        self._fps = 0.0
        self._dropped = 0
        self._api_token: str | None = None

    # ── Capture ────────────────────────────────────────────────

    def _open(self) -> cv2.VideoCapture:
        source = self.camera["source"]

        # Pin the RTSP transport before the capture is constructed.
        #
        # FFmpeg defaults to RTP over UDP. The RTSP control handshake runs over
        # TCP and succeeds, so the stream reports as open — but with the node
        # behind NAT (any container deployment, including the Jetson) the
        # inbound UDP media is never routed in and every read() returns empty.
        # The failure therefore looks like a dead camera, not a transport
        # problem. OpenCV only exposes this through an environment variable,
        # read when the FFmpeg backend is created, so it is set here rather
        # than left to the deployment to remember.
        transport = self.cfg["node"].get("rtsp_transport", "tcp")
        if transport and str(source).lower().startswith("rtsp://"):
            os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
                f"rtsp_transport;{transport}"
            )

        cap = cv2.VideoCapture(source, cv2.CAP_FFMPEG)
        # Keep the internal queue at one frame: on a live feed we always want
        # the newest image, never a backlog of stale ones.
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not cap.isOpened():
            raise RuntimeError(f"cannot open {source}")
        log.info("%s opened %s", self.camera_id, source)
        return cap

    async def run(self, stop: asyncio.Event) -> None:
        backoff = 1
        while not stop.is_set():
            cap = None
            try:
                cap = await asyncio.to_thread(self._open)
                backoff = 1
                await self._loop(cap, stop)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.error("%s pipeline error: %s", self.camera_id, exc)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(backoff * 2, 30)
            finally:
                if cap is not None:
                    cap.release()

    async def _loop(self, cap: cv2.VideoCapture, stop: asyncio.Event) -> None:
        interval = 1.0 / max(self.cfg["node"]["target_fps"], 1)
        metrics_interval = self.cfg["analytics"]["metrics_interval"]

        failures = 0
        last_metrics = 0.0
        frame_times: deque = deque(maxlen=30)

        while not stop.is_set():
            started = time.time()

            ok, frame = await asyncio.to_thread(cap.read)
            if not ok or frame is None:
                failures += 1
                self._dropped += 1
                if failures >= MAX_READ_FAILURES:
                    raise RuntimeError(
                        f"{MAX_READ_FAILURES} consecutive read failures"
                    )
                await asyncio.sleep(0.05)
                continue
            failures = 0

            self._ring.append((started, frame))

            detections = await asyncio.to_thread(self.detector, frame)
            metrics, events = self.analytics.update(detections, now=started)

            for event in events:
                self.publisher.publish_event(
                    {
                        "kind": event.kind,
                        "severity": event.severity,
                        "zone_id": self.zone_id,
                        "confidence": event.confidence,
                        "track_id": event.track_id,
                        "payload": event.payload,
                    }
                )

            if started - last_metrics >= metrics_interval:
                last_metrics = started
                self.publisher.publish_metrics(
                    {
                        "zone_id": metrics.zone_id,
                        "head_count": metrics.head_count,
                        "density": metrics.density,
                        "flow_in": metrics.flow_in,
                        "flow_out": metrics.flow_out,
                        "mean_speed": metrics.mean_speed,
                        "flow_bearing": metrics.flow_bearing,
                    }
                )

            if self.face_worker is not None and self.role == "frs":
                await self._run_frs(frame, detections, started)

            elapsed = time.time() - started
            frame_times.append(elapsed)
            self._fps = 1.0 / max(float(np.mean(frame_times)), 1e-6)

            # Pace to the target rate. If we're already over budget, don't
            # sleep — the node is saturated and dropping to real-time is
            # better than accumulating latency.
            await asyncio.sleep(max(0.0, interval - elapsed))

    # ── FRS ────────────────────────────────────────────────────

    async def _run_frs(
        self, frame: np.ndarray, detections: list, now: float
    ) -> None:
        people = [d for d in detections if d.cls_name == "person"]
        if not people:
            return
        if not any(self.face_worker.should_probe(d.track_id, now) for d in people):
            return

        try:
            probes = await asyncio.to_thread(self.face_worker.extract, frame)
        except Exception:
            log.exception("%s face extraction failed", self.camera_id)
            return

        for probe in probes:
            await self._identify(probe)

        for det in people:
            self.face_worker.mark_probed(det.track_id, now)

    async def _identify(self, probe) -> None:
        """Send the embedding to the command tier for a 1:N match."""
        api = self.cfg["api"]
        try:
            token = await self._token()
            async with httpx.AsyncClient(
                base_url=api["base_url"], timeout=3.0
            ) as client:
                response = await client.post(
                    "/api/v1/frs/identify",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "device_id": self.camera_id,
                        "embedding": probe.embedding,
                        "quality": probe.quality,
                    },
                )
                if response.status_code == 401:
                    self._api_token = None  # force re-auth next time
                    return
                response.raise_for_status()

                result = response.json()
                if result.get("matched"):
                    subject = result.get("subject") or {}
                    log.info(
                        "%s matched %s (distance %.3f, gate_opened=%s)",
                        self.camera_id,
                        subject.get("name"),
                        result.get("distance", -1),
                        result.get("gate_opened"),
                    )
        except httpx.HTTPError as exc:
            # A failed identify is not fatal: the operator still sees the
            # live feed and can open the gate manually.
            log.warning("%s identify failed: %s", self.camera_id, exc)

    async def _token(self) -> str:
        if self._api_token:
            return self._api_token

        api = self.cfg["api"]
        async with httpx.AsyncClient(base_url=api["base_url"], timeout=5.0) as c:
            response = await c.post(
                "/api/v1/auth/login",
                json={"email": api["email"], "password": api["password"]},
            )
            response.raise_for_status()
            self._api_token = response.json()["access_token"]
        return self._api_token

    # ── Telemetry ──────────────────────────────────────────────

    @property
    def stats(self) -> dict:
        return {
            "camera_id": self.camera_id,
            "fps": round(self._fps, 2),
            "dropped_frames": self._dropped,
            "tracks": len(self.analytics.tracks),
            "calibrated": self.analytics.calibrated,
        }
