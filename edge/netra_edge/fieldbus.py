"""Modbus RTU master for the STM32 field controller — interface I-08.

The firmware implements a complete Modbus RTU slave and the backend has
handlers for everything it produces (`_on_acoustic`, `_on_mcu_telemetry`,
`_on_gate` in `backend/app/services/mqtt.py`). Nothing joined the two: the
edge node opened cameras and published its own analytics, and the entire
field controller — acoustic events, relay power, gate decisions, tamper —
was unreachable outside `simulator.py`. This module is that missing wire.

Direction of travel
-------------------
    uplink    MCU registers → poll → MQTT netra/<site>/mcu/<device>/<channel>
    downlink  MQTT netra/<site>/cmd/<device>/<action> → register write

Polling contract, from `docs/12_ICD.md` §5: poll the acoustic sequence
register at 1 Hz and read the event block only when it advances, so a quiet
site costs one 8-byte frame per second. Any valid frame also resets the
controller's 30 s link timeout, which is why the watchdog kick rides along
with the poll rather than running on its own timer — if polling stops, the
controller *should* fall back to its configured fail mode.

Modbus is implemented here rather than pulled from pymodbus. The wire format
is four function codes and a CRC, the firmware's slave side is hand-rolled in
`netra_modbus.c`, and having both halves visible in the tree is worth more
than the dependency saves — particularly for the framing quirks, which are
where RTU implementations disagree.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import ssl
from datetime import datetime, timezone

# aiomqtt, orjson and pyserial are imported at the point of use rather than
# here. The Modbus half of this module is pure protocol — CRC, framing, byte
# order — and keeping it importable without the transport stack means it can
# be unit-tested against recorded frames on a machine with nothing installed.
# Annotations below are strings (`from __future__ import annotations`), so
# naming aiomqtt in a signature costs no import.

log = logging.getLogger(__name__)

# ── Register map. Mirrors firmware/Inc/netra_config.h §register map. ──────
REG_RELAY_BASE = 0x0000
REG_GATE_CMD = 0x0010
REG_GATE_UNLOCK_MS = 0x0011
REG_WATCHDOG_KICK = 0x0020
REG_FW_VERSION = 0x0100
REG_WATTS_BASE = 0x0110
REG_GATE_STATE = 0x0120
REG_ACOUSTIC_CLASS = 0x0130
REG_ACOUSTIC_SEQ = 0x0134

RELAY_COUNT = 4

# Firmware acoustic_class_t order. 'glass' is published as 'glass_break'
# because that is the label the backend's kind_map expects.
ACOUSTIC_LABELS = ["ambient", "scream", "glass_break", "impact"]

GATE_STATES = {0: "locked", 1: "unlocked", 2: "forced"}

# Gate command register values, from write_holding() in netra_modbus.c.
GATE_COMMANDS = {"lock": 0, "unlock": 1, "hold_open": 2}


class ModbusError(Exception):
    """A transaction failed: timeout, bad CRC, or an exception response."""


def crc16(data: bytes) -> int:
    """Modbus CRC-16, polynomial 0xA001 reflected.

    Byte-for-byte the same algorithm as crc16() in netra_modbus.c.
    """
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


class ModbusRTU:
    """Blocking RTU master. Call it from a worker thread, not the loop."""

    def __init__(
        self, port: str, *, baudrate: int, slave_id: int, timeout: float
    ) -> None:
        import serial   # imported here so the module loads without pyserial

        self.slave_id = slave_id
        self.serial = serial.Serial(
            port=port,
            baudrate=baudrate,
            bytesize=8,
            parity="N",
            stopbits=1,
            timeout=timeout,
            write_timeout=timeout,
        )

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.serial.close()

    def _transact(self, pdu: bytes, expect: int) -> bytes:
        """Send one PDU and read back `expect` payload bytes.

        `expect` excludes the address, function code and CRC. RTU has no
        length field on the wire, so the master has to know the reply size
        from the request it made — which it always does.
        """
        frame = bytes([self.slave_id]) + pdu
        frame += crc16(frame).to_bytes(2, "little")

        self.serial.reset_input_buffer()
        self.serial.write(frame)

        header = self.serial.read(2)
        if len(header) < 2:
            raise ModbusError(f"timeout waiting for slave {self.slave_id}")

        address, function = header[0], header[1]
        if address != self.slave_id:
            raise ModbusError(f"reply from slave {address}, expected {self.slave_id}")

        if function & 0x80:
            # Exception response: one code byte, then the CRC.
            code = self.serial.read(1)
            self.serial.read(2)
            raise ModbusError(
                f"slave exception 0x{code[0]:02X} on function 0x{function & 0x7F:02X}"
                if code else "truncated exception response"
            )

        body = self.serial.read(expect)
        received_crc = self.serial.read(2)
        if len(body) < expect or len(received_crc) < 2:
            raise ModbusError("truncated response")

        if crc16(header + body) != int.from_bytes(received_crc, "little"):
            raise ModbusError("CRC mismatch — check termination and baud rate")

        return body

    def _read_registers(self, function: int, address: int, count: int) -> list[int]:
        pdu = bytes([function]) + address.to_bytes(2, "big") + count.to_bytes(2, "big")
        # Reply payload is a byte-count field plus two bytes per register.
        body = self._transact(pdu, 1 + count * 2)
        if body[0] != count * 2:
            raise ModbusError(f"expected {count * 2} data bytes, slave said {body[0]}")
        return [
            int.from_bytes(body[1 + 2 * i : 3 + 2 * i], "big") for i in range(count)
        ]

    def read_holding(self, address: int, count: int = 1) -> list[int]:
        return self._read_registers(0x03, address, count)

    def read_input(self, address: int, count: int = 1) -> list[int]:
        return self._read_registers(0x04, address, count)

    def write_single(self, address: int, value: int) -> None:
        pdu = (
            bytes([0x06])
            + address.to_bytes(2, "big")
            + (value & 0xFFFF).to_bytes(2, "big")
        )
        # A correct slave echoes the request back verbatim.
        echo = self._transact(pdu, 4)
        if echo[:2] != address.to_bytes(2, "big"):
            raise ModbusError("write echo did not match the requested address")


class FieldController:
    """Polls one MCU and bridges it to MQTT in both directions."""

    def __init__(self, cfg: dict, mqtt_cfg: dict, site_id: str) -> None:
        self.cfg = cfg
        self.mqtt_cfg = mqtt_cfg
        self.site_id = site_id
        self.device_id = cfg["device_id"]
        self.poll_interval = cfg.get("poll_interval", 1.0)

        self.bus: ModbusRTU | None = None
        self._last_acoustic_seq: int | None = None
        self._last_gate_state: int | None = None
        self._consecutive_failures = 0

    # ── Topics ─────────────────────────────────────────────────

    def _topic(self, channel: str) -> str:
        return f"netra/{self.site_id}/mcu/{self.device_id}/{channel}"

    def _tls(self) -> ssl.SSLContext | None:
        if not self.mqtt_cfg.get("tls"):
            return None
        ctx = ssl.create_default_context(cafile=self.mqtt_cfg.get("ca_cert"))
        ctx.check_hostname = False
        return ctx

    def _connection(self, suffix: str) -> aiomqtt.Client:
        import aiomqtt

        return aiomqtt.Client(
            hostname=self.mqtt_cfg["host"],
            port=self.mqtt_cfg["port"],
            username=self.mqtt_cfg.get("username") or None,
            password=self.mqtt_cfg.get("password") or None,
            tls_context=self._tls(),
            identifier=f"netra-fieldbus-{self.device_id}-{suffix}",
            keepalive=30,
        )

    @staticmethod
    def _stamp(payload: dict) -> bytes:
        import orjson

        payload.setdefault("at", datetime.now(timezone.utc).isoformat())
        return orjson.dumps(payload)

    # ── Uplink ─────────────────────────────────────────────────

    def _read_all(self) -> dict:
        """One full poll cycle. Blocking — runs in a worker thread.

        Blocks are read separately rather than as one sweep because the
        firmware rejects any address it does not map, and the gaps between
        0x0103 and 0x0110 would fail a contiguous read of the whole range.
        """
        assert self.bus is not None

        # Kick first. If everything after this throws, the controller has at
        # least seen a valid frame and will not trip its link timeout over a
        # transient read fault.
        self.bus.write_single(REG_WATCHDOG_KICK, 1)

        version, uptime_hi, uptime_lo, temp = self.bus.read_input(REG_FW_VERSION, 4)
        power = self.bus.read_input(REG_WATTS_BASE, 6)   # 4x watts, volts, faults
        gate_state, tamper = self.bus.read_input(REG_GATE_STATE, 2)
        levels = self.bus.read_holding(REG_RELAY_BASE, RELAY_COUNT)
        sequence = self.bus.read_input(REG_ACOUSTIC_SEQ, 1)[0]

        acoustic = None
        if sequence != 0 and sequence != self._last_acoustic_seq:
            cls, confidence, spl, bearing = self.bus.read_input(REG_ACOUSTIC_CLASS, 4)
            acoustic = {
                "label": ACOUSTIC_LABELS[cls] if cls < len(ACOUSTIC_LABELS) else "unknown",
                "confidence": round(confidence / 100.0, 3),
                "spl_db": round(spl / 10.0, 1),
                # The firmware returns -1 (0xFFFF unsigned) when the geometry
                # cannot resolve a direction; that is 'unknown', not north.
                "bearing_deg": None if bearing == 0xFFFF else bearing,
                "sequence": sequence,
            }
            self._last_acoustic_seq = sequence

        return {
            "version": f"{version >> 8}.{version & 0xFF}",
            "uptime_s": (uptime_hi << 16) | uptime_lo,
            "temp_c": temp / 10.0,
            "watts": [w / 10.0 for w in power[:4]],
            "mains_volts": power[4] / 10.0,
            "fault_bitmap": power[5],
            "gate_state": gate_state,
            "tamper": bool(tamper),
            "levels": levels,
            "acoustic": acoustic,
        }

    async def _publish_reading(self, client: aiomqtt.Client, reading: dict) -> None:
        telemetry = {
            "relays": [
                {
                    "channel": channel + 1,
                    "level": reading["levels"][channel],
                    "watts": reading["watts"][channel],
                    "voltage": reading["mains_volts"],
                    "fault": bool(reading["fault_bitmap"] & (1 << channel)),
                }
                for channel in range(RELAY_COUNT)
            ],
            "tamper": reading["tamper"],
            "mains_volts": reading["mains_volts"],
        }
        await client.publish(
            self._topic("telemetry"), self._stamp(telemetry), qos=1
        )

        await client.publish(
            self._topic("health"),
            self._stamp(
                {
                    "temp_c": reading["temp_c"],
                    "uptime_s": reading["uptime_s"],
                    "extra": {
                        "firmware": reading["version"],
                        "fault_bitmap": reading["fault_bitmap"],
                        "gate_state": GATE_STATES.get(
                            reading["gate_state"], "unknown"
                        ),
                    },
                }
            ),
            qos=0,
        )

        if reading["acoustic"] is not None:
            await client.publish(
                self._topic("acoustic"), self._stamp(reading["acoustic"]), qos=1
            )
            log.info(
                "%s acoustic %s conf=%.2f spl=%.1f bearing=%s",
                self.device_id,
                reading["acoustic"]["label"],
                reading["acoustic"]["confidence"],
                reading["acoustic"]["spl_db"],
                reading["acoustic"]["bearing_deg"],
            )

        # Gate events are edge-triggered. Publishing the state every second
        # would put one GateEvent row per second into Postgres forever.
        state = reading["gate_state"]
        if state != self._last_gate_state:
            previous, self._last_gate_state = self._last_gate_state, state
            if previous is not None and state in (1, 2):
                await client.publish(
                    self._topic("gate"),
                    self._stamp(
                        {
                            "gate_id": self.cfg.get("gate_id", "GATE-01"),
                            "decision": "forced" if state == 2 else "granted",
                            "reason": f"controller reported {GATE_STATES[state]}",
                        }
                    ),
                    qos=1,
                )

    async def _poll_loop(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                async with self._connection("up") as client:
                    log.info("fieldbus uplink connected for %s", self.device_id)
                    while not stop.is_set():
                        try:
                            reading = await asyncio.to_thread(self._read_all)
                            self._consecutive_failures = 0
                            await self._publish_reading(client, reading)
                        except ModbusError as exc:
                            self._consecutive_failures += 1
                            # Log the first failure loudly, then back off to
                            # avoid a wall of identical lines when the cable
                            # is simply unplugged.
                            if self._consecutive_failures in (1, 10) or (
                                self._consecutive_failures % 60 == 0
                            ):
                                log.warning(
                                    "%s poll failed (%s consecutive): %s",
                                    self.device_id,
                                    self._consecutive_failures,
                                    exc,
                                )

                        with contextlib.suppress(asyncio.TimeoutError):
                            await asyncio.wait_for(
                                stop.wait(), timeout=self.poll_interval
                            )

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("fieldbus uplink lost (%s); retrying in 5s", exc)
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=5)

    # ── Downlink ───────────────────────────────────────────────

    def _apply_command(self, action: str, body: dict) -> None:
        """Translate one MQTT command into register writes. Blocking."""
        assert self.bus is not None

        if action == "relay":
            channel = int(body["channel"])
            if not 1 <= channel <= RELAY_COUNT:
                raise ModbusError(f"relay channel {channel} out of range")
            level = max(0, min(100, int(body["level"])))
            self.bus.write_single(REG_RELAY_BASE + channel - 1, level)
            log.info("%s relay %s → %s%%", self.device_id, channel, level)

        elif action == "gate":
            # The backend's publish_command splices the payload over its own
            # envelope, so body['action'] is the gate verb ('unlock') and the
            # topic segment is what says this is a gate command at all.
            verb = body.get("action", "unlock")
            if verb not in GATE_COMMANDS:
                raise ModbusError(f"unknown gate action {verb!r}")

            if verb == "unlock":
                # Dwell must be staged before the command: the firmware
                # applies whatever is in REG_GATE_UNLOCK_MS at the moment
                # REG_GATE_CMD is written, and a write to the dwell alone
                # must never open the gate.
                duration = int(body.get("duration_ms") or 0)
                if duration > 0:
                    self.bus.write_single(REG_GATE_UNLOCK_MS, duration)

            self.bus.write_single(REG_GATE_CMD, GATE_COMMANDS[verb])
            log.info("%s gate → %s", self.device_id, verb)

        else:
            log.debug("ignoring unhandled command %r", action)

    async def _command_loop(self, stop: asyncio.Event) -> None:
        import orjson

        pattern = f"netra/{self.site_id}/cmd/{self.device_id}/#"

        while not stop.is_set():
            try:
                async with self._connection("down") as client:
                    await client.subscribe(pattern, qos=1)
                    log.info("fieldbus listening on %s", pattern)

                    async for message in client.messages:
                        if stop.is_set():
                            break
                        action = str(message.topic).rsplit("/", 1)[-1]
                        try:
                            body = orjson.loads(message.payload)
                            await asyncio.to_thread(self._apply_command, action, body)
                        except Exception:
                            log.exception("command %s failed", action)

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("fieldbus downlink lost (%s); retrying in 5s", exc)
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=5)

    # ── Lifecycle ──────────────────────────────────────────────

    async def run(self, stop: asyncio.Event) -> None:
        try:
            self.bus = ModbusRTU(
                self.cfg["port"],
                baudrate=self.cfg.get("baudrate", 115200),
                slave_id=self.cfg.get("slave_id", 1),
                timeout=self.cfg.get("timeout", 0.5),
            )
        except ImportError:
            log.error(
                "pyserial is not installed — the field controller will not be "
                "polled. pip install pyserial"
            )
            return
        except Exception as exc:
            log.error("cannot open %s: %s", self.cfg["port"], exc)
            return

        log.info(
            "fieldbus open on %s at %s baud, slave %s",
            self.cfg["port"],
            self.cfg.get("baudrate", 115200),
            self.cfg.get("slave_id", 1),
        )

        try:
            await asyncio.gather(
                self._poll_loop(stop), self._command_loop(stop)
            )
        finally:
            self.bus.close()
            log.info("fieldbus closed")
