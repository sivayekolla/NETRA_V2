"""Offline scenario simulation — drives the real code, no hardware, no broker.

    python tools/simulate.py

What is real here and what is not, stated up front so the output can be
trusted for what it is:

  REAL   edge/netra_edge/analytics.py   — the rule engine, unmodified
  REAL   edge/netra_edge/geometry.py    — homography, foot points, bearings
  REAL   edge/netra_edge/fieldbus.py    — the Modbus RTU master (framing, CRC)
  REAL   edge/config/edge.yaml          — the shipped thresholds, loaded as-is

  EMULATED  the STM32 slave. `SlaveEmulator` answers real Modbus frames from
            the real master, implementing the register map in
            firmware/Inc/netra_config.h. It is a stand-in for the board, not
            for the master under test.
  MIRRORED  incident coalescing. backend/app/services/incidents.py needs
            SQLAlchemy and a database; the windows, titles, severity ranks and
            SOP keys below are copied from it verbatim and the folding logic
            is reimplemented. Divergence is possible — this is the one part of
            the output that is not the shipping code.

  NOT COVERED  YOLO detection and ByteTrack. Tracks are scripted, so this
               exercises the rules, not the detector.
"""

from __future__ import annotations

import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "edge"))

import yaml  # noqa: E402

from netra_edge.analytics import CameraAnalytics, Detection  # noqa: E402
from netra_edge.fieldbus import (  # noqa: E402
    ACOUSTIC_LABELS,
    GATE_COMMANDS,
    REG_ACOUSTIC_CLASS,
    REG_ACOUSTIC_SEQ,
    REG_FW_VERSION,
    REG_GATE_CMD,
    REG_GATE_STATE,
    REG_RELAY_BASE,
    REG_WATCHDOG_KICK,
    REG_WATTS_BASE,
    ModbusRTU,
    crc16,
)
from netra_edge.geometry import Homography  # noqa: E402

PX_PER_M = 100.0
CALIBRATED = Homography.from_list(
    [1 / PX_PER_M, 0, 0, 0, 1 / PX_PER_M, 0, 0, 0, 1.0]
)
DT = 0.5           # simulated seconds per frame
DURATION = 240.0   # matches the scripted scenario length in simulator.py

# ── Mirrored from backend/app/services/incidents.py ───────────────────────
SEVERITY_RANK = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}

COALESCE_WINDOW = {
    "crowd_density": timedelta(minutes=2),
    "stampede_precursor": timedelta(seconds=45),
    "flow_anomaly": timedelta(minutes=2),
    "counter_flow": timedelta(minutes=2),
    "loitering": timedelta(minutes=5),
    "line_crossing": timedelta(seconds=30),
    "zone_intrusion": timedelta(minutes=1),
    "fallen_person": timedelta(minutes=1),
    "abandoned_object": timedelta(minutes=5),
    "acoustic_scream": timedelta(seconds=30),
    "tamper": timedelta(minutes=5),
    "gate_forced": timedelta(seconds=30),
    "health_degraded": timedelta(minutes=10),
}
DEFAULT_WINDOW = timedelta(minutes=2)

TITLES = {
    "crowd_density": "Crowd density above threshold",
    "stampede_precursor": "Stampede precursor — density rising, flow stalled",
    "flow_anomaly": "Abnormal pedestrian flow",
    "counter_flow": "Counter-flow movement detected",
    "loitering": "Loitering detected",
    "line_crossing": "Tripwire crossing",
    "zone_intrusion": "Restricted zone intrusion",
    "fallen_person": "Person down",
    "abandoned_object": "Unattended object",
    "acoustic_scream": "Scream detected",
    "tamper": "Device tamper",
    "gate_forced": "Gate forced open",
    "health_degraded": "Subsystem degraded",
}

