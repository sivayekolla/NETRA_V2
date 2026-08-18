"""Edge node entry point.

Starts one pipeline per camera plus the MQTT publisher and a health reporter,
and shuts all of them down cleanly on SIGTERM.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import time
from pathlib import Path

import psutil
import yaml

from netra_edge.detect import Detector
from netra_edge.fieldbus import FieldController
from netra_edge.frs import FaceWorker
from netra_edge.pipeline import CameraPipeline
from netra_edge.publisher import Publisher
from netra_edge.runtime import run_async

log = logging.getLogger("netra-edge")


def load_config(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


async def report_health(
    publisher: Publisher,
    pipelines: list[CameraPipeline],
    stop: asyncio.Event,
    interval: int,
) -> None:
    started = time.time()

    while not stop.is_set():
        per_camera = [p.stats for p in pipelines]

        publisher.publish_health(
            {
                "cpu_pct": psutil.cpu_percent(interval=None),
                "mem_pct": psutil.virtual_memory().percent,
                "disk_pct": psutil.disk_usage("/").percent,
                "temp_c": _cpu_temp(),
                "uptime_s": int(time.time() - started),
                "fps": round(
                    sum(c["fps"] for c in per_camera) / max(len(per_camera), 1), 2
                ),
                "dropped_frames": sum(c["dropped_frames"] for c in per_camera),
                "extra": {
                    "cameras": per_camera,
                    "mqtt_connected": publisher.connected,
                    "backlog": publisher.backlog,
                },
            }
        )

        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass


def _cpu_temp() -> float | None:
    try:
        temps = psutil.sensors_temperatures()
    except (AttributeError, NotImplementedError):
        return None

    for key in ("thermal_zone0", "coretemp", "cpu_thermal"):
        if key in temps and temps[key]:
            return round(temps[key][0].current, 1)
    return None


async def run(config_path: Path) -> None:
    cfg = load_config(config_path)
    node = cfg["node"]

    publisher = Publisher(cfg["mqtt"], node["site_id"], node["device_id"])
    detector = Detector(cfg["detector"])

    face_worker = None
    if cfg["frs"]["enabled"]:
        face_worker = FaceWorker(cfg["frs"])
        log.info("FRS enabled on camera %s", cfg["frs"]["camera"])
    else:
        log.info("FRS disabled")

    pipelines = [
        CameraPipeline(
            camera=camera,
            cfg=cfg,
            publisher=publisher,
            detector=detector,
            face_worker=(
                face_worker if camera["id"] == cfg["frs"].get("camera") else None
            ),
        )
        for camera in cfg["cameras"]
    ]

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            # Windows doesn't support add_signal_handler for SIGTERM.
            signal.signal(sig, lambda *_: stop.set())

    tasks = [
        asyncio.create_task(publisher.run(stop), name="publisher"),
        asyncio.create_task(
            report_health(
                publisher, pipelines, stop, cfg["health"]["interval_seconds"]
            ),
            name="health",
        ),
        *[
            asyncio.create_task(p.run(stop), name=f"pipeline:{p.camera_id}")
            for p in pipelines
        ],
    ]

    # The field controller is optional: a node with cameras but no RS-485 is a
    # valid deployment, and so is a node that only fronts the MCU.
    fieldbus_cfg = cfg.get("fieldbus", {})
    if fieldbus_cfg.get("enabled"):
        controller = FieldController(fieldbus_cfg, cfg["mqtt"], node["site_id"])
        tasks.append(asyncio.create_task(controller.run(stop), name="fieldbus"))
        log.info(
            "field controller %s on %s",
            fieldbus_cfg["device_id"],
            fieldbus_cfg["port"],
        )
    else:
        log.info("field controller disabled")

    log.info(
        "edge node %s up with %s camera(s)", node["device_id"], len(pipelines)
    )

    await stop.wait()
    log.info("shutting down")

    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    log.info("stopped")


def cli() -> None:
    parser = argparse.ArgumentParser(description="NETRA-3 edge node")
    parser.add_argument(
        "--config", type=Path, default=Path("config/edge.yaml"),
        help="path to the edge configuration file",
    )
    parser.add_argument(
        "--log-level", default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )

    if not args.config.exists():
        parser.error(f"no such config file: {args.config}")

    run_async(run(args.config))


if __name__ == "__main__":
    cli()
