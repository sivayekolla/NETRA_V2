"""Person and object detection with built-in ByteTrack association.

Ultralytics ships ByteTrack, so detection and tracking are one call. On a
Jetson, point `engine` at an exported TensorRT INT8 engine — it's roughly
3x the throughput of the PyTorch weights at the same accuracy for this
class set.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from netra_edge.analytics import Detection

log = logging.getLogger(__name__)


class Detector:
    def __init__(self, cfg: dict) -> None:
        from ultralytics import YOLO

        engine = cfg.get("engine")
        weights = cfg["weights"]

        # Prefer the TensorRT engine when it's been exported for this box.
        if engine and Path(engine).exists():
            model_path, self.backend = engine, "tensorrt"
        else:
            model_path, self.backend = weights, "pytorch"
            if engine:
                log.warning(
                    "TensorRT engine %s not found, falling back to %s "
                    "(expect roughly a third of the throughput)",
                    engine, weights,
                )

        self.model = YOLO(model_path)
        self.conf = cfg["conf_threshold"]
        self.iou = cfg["iou_threshold"]
        self.stride = max(1, int(cfg.get("stride", 1)))

        # class id → our label
        self.class_map = {v: k for k, v in cfg["classes"].items()}
        self.class_ids = sorted(self.class_map)

        self._frame_index = 0
        self._last: list[Detection] = []

        log.info("detector ready: %s via %s", model_path, self.backend)

    def should_run(self) -> bool:
        return self._frame_index % self.stride == 0

    def __call__(self, frame: np.ndarray) -> list[Detection]:
        """Detect and track. On skipped frames returns the previous result."""
        self._frame_index += 1

        if not self.should_run():
            return self._last

        results = self.model.track(
            frame,
            persist=True,
            conf=self.conf,
            iou=self.iou,
            classes=self.class_ids,
            tracker="bytetrack.yaml",
            verbose=False,
        )

        detections: list[Detection] = []
        if not results:
            self._last = detections
            return detections

        boxes = results[0].boxes
        if boxes is None or boxes.id is None:
            # Detections without track ids happen on the first frame or when
            # every box falls below the tracker's init threshold.
            self._last = detections
            return detections

        xyxy = boxes.xyxy.cpu().numpy()
        ids = boxes.id.cpu().numpy().astype(int)
        clss = boxes.cls.cpu().numpy().astype(int)
        confs = boxes.conf.cpu().numpy()

        for bbox, tid, cls_id, conf in zip(xyxy, ids, clss, confs):
            name = self.class_map.get(int(cls_id))
            if name is None:
                continue
            detections.append(
                Detection(
                    track_id=int(tid),
                    cls_name=name,
                    bbox=(float(bbox[0]), float(bbox[1]),
                          float(bbox[2]), float(bbox[3])),
                    confidence=float(conf),
                )
            )

        self._last = detections
        return detections