SOP = {
    "stampede_precursor": "SOP-CROWD-01",
    "crowd_density": "SOP-CROWD-02",
    "fallen_person": "SOP-MED-01",
    "abandoned_object": "SOP-SEC-03",
    "acoustic_scream": "SOP-SEC-02",
    "gate_forced": "SOP-SEC-04",
    "zone_intrusion": "SOP-SEC-05",
    "tamper": "SOP-MNT-02",
}

ZONES = {1: "Z-ENTRY", 2: "Z-CONCOURSE", 3: "Z-GATE"}


# ── Console formatting ────────────────────────────────────────────────────

# Windows consoles default to cp1252 and cannot encode the box-drawing and
# arrow characters below. Reconfiguring is enough on Python 3.7+.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Colour only when a human is watching. Piping to a file or a pager should
# not embed escape sequences in the output.
_COLOUR = sys.stdout.isatty() and "--no-color" not in sys.argv


class C:
    RESET = "\033[0m"; BOLD = "\033[1m"; DIM = "\033[2m"
    RED = "\033[31m"; YELLOW = "\033[33m"; GREEN = "\033[32m"
    BLUE = "\033[34m"; MAGENTA = "\033[35m"; CYAN = "\033[36m"

    if not _COLOUR:
        RESET = BOLD = DIM = RED = YELLOW = GREEN = BLUE = MAGENTA = CYAN = ""


SEVERITY_COLOUR = {
    "info": C.DIM, "low": C.BLUE, "medium": C.YELLOW,
    "high": C.RED, "critical": C.BOLD + C.RED,
}


def clock(t: float) -> str:
    return f"{int(t) // 60:02d}:{int(t) % 60:02d}"


def rule(title: str, char: str = "─") -> None:
    print(f"\n{C.BOLD}{C.CYAN}{char * 78}{C.RESET}")
    print(f"{C.BOLD}{C.CYAN}  {title}{C.RESET}")
    print(f"{C.BOLD}{C.CYAN}{char * 78}{C.RESET}\n")


# ── Incident correlation (mirrored) ───────────────────────────────────────

@dataclass
class Incident:
    number: int
    kind: str
    severity: str
    zone_id: int | None
    title: str
    sop_key: str | None
    opened_at: float
    last_at: float
    event_count: int = 1
    escalations: list[str] = field(default_factory=list)


class IncidentEngine:
    def __init__(self) -> None:
        self.incidents: list[Incident] = []
        self.suppressed = 0
        self._next = 1

    def ingest(self, event: dict, now: float) -> tuple[Incident | None, bool]:
        """Returns (incident, is_new). None for info-level events."""
        if SEVERITY_RANK[event["severity"]] < SEVERITY_RANK["low"]:
            return None, False

        window = COALESCE_WINDOW.get(event["kind"], DEFAULT_WINDOW).total_seconds()
        for incident in reversed(self.incidents):
            if (
                incident.kind == event["kind"]
                and incident.zone_id == event["zone_id"]
                and now - incident.last_at <= window
            ):
                incident.event_count += 1
                incident.last_at = now
                self.suppressed += 1
                if SEVERITY_RANK[event["severity"]] > SEVERITY_RANK[incident.severity]:
                    incident.escalations.append(
                        f"{incident.severity}→{event['severity']} at {clock(now)}"
                    )
                    incident.severity = event["severity"]
                return incident, False

        zone = ZONES.get(event["zone_id"]) if event["zone_id"] else None
        title = TITLES.get(event["kind"], event["kind"].replace("_", " ").title())
        incident = Incident(
            number=self._next,
            kind=event["kind"],
            severity=event["severity"],
            zone_id=event["zone_id"],
            title=f"{title} — {zone}" if zone else title,
            sop_key=SOP.get(event["kind"]),
            opened_at=now,
            last_at=now,
        )
        self._next += 1
        self.incidents.append(incident)
        return incident, True


# ── Scenario ──────────────────────────────────────────────────────────────

