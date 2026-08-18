"""Edge face recognition worker.

Runs only on the camera flagged `role: frs`. Detects faces, filters out the
ones too small or too poorly posed to identify reliably, extracts a 512-d
ArcFace embedding and asks the command tier to match it.

Only the embedding leaves the node by default — not the face crop. An
embedding is still personal data, but it is not a photograph, and keeping
images at the edge shrinks the blast radius of a command-tier compromise.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import numpy as np

log = logging.getLogger(__name__)


@dataclass
class FaceProbe:
    embedding: list[float]
    quality: float
    bbox: tuple[int, int, int, int]


class FaceWorker:
    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.min_face_px = cfg.get("min_face_px", 60)
        self.min_quality = cfg.get("min_quality", 0.45)
        self.reprobe_seconds = cfg.get("reprobe_seconds", 5.0)

        # track_id → last probe time, so one person walking up to the gate
        # doesn't generate thirty identify calls.
        self._last_probe: dict[int, float] = {}
        self._app = None

    def _ensure_model(self):
        if self._app is not None:
            return self._app

        from insightface.app import FaceAnalysis

        det_size = tuple(self.cfg.get("det_size", [640, 640]))
        # buffalo_l = RetinaFace detector + ArcFace r100 recogniser.
        app = FaceAnalysis(
            name="buffalo_l", providers=["CPUExecutionProvider"]
        )
        app.prepare(ctx_id=0, det_size=det_size)
        self._app = app
        log.info("FRS model loaded, det_size=%s", det_size)
        return app

    def should_probe(self, track_id: int, now: float) -> bool:
        last = self._last_probe.get(track_id)
        return last is None or (now - last) >= self.reprobe_seconds

    def mark_probed(self, track_id: int, now: float) -> None:
        self._last_probe[track_id] = now
        # Keep the dict from growing without bound over a long run.
        if len(self._last_probe) > 2000:
            cutoff = now - 300
            self._last_probe = {
                k: v for k, v in self._last_probe.items() if v > cutoff
            }

    def extract(self, frame: np.ndarray) -> list[FaceProbe]:
        """Find and embed every usable face in the frame."""
        app = self._ensure_model()
        probes: list[FaceProbe] = []

        for face in app.get(frame):
            x1, y1, x2, y2 = (int(v) for v in face.bbox)
            width, height = x2 - x1, y2 - y1

            # Too few pixels across the face and the embedding is noise.
            if min(width, height) < self.min_face_px:
                continue

            quality = self._quality(face)
            if quality < self.min_quality:
                continue

            embedding = face.normed_embedding
            if embedding is None:
                continue

            probes.append(
                FaceProbe(
                    embedding=[float(v) for v in embedding],
                    quality=round(quality, 3),
                    bbox=(x1, y1, x2, y2),
                )
            )
        return probes

    @staticmethod
    def _quality(face) -> float:
        """Crude usability score from detector confidence and head pose.

        A confident detection of a face turned 60° away still yields a poor
        embedding, so penalise yaw and pitch rather than trusting det_score
        alone.
        """
        score = float(getattr(face, "det_score", 0.0))

        pose = getattr(face, "pose", None)
        if pose is None:
            return score

        pitch, yaw, _roll = (abs(float(v)) for v in pose)
        # Full credit within ±15°, falling to zero at ±60°.
        def penalty(angle: float) -> float:
            return float(np.clip((60.0 - angle) / 45.0, 0.0, 1.0))

        return score * penalty(yaw) * penalty(pitch)
