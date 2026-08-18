"""Site simulator — drives the whole system with no hardware attached.

Publishes exactly what a real edge node and STM32 controller would: zone
metrics, detector events, acoustic classifications, relay telemetry and gate
decisions. Use it to demo the ICCC console, to load-test the backend, or to
develop the frontend before the cameras are installed.

It runs a scripted scenario so a demo hits the interesting states on cue:

    t+0s    normal footfall in all three zones
    t+45s   concourse crowd builds
    t+90s   flow stalls while density keeps climbing → stampede precursor
    t+150s  responders dispatched, crowd disperses
    t+180s  a bag is left in the entry corridor
    t+210s  scream detected at the gate
    t+240s  loop back to normal

Run it with --chaos to add random device dropouts and lamp faults instead.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import random
import ssl
import time
from datetime import datetime, timezone

import aiomqtt
import orjson

from netra_edge.runtime import run_async

log = logging.getLogger("netra-sim")

SITE = "NETRA-3-DEMO"

ZONES = {
    1: {"name": "Entry Corridor", "area": 48.0, "baseline": 8, "camera": "CAM-01"},
    2: {"name": "Main Concourse", "area": 180.0, "baseline": 40, "camera": "CAM-02"},
    3: {"name": "Access Gate", "area": 22.0, "baseline": 5, "camera": "CAM-03"},
}

CYCLE_SECONDS = 240


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Simulator:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.t0 = time.time()
        self.client: aiomqtt.Client | None = None
        self._fired: set[str] = set()

    @property
    def phase(self) -> float:
        """Seconds into the current scenario cycle."""
        return (time.time() - self.t0) % CYCLE_SECONDS

    def _once(self, key: str, window: tuple[float, float]) -> bool:
        """True the first time we enter a scenario window this cycle."""
        cycle = int((time.time() - self.t0) // CYCLE_SECONDS)
        tag = f"{cycle}:{key}"
        if window[0] <= self.phase < window[1] and tag not in self._fired:
            self._fired.add(tag)
            return True
        return False

    async def publish(self, topic: str, payload: dict) -> None:
        assert self.client is not None
        await self.client.publish(topic, orjson.dumps(payload), qos=1)

    # ── Crowd model ────────────────────────────────────────────

    def crowd_state(self, zone_id: int) -> tuple[int, float, float]:
        """Return (head_count, density, mean_speed) for a zone right now."""
        zone = ZONES[zone_id]
        phase = self.phase
        baseline = zone["baseline"]

        # Gentle sinusoidal footfall so the graphs are never flat.
        wobble = 1.0 + 0.25 * math.sin(phase / 12.0)
        count = baseline * wobble
        speed = 1.25 + random.uniform(-0.15, 0.15)

        if zone_id == 2:
            if 45 <= phase < 90:
                # Crowd building.
                ramp = (phase - 45) / 45.0
                count = baseline * (1 + 9 * ramp)
                speed = 1.25 - 0.6 * ramp
            elif 90 <= phase < 150:
                # Dense and stalling — the precursor window.
                ramp = (phase - 90) / 60.0
                count = baseline * (10 + 4 * ramp)
                speed = max(0.08, 0.65 - 0.6 * ramp)
            elif 150 <= phase < 190:
                # Dispersing after dispatch.
                ramp = (phase - 150) / 40.0
                count = baseline * (14 - 13 * ramp)
                speed = 0.1 + 1.2 * ramp

        count = max(0, int(count + random.uniform(-2, 2)))
        density = round(count / zone["area"], 3)
        return count, density, round(max(speed, 0.02), 2)

    # ── Publishers ─────────────────────────────────────────────

    async def tick_metrics(self) -> None:
        for zone_id, zone in ZONES.items():
            count, density, speed = self.crowd_state(zone_id)

            await self.publish(
                f"netra/{SITE}/edge/EDGE-01/metrics",
                {
                    "at": now_iso(),
                    "zone_id": zone_id,
                    "head_count": count,
                    "density": density,
                    "flow_in": random.randint(0, 4),
                    "flow_out": random.randint(0, 4),
                    "mean_speed": speed,
                    "flow_bearing": random.randint(0, 359),
                },
            )

            # Density alarms follow the same thresholds as the seeded zones.
            if density >= 3.0 and speed < 0.25:
                if self._once(f"stampede-{zone_id}", (90, 150)):
                    await self.event(
                        "stampede_precursor", "critical", zone_id,
                        {
                            "camera_id": zone["camera"],
                            "head_count": count,
                            "density": density,
                            "mean_speed": speed,
                            "trend": "rising",
                        },
                        confidence=0.92,
                    )
            elif density >= 2.5:
                if self._once(f"density-{zone_id}", (45, 90)):
                    await self.event(
                        "crowd_density", "medium", zone_id,
                        {
                            "camera_id": zone["camera"],
                            "head_count": count,
                            "density": density,
                            "mean_speed": speed,
                        },
                    )

    async def event(
        self,
        kind: str,
        severity: str,
        zone_id: int,
        payload: dict,
        confidence: float | None = None,
        track_id: int | None = None,
    ) -> None:
        await self.publish(
            f"netra/{SITE}/edge/EDGE-01/event",
            {
                "at": now_iso(),
                "kind": kind,
                "severity": severity,
                "zone_id": zone_id,
                "confidence": confidence,
                "track_id": track_id,
                "payload": payload,
            },
        )
        log.info("event %s (%s) zone %s", kind, severity, zone_id)

    async def tick_scenario(self) -> None:
        if self._once("abandoned", (180, 185)):
            await self.event(
                "abandoned_object", "high", 1,
                {
                    "camera_id": "CAM-01",
                    "object_class": "backpack",
                    "dwell_s": 64.0,
                    "nearest_person_m": 5.8,
                },
                confidence=0.81, track_id=random.randint(100, 999),
            )

        if self._once("scream", (210, 215)):
            await self.publish(
                f"netra/{SITE}/mcu/MCU-01/acoustic",
                {
                    "at": now_iso(),
                    "label": "scream",
                    "confidence": 0.87,
                    "spl_db": 92.4,
                    "bearing_deg": 137,
                },
            )
            log.info("acoustic scream published")

        if self._once("loiter", (120, 125)):
            await self.event(
                "loitering", "low", 3,
                {"camera_id": "CAM-03", "dwell_s": 143.0, "radius_m": 1.7},
                track_id=random.randint(100, 999),
            )

        if self._once("intrusion", (60, 65)):
            await self.event(
                "zone_intrusion", "high", 2,
                {
                    "camera_id": "CAM-02",
                    "restricted_id": "RZ-1",
                    "restricted_name": "Plant room approach",
                },
                confidence=0.88, track_id=random.randint(100, 999),
            )

    async def tick_health(self) -> None:
        offline = self.args.chaos and random.random() < 0.02
        if offline:
            log.info("chaos: skipping EDGE-01 health report")
            return

        await self.publish(
            f"netra/{SITE}/edge/EDGE-01/health",
            {
                "at": now_iso(),
                "cpu_pct": round(random.uniform(35, 78), 1),
                "mem_pct": round(random.uniform(40, 65), 1),
                "gpu_pct": round(random.uniform(55, 92), 1),
                "temp_c": round(random.uniform(48, 71), 1),
                "disk_pct": round(random.uniform(30, 55), 1),
                "fps": round(random.uniform(11.0, 12.5), 2),
                "dropped_frames": random.randint(0, 3),
                "uptime_s": int(time.time() - self.t0),
            },
        )

        await self.publish(
            f"netra/{SITE}/mcu/MCU-01/health",
            {
                "at": now_iso(),
                "cpu_pct": round(random.uniform(8, 22), 1),
                "temp_c": round(random.uniform(31, 44), 1),
                "uptime_s": int(time.time() - self.t0),
                "extra": {"fw_slot": "A", "fw_version": "1.0.0"},
            },
        )

    async def tick_mcu(self) -> None:
        # After dusk the LMS scheduler will have driven these on; report
        # plausible power draw, and occasionally a dead lamp under chaos.
        relays = []
        for channel, watts in ((1, 72), (2, 144), (3, 144), (4, 100)):
            level = 100
            failed = self.args.chaos and random.random() < 0.01
            relays.append(
                {
                    "channel": channel,
                    "level": level,
                    "watts": 0.0 if failed else round(watts * random.uniform(0.95, 1.03), 1),
                    "voltage": round(random.uniform(228, 236), 1),
                }
            )
            if failed:
                log.info("chaos: lamp on channel %s reporting no load", channel)

        await self.publish(
            f"netra/{SITE}/mcu/MCU-01/telemetry",
            {
                "at": now_iso(),
                "relays": relays,
                "tamper": bool(self.args.chaos and random.random() < 0.005),
                "mains_ok": True,
            },
        )

    async def tick_gate(self) -> None:
        if random.random() > 0.15:
            return

        decision = random.choices(
            ["granted", "denied", "tailgate"], weights=[80, 18, 2]
        )[0]
        await self.publish(
            f"netra/{SITE}/mcu/MCU-01/gate",
            {
                "at": now_iso(),
                "gate_id": "GATE-01",
                "decision": decision,
                "reason": "simulated presentation",
            },
        )

    # ── Main loop ──────────────────────────────────────────────

    async def run(self) -> None:
        tls = None
        if self.args.tls:
            tls = ssl.create_default_context(cafile=self.args.ca_cert)
            tls.check_hostname = False

        async with aiomqtt.Client(
            hostname=self.args.host,
            port=self.args.port,
            username=self.args.username or None,
            password=self.args.password or None,
            tls_context=tls,
            identifier="netra-simulator",
        ) as client:
            self.client = client
            log.info(
                "simulator connected to %s:%s — %ss scenario cycle",
                self.args.host, self.args.port, CYCLE_SECONDS,
            )

            last_health = last_mcu = 0.0

            while True:
                await self.tick_metrics()
                await self.tick_scenario()

                now = time.time()
                if now - last_health >= 10:
                    last_health = now
                    await self.tick_health()
                if now - last_mcu >= 15:
                    last_mcu = now
                    await self.tick_mcu()
                    await self.tick_gate()

                await asyncio.sleep(1.0)


def cli() -> None:
    parser = argparse.ArgumentParser(description="NETRA-3 site simulator")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=1883)
    parser.add_argument("--username", default="netra_edge")
    parser.add_argument("--password", default="")
    parser.add_argument("--tls", action="store_true")
    parser.add_argument("--ca-cert", default="../infra/certs/ca.crt")
    parser.add_argument(
        "--chaos", action="store_true",
        help="inject random dropouts, lamp faults and tamper events",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s"
    )

    try:
        run_async(Simulator(args).run())
    except KeyboardInterrupt:
        log.info("simulator stopped")


if __name__ == "__main__":
    cli()