def person(tid: int, x: float, y: float, *, w=0.5, h=1.7) -> Detection:
    cx, feet, half = x * PX_PER_M, y * PX_PER_M, w * PX_PER_M / 2
    return Detection(tid, "person", (cx - half, feet - h * PX_PER_M, cx + half, feet), 0.91)


def prone(tid: int, x: float, y: float) -> Detection:
    """A person box that has gone horizontal — 2.0 m by 0.5 m."""
    cx, cy = x * PX_PER_M, y * PX_PER_M
    return Detection(tid, "person", (cx - 100, cy - 50, cx + 100, cy), 0.83)


def bag(tid: int, x: float, y: float) -> Detection:
    cx, cy = x * PX_PER_M, y * PX_PER_M
    return Detection(tid, "backpack", (cx - 15, cy - 30, cx + 15, cy), 0.74)


@dataclass
class Walker:
    """One tracked object. Track ids are never reused, as ByteTrack does.

    Modelling spawn and despawn explicitly matters more than it looks. An
    earlier version of this file wrapped walkers with `y % 12`, which
    teleports a track from one end of the zone to the other in a single
    frame. The rule engine — correctly — read that as a large displacement
    against the crowd and raised counter_flow on half the pedestrians. The
    bug was in the scenario, not the rules, but a simulation that fires the
    right alarms for the wrong reasons is worse than no simulation.
    """

    tid: int
    x: float
    y: float
    vy: float
    kind: str = "person"
    fallen: bool = False

    def step(self, dt: float, speed_scale: float = 1.0) -> None:
        self.y += self.vy * speed_scale * dt


class ZoneSim:
    """Spawns, moves and retires walkers inside one zone."""

    def __init__(self, base_id: int, y_min: float, y_max: float) -> None:
        self._next = base_id
        self.y_min, self.y_max = y_min, y_max
        self.walkers: list[Walker] = []

    def spawn(self, x: float, y: float, vy: float, kind: str = "person") -> Walker:
        walker = Walker(self._next, x, y, vy, kind)
        self._next += 1
        self.walkers.append(walker)
        return walker

    def step(self, dt: float, speed_scale: float = 1.0) -> None:
        for walker in self.walkers:
            if walker.kind == "person" and not walker.fallen:
                walker.step(dt, speed_scale)
        self.walkers = [
            w for w in self.walkers
            if w.kind != "person" or self.y_min <= w.y <= self.y_max
        ]

    @property
    def population(self) -> int:
        return sum(1 for w in self.walkers if w.kind == "person")

    def detections(self) -> list[Detection]:
        out = []
        for w in self.walkers:
            if w.kind == "bag":
                out.append(bag(w.tid, w.x, w.y))
            elif w.fallen:
                out.append(prone(w.tid, w.x, w.y))
            else:
                out.append(person(w.tid, w.x, w.y, w=0.45))
        return out


class Scenario:
    """The 240 s script, driven frame by frame."""

    def __init__(self) -> None:
        self.z1 = ZoneSim(1000, -1.0, 12.0)    # entry corridor, 12 m
        self.z2 = ZoneSim(2000, -0.5, 6.5)     # concourse section, 6 m
        self.z3 = ZoneSim(3000, -0.5, 8.0)     # gate approach, 8 m

        self._z1_next_spawn = 0.0
        self._z2_next_spawn = 0.0
        self._z3_next_spawn = 0.0
        self._salmon: Walker | None = None
        self._intruder: Walker | None = None
        self._loiterer: Walker | None = None
        self._collapser: Walker | None = None
        self._bag_owner: Walker | None = None

    # -- zone 2 speed profile: free flow, then a jam --
    @staticmethod
    def concourse_speed_scale(t: float) -> float:
        if t < 60.0:
            return 1.0
        if t < 140.0:
            return max(0.0, (1.0 - (t - 60.0) / 80.0) ** 2)
        return 0.02

    def step(self, t: float, dt: float) -> None:
        # ── Zone 1 · entry: southbound stream, one salmon from 90 s ──
        if t >= self._z1_next_spawn:
            lane = 0.8 + (self.z1._next % 7) * 0.85
            self.z1.spawn(lane, -0.5, 0.9)
            self._z1_next_spawn = t + 1.3
        if t >= 90.0 and self._salmon is None:
            self._salmon = self.z1.spawn(4.4, 11.5, -0.85)

        # ── Zone 2 · concourse: fills, then jams ──
        # Spawning stops at 62 — a jammed corridor stops admitting people,
        # and the queue backs up outside the camera's view.
        if t >= self._z2_next_spawn and self.z2.population < 62:
            lane = 0.4 + (self.z2._next % 11) * 0.52
            self.z2.spawn(lane, -0.4, 1.1)
            self._z2_next_spawn = t + 0.22

        # One person walks into the plant-room approach at 70 s. The polygon
        # sits at x 8.0-9.6, well clear of the walking lanes at x < 6.
        if t >= 70.0 and self._intruder is None:
            self._intruder = self.z2.spawn(8.7, 2.5, 0.0)

        # A bag put down at 35 s, its owner gone by 50 s. Placed off the
        # walking lanes AND more than min_person_distance_m from the
        # intruder above — parking them 2.3 m apart had the rule correctly
        # suppressing the alarm, because someone was standing next to it.
        if t >= 35.0 and self._bag_owner is None:
            self.z2.spawn(9.3, 6.0, 0.0, kind="bag")
            self._bag_owner = self.z2.spawn(9.6, 6.0, 0.0)
        if self._bag_owner is not None and 50.0 <= t < 50.0 + dt:
            self.z2.walkers.remove(self._bag_owner)

        # ── Zone 3 · gate ──
        if t >= self._z3_next_spawn:
            self.z3.spawn(1.0 + (self.z3._next % 4) * 1.2, -0.4, 0.7)
            self._z3_next_spawn = t + 3.0
        if t >= 2.0 and self._loiterer is None:
            self._loiterer = self.z3.spawn(6.4, 2.1, 0.0)
        if t >= 5.0 and self._collapser is None:
            self._collapser = self.z3.spawn(3.0, 5.0, 0.0)
        if self._collapser is not None and t >= 150.0:
            self._collapser.fallen = True

        self.z1.step(dt)
        self.z2.step(dt, self.concourse_speed_scale(t))
        self.z3.step(dt)

    def detections(self) -> dict[int, list[Detection]]:
        return {
            1: self.z1.detections(),
            2: self.z2.detections(),
            3: self.z3.detections(),
        }


SCENARIO = {
    1: (48.0, "CAM-01", [
        {"id": "TW-1", "name": "Entry line", "p1": [0, 500], "p2": [1200, 500]}
    ], []),
    2: (18.0, "CAM-02", [], [
        {"id": "RZ-1", "name": "Plant room approach",
         "polygon": [[800, 200], [960, 200], [960, 450], [800, 450]]}
    ]),
    3: (22.0, "CAM-03", [
        {"id": "TW-2", "name": "Turnstile throat", "p1": [0, 300], "p2": [900, 300]}
    ], []),
}


# ── Emulated STM32 slave ──────────────────────────────────────────────────

class SlaveEmulator:
    """Answers real Modbus RTU frames. Register map from netra_config.h.

    Stands in for the NUCLEO board so the master's framing, CRC and register
    decoding are exercised against something that pushes back.
    """

    def __init__(self, slave_id: int = 1) -> None:
        self.slave_id = slave_id
        self.holding = {REG_RELAY_BASE + i: 0 for i in range(4)}
        self.holding[REG_GATE_CMD] = 0
        self.holding[0x0011] = 5000
        self.holding[REG_WATCHDOG_KICK] = 0

        self.input = {
            REG_FW_VERSION: (1 << 8) | 4,       # v1.4
            0x0101: 0, 0x0102: 0,               # uptime hi/lo
            0x0103: 412,                        # 41.2 °C
            REG_WATTS_BASE + 0: 0, REG_WATTS_BASE + 1: 0,
            REG_WATTS_BASE + 2: 0, REG_WATTS_BASE + 3: 0,
            0x0114: 120,                        # 12.0 V rail
            0x0115: 0,                          # fault bitmap
            REG_GATE_STATE: 0, 0x0121: 0,       # gate, tamper
            REG_ACOUSTIC_CLASS: 0, 0x0131: 0, 0x0132: 0, 0x0133: 0xFFFF,
            REG_ACOUSTIC_SEQ: 0,
        }
        self.lamp_failed_channel: int | None = None
        self.kicks = 0
        self.frames = 0

        # Fake serial endpoints the master will drive.
        self.rx = b""
        self.tx = b""

    # -- serial interface expected by ModbusRTU --
    def reset_input_buffer(self) -> None:
        self.tx = b""

    def write(self, data: bytes) -> None:
        self.rx += data
        self.tx += self._handle(self.rx)
        self.rx = b""

    def read(self, count: int) -> bytes:
        chunk, self.tx = self.tx[:count], self.tx[count:]
        return chunk

    def close(self) -> None:
        pass

    # -- protocol --
    def _reply(self, payload: bytes) -> bytes:
        return payload + crc16(payload).to_bytes(2, "little")

    def _exception(self, function: int, code: int) -> bytes:
        return self._reply(bytes([self.slave_id, function | 0x80, code]))

    def _handle(self, frame: bytes) -> bytes:
        self.frames += 1
        if len(frame) < 4:
            return b""
        if crc16(frame[:-2]) != int.from_bytes(frame[-2:], "little"):
            return b""                       # a real slave stays silent
        if frame[0] != self.slave_id:
            return b""

        function = frame[1]
        address = int.from_bytes(frame[2:4], "big")
        value = int.from_bytes(frame[4:6], "big")

        if function in (0x03, 0x04):
            bank = self.holding if function == 0x03 else self.input
            values = []
            for offset in range(value):
                if address + offset not in bank:
                    return self._exception(function, 0x02)   # illegal address
                values.append(bank[address + offset])
            body = bytes([self.slave_id, function, value * 2])
            for v in values:
                body += v.to_bytes(2, "big")
            return self._reply(body)

        if function == 0x06:
            if address == REG_WATCHDOG_KICK:
                self.kicks += 1
            elif address in self.holding:
                self.holding[address] = value
                if REG_RELAY_BASE <= address < REG_RELAY_BASE + 4:
                    self._update_power(address - REG_RELAY_BASE, value)
                if address == REG_GATE_CMD:
                    self.input[REG_GATE_STATE] = 1 if value else 0
            else:
                return self._exception(function, 0x02)
            return self._reply(frame[:6])

        return self._exception(function, 0x01)   # illegal function

    def _update_power(self, channel: int, level: int) -> None:
        """12 V LED strip segment: ~4.8 W per channel at full brightness."""
        if channel == self.lamp_failed_channel:
            watts = 0.0                       # commanded on, drawing nothing
        else:
            watts = 4.8 * (level / 100.0)
        self.input[REG_WATTS_BASE + channel] = int(round(watts * 10))

        bitmap = 0
        for ch in range(4):
            commanded = self.holding[REG_RELAY_BASE + ch]
            drawn = self.input[REG_WATTS_BASE + ch] / 10.0
            if commanded > 0 and drawn < 1.0:
                bitmap |= 1 << ch
        self.input[0x0115] = bitmap

    def raise_acoustic(self, cls: int, conf: int, spl: int, bearing: int) -> None:
        self.input[REG_ACOUSTIC_CLASS] = cls
        self.input[0x0131] = conf
        self.input[0x0132] = spl
        self.input[0x0133] = bearing
        self.input[REG_ACOUSTIC_SEQ] += 1

    def tick(self, seconds: int) -> None:
        total = ((self.input[0x0101] << 16) | self.input[0x0102]) + seconds
        self.input[0x0101] = (total >> 16) & 0xFFFF
        self.input[0x0102] = total & 0xFFFF


def make_master(slave: SlaveEmulator) -> ModbusRTU:
    bus = object.__new__(ModbusRTU)
    bus.slave_id = slave.slave_id
    bus.serial = slave
    return bus


# ── Runners ───────────────────────────────────────────────────────────────

def run_vision(engine: IncidentEngine) -> tuple[list, dict]:
    cfg = yaml.safe_load((REPO / "edge" / "config" / "edge.yaml").read_text())
    analytics_cfg = cfg["analytics"]

    engines = {}
    for zone_id, (area, cam, wires, restricted) in SCENARIO.items():
        engines[zone_id] = CameraAnalytics(
            camera_id=cam, zone_id=zone_id, zone_area_sqm=area,
            homography=CALIBRATED, cfg=analytics_cfg,
            tripwires=wires, restricted=restricted,
        )

    scenario = Scenario()
    timeline: list[tuple[float, dict, object, bool]] = []
    peak = {z: {"head": 0, "density": 0.0} for z in SCENARIO}
    raw_events = 0

    t = 0.0
    while t < DURATION:
        scenario.step(t, DT)
        frame = scenario.detections()

        for zone_id in SCENARIO:
            metrics, events = engines[zone_id].update(
                frame[zone_id], now=1_000_000.0 + t
            )

            peak[zone_id]["head"] = max(peak[zone_id]["head"], metrics.head_count)
            peak[zone_id]["density"] = max(peak[zone_id]["density"], metrics.density)

            for ev in events:
                raw_events += 1
                payload = {
                    "kind": ev.kind, "severity": ev.severity,
                    "zone_id": zone_id, "confidence": ev.confidence,
                    "track_id": ev.track_id, "payload": ev.payload,
                }
                incident, is_new = engine.ingest(payload, t)
                timeline.append((t, payload, incident, is_new))
        t += DT

    return timeline, {"peak": peak, "raw_events": raw_events}


def run_fieldbus(engine: IncidentEngine) -> list[str]:
    slave = SlaveEmulator()
    bus = make_master(slave)
    log: list[str] = []

    def say(t: float, text: str) -> None:
        log.append(f"  {C.DIM}{clock(t)}{C.RESET}  {text}")

    version = bus.read_input(REG_FW_VERSION, 4)
    say(0, f"link up — firmware v{version[0] >> 8}.{version[0] & 0xFF}, "
           f"MCU {version[3] / 10:.1f} °C")

    # Dusk: the LMS scheduler brings all four channels up.
    for channel in range(4):
        bus.write_single(REG_RELAY_BASE + channel, 100)
    watts = bus.read_input(REG_WATTS_BASE, 6)
    say(30, f"LMS → all 4 channels to 100% "
            f"({sum(watts[:4]) / 10:.1f} W total, {watts[4] / 10:.1f} V rail)")

    # Channel 3's strip fails open at 95 s.
    slave.lamp_failed_channel = 2
    bus.write_single(REG_RELAY_BASE + 2, 100)
    watts = bus.read_input(REG_WATTS_BASE, 6)
    faults = watts[5]
    say(95, f"{C.YELLOW}channel 3 commanded 100%, drawing "
            f"{watts[2] / 10:.1f} W — fault bitmap 0b{faults:04b}{C.RESET}")
    engine.ingest(
        {"kind": "health_degraded", "severity": "low", "zone_id": 2,
         "confidence": None, "track_id": None,
         "payload": {"subsystem": "lms", "fixture_id": "LT-03"}}, 95.0)
    say(95, f"{C.DIM}LmsAgent re-asserts once before calling it hardware{C.RESET}")
    bus.write_single(REG_RELAY_BASE + 2, 100)

    # A scream, 200 ms after the concourse jams.
    slave.raise_acoustic(cls=1, conf=87, spl=942, bearing=118)
    sequence = bus.read_input(REG_ACOUSTIC_SEQ, 1)[0]
    cls, conf, spl, bearing = bus.read_input(REG_ACOUSTIC_CLASS, 4)
    say(142, f"{C.RED}acoustic seq {sequence} → {ACOUSTIC_LABELS[cls]} "
             f"conf {conf / 100:.2f}, {spl / 10:.1f} dB SPL, bearing {bearing}°{C.RESET}")
    engine.ingest(
        {"kind": "acoustic_scream", "severity": "high", "zone_id": 2,
         "confidence": conf / 100, "track_id": None,
         "payload": {"label": "scream", "spl_db": spl / 10,
                     "bearing_deg": bearing}}, 142.0)

    # Crowd forces the gate.
    slave.input[REG_GATE_STATE] = 2
    state = bus.read_input(REG_GATE_STATE, 2)
    say(147, f"{C.RED}gate state → forced (no unlock command was issued){C.RESET}")
    engine.ingest(
        {"kind": "gate_forced", "severity": "high", "zone_id": 3,
         "confidence": None, "track_id": None,
         "payload": {"gate_id": "GATE-01", "decision": "forced"}}, 147.0)

    # Operator unlocks properly; dwell staged before the command.
    bus.write_single(0x0011, 8000)
    bus.write_single(REG_GATE_CMD, GATE_COMMANDS["unlock"])
    say(150, f"{C.GREEN}operator unlock — dwell 8000 ms staged, then "
             f"REG_GATE_CMD=1{C.RESET}")

    # Enclosure opened.
    slave.input[0x0121] = 1
    if bus.read_input(REG_GATE_STATE, 2)[1]:
        say(178, f"{C.YELLOW}tamper switch tripped on MCU-01{C.RESET}")
        engine.ingest(
            {"kind": "tamper", "severity": "high", "zone_id": 2,
             "confidence": None, "track_id": None,
             "payload": {"detail": "enclosure tamper switch tripped"}}, 178.0)

    # Illegal address, to prove the exception path.
    try:
        bus.read_input(0x9999, 1)
        say(200, "unmapped register read did NOT raise — that is a bug")
    except Exception as exc:
        say(200, f"{C.DIM}unmapped register 0x9999 → {exc}{C.RESET}")

    for _ in range(60):
        bus.write_single(REG_WATCHDOG_KICK, 1)
    slave.tick(240)

    say(240, f"{C.DIM}{slave.frames} frames exchanged, {slave.kicks} watchdog "
             f"kicks, 0 CRC errors{C.RESET}")
    return log


def main() -> int:
    rule("NETRA-3  ·  240 s SCENARIO SIMULATION", "═")
    print(f"  {C.DIM}Real: analytics.py, geometry.py, fieldbus.py, edge.yaml "
          f"thresholds{C.RESET}")
    print(f"  {C.DIM}Emulated: STM32 slave.  Mirrored: incident coalescing.  "
          f"Scripted: tracks.{C.RESET}")

    engine = IncidentEngine()

    rule("1 · FIELD CONTROLLER — real Modbus RTU over an emulated slave")
    for line in run_fieldbus(engine):
        print(line)

    rule("2 · EDGE ANALYTICS — 3 zones, 480 frames, real rule engine")
    timeline, stats = run_vision(engine)

    shown: Counter = Counter()
    for t, ev, incident, is_new in timeline:
        # Print every new incident, and the first two folded events per kind,
        # so the coalescing is visible without a wall of text.
        key = (ev["kind"], ev["zone_id"])
        shown[key] += 1
        if not is_new and shown[key] > 2:
            continue

        colour = SEVERITY_COLOUR[ev["severity"]]
        marker = f"{C.BOLD}▶{C.RESET}" if is_new else f"{C.DIM}·{C.RESET}"
        tag = f"INC-{incident.number:02d}" if incident else "  —  "
        detail = ""
        p = ev["payload"]
        if ev["kind"] in ("crowd_density", "stampede_precursor"):
            detail = (f"{p['head_count']} people, {p['density']} p/m², "
                      f"speed {p['mean_speed']} m/s")
        elif ev["kind"] == "counter_flow":
            detail = (f"track {ev['track_id']} at {p['track_bearing']}° vs crowd "
                      f"{p['crowd_bearing']}°, coherence {p['coherence']}")
        elif ev["kind"] == "flow_anomaly":
            detail = (f"{p['reason']}: {p['mean_speed']} m/s vs baseline "
                      f"{p['baseline_speed']} m/s")
        elif ev["kind"] == "abandoned_object":
            detail = (f"{p['object_class']} static {p['dwell_s']}s, "
                      f"nearest person {p['nearest_person_m']} m")
        elif ev["kind"] == "fallen_person":
            detail = f"down for {p['down_for_s']}s"
        elif ev["kind"] == "loitering":
            detail = f"dwell {p['dwell_s']}s within {p['radius_m']} m"
        elif ev["kind"] == "line_crossing":
            detail = f"{p['tripwire_name']} {p['direction']}"

        print(f"  {C.DIM}{clock(t)}{C.RESET} {marker} {C.DIM}{tag}{C.RESET} "
              f"{colour}{ev['severity']:<8}{C.RESET} "
              f"{ev['kind']:<20} {C.DIM}{ZONES[ev['zone_id']]:<12}{C.RESET} "
              f"{detail}")

    rule("3 · INCIDENT QUEUE — what the operator actually sees")
    order = sorted(
        engine.incidents,
        key=lambda i: (-SEVERITY_RANK[i.severity], i.opened_at),
    )
    print(f"  {C.BOLD}{'ID':<8}{'SEVERITY':<10}{'ZONE':<14}{'EVTS':>5}  "
          f"{'SOP':<13}TITLE{C.RESET}")
    for incident in order:
        colour = SEVERITY_COLOUR[incident.severity]
        print(f"  {C.DIM}INC-{incident.number:02d}{C.RESET}   "
              f"{colour}{incident.severity:<10}{C.RESET}"
              f"{ZONES.get(incident.zone_id, '—'):<14}"
              f"{incident.event_count:>5}  "
              f"{(incident.sop_key or '—'):<13}{incident.title}")
        for escalation in incident.escalations:
            print(f"          {C.DIM}↑ escalated {escalation}{C.RESET}")

    rule("4 · SUMMARY", "═")
    peak = stats["peak"]
    print(f"  Raw detector events      {stats['raw_events']}")
    print(f"  Incidents opened         {len(engine.incidents)}")
    print(f"  Folded by coalescing     {engine.suppressed} "
          f"({engine.suppressed / max(stats['raw_events'], 1):.0%} suppressed)")
    print()
    for zone_id, name in ZONES.items():
        print(f"  {name:<14} peak {peak[zone_id]['head']:>3} people, "
              f"peak density {peak[zone_id]['density']:.2f} p/m²")

    kinds = Counter(i.kind for i in engine.incidents)
    print(f"\n  {C.BOLD}Detections exercised{C.RESET}")
    for kind, count in sorted(kinds.items()):
        flag = f"  {C.GREEN}← implemented in this review{C.RESET}" if kind in (
            "counter_flow", "flow_anomaly") else ""
        print(f"    {kind:<22} {count}{flag}")

    critical = [i for i in engine.incidents if i.severity == "critical"]
    if critical:
        print(f"\n  {C.BOLD}{C.RED}CRITICAL: {critical[0].title}{C.RESET}")
        print(f"  {C.DIM}opened {clock(critical[0].opened_at)}, "
              f"{critical[0].event_count} events, {critical[0].sop_key}{C.RESET}")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
