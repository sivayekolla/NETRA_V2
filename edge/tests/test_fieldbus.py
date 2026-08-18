"""Modbus RTU master framing — interface I-08.

The wire format is the contract between this file and `netra_modbus.c`, and
the two halves were written independently. A CRC computed the wrong way round,
a byte-order slip in the address field, or an off-by-one in the expected reply
length all produce the same symptom on the bench: a controller that appears
dead. These tests pin the framing against hand-computed frames so a mismatch
shows up here instead of on a rooftop with a laptop.

No serial port is involved — a fake stands in for pyserial's Serial object.
"""

from __future__ import annotations

import pytest

from netra_edge.fieldbus import (
    ACOUSTIC_LABELS,
    GATE_COMMANDS,
    REG_GATE_CMD,
    REG_RELAY_BASE,
    ModbusError,
    ModbusRTU,
    crc16,
)


class FakeSerial:
    """Records what was written and replays a scripted response."""

    def __init__(self, response: bytes = b"") -> None:
        self.response = response
        self.written = b""
        self.closed = False

    def reset_input_buffer(self) -> None:
        pass

    def write(self, data: bytes) -> None:
        self.written += data

    def read(self, count: int) -> bytes:
        chunk, self.response = self.response[:count], self.response[count:]
        return chunk

    def close(self) -> None:
        self.closed = True


def make_bus(response: bytes = b"", slave_id: int = 1) -> ModbusRTU:
    """Build a ModbusRTU without touching pyserial or a real port."""
    bus = object.__new__(ModbusRTU)
    bus.slave_id = slave_id
    bus.serial = FakeSerial(response)
    return bus


def framed(payload: bytes) -> bytes:
    """Append a correct little-endian CRC, as a slave would."""
    return payload + crc16(payload).to_bytes(2, "little")


class TestCRC:
    def test_catalogue_check_value(self):
        """CRC-16/MODBUS of "123456789" is 0x4B37.

        The standard check value from the CRC catalogue. Pinning against this
        rather than a frame lifted from a datasheet means the test validates
        the algorithm itself — seed, polynomial, and reflection — instead of
        one lucky message.
        """
        assert crc16(b"123456789") == 0x4B37

    def test_known_frame(self):
        assert crc16(bytes([0x01, 0x04, 0x02, 0xFF, 0xFF])) == 0x80B8

    def test_crc_goes_on_the_wire_little_endian(self):
        """The integer and its wire order differ, and confusing them is the
        single most common way to get an RTU master rejected by every slave
        on the bus. 0x80B8 is transmitted as B8 80.
        """
        assert crc16(bytes([0x01, 0x04, 0x02, 0xFF, 0xFF])).to_bytes(
            2, "little"
        ) == bytes([0xB8, 0x80])

    def test_empty_input_is_the_seed(self):
        assert crc16(b"") == 0xFFFF

    def test_crc_detects_a_single_bit_flip(self):
        good = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x04])
        bad = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x05])
        assert crc16(good) != crc16(bad)


class TestReadRegisters:
    def test_read_input_builds_the_right_request(self):
        bus = make_bus(framed(bytes([0x01, 0x04, 0x02, 0x01, 0x2C])))
        assert bus.read_input(0x0110, 1) == [300]

        # slave, function, address hi/lo, count hi/lo, CRC
        assert bus.serial.written == framed(
            bytes([0x01, 0x04, 0x01, 0x10, 0x00, 0x01])
        )

    def test_read_holding_uses_function_03(self):
        bus = make_bus(framed(bytes([0x01, 0x03, 0x02, 0x00, 0x64])))
        assert bus.read_holding(REG_RELAY_BASE, 1) == [100]
        assert bus.serial.written[1] == 0x03

    def test_multi_register_read_is_big_endian_per_register(self):
        body = bytes([0x01, 0x04, 0x08]) + bytes(
            [0x00, 0x01, 0x00, 0x02, 0x12, 0x34, 0xFF, 0xFF]
        )
        bus = make_bus(framed(body))
        assert bus.read_input(0x0100, 4) == [1, 2, 0x1234, 0xFFFF]

    def test_bad_crc_is_rejected(self):
        bus = make_bus(bytes([0x01, 0x04, 0x02, 0x01, 0x2C, 0x00, 0x00]))
        with pytest.raises(ModbusError, match="CRC mismatch"):
            bus.read_input(0x0110, 1)

    def test_timeout_is_reported_as_such(self):
        with pytest.raises(ModbusError, match="timeout"):
            make_bus(b"").read_input(0x0110, 1)

    def test_truncated_response_is_rejected(self):
        bus = make_bus(bytes([0x01, 0x04, 0x02, 0x01]))
        with pytest.raises(ModbusError, match="truncated"):
            bus.read_input(0x0110, 1)

    def test_reply_from_the_wrong_slave_is_rejected(self):
        bus = make_bus(framed(bytes([0x07, 0x04, 0x02, 0x01, 0x2C])), slave_id=1)
        with pytest.raises(ModbusError, match="expected 1"):
            bus.read_input(0x0110, 1)

    def test_exception_response_is_surfaced(self):
        """Function code with the high bit set means the slave refused."""
        bus = make_bus(framed(bytes([0x01, 0x84, 0x02])))
        with pytest.raises(ModbusError, match="exception 0x02"):
            bus.read_input(0x9999, 1)

    def test_byte_count_disagreement_is_caught(self):
        bus = make_bus(framed(bytes([0x01, 0x04, 0x04, 0x01, 0x2C])))
        with pytest.raises(ModbusError, match="data bytes"):
            bus.read_input(0x0110, 1)


class TestWriteSingle:
    def test_request_and_echo(self):
        request = bytes([0x01, 0x06, 0x00, 0x10, 0x00, 0x01])
        bus = make_bus(framed(request))
        bus.write_single(REG_GATE_CMD, GATE_COMMANDS["unlock"])
        assert bus.serial.written == framed(request)

    def test_values_are_masked_to_16_bits(self):
        request = bytes([0x01, 0x06, 0x00, 0x00, 0xFF, 0xFF])
        bus = make_bus(framed(request))
        bus.write_single(REG_RELAY_BASE, 0x1FFFF)
        assert bus.serial.written == framed(request)

    def test_echo_for_a_different_address_is_rejected(self):
        """A slave echoing the wrong register means we wrote somewhere else."""
        bus = make_bus(framed(bytes([0x01, 0x06, 0x00, 0x99, 0x00, 0x01])))
        with pytest.raises(ModbusError, match="echo"):
            bus.write_single(REG_GATE_CMD, 1)


class TestProtocolConstants:
    def test_acoustic_labels_match_the_backend_kind_map(self):
        """The backend escalates on these exact strings.

        `backend/app/services/mqtt.py` maps scream / glass_break / impact to
        incident kinds. The firmware enum calls index 2 'glass', so the
        translation has to happen here — if it doesn't, glass-break events
        are recorded and never escalated.
        """
        assert ACOUSTIC_LABELS == ["ambient", "scream", "glass_break", "impact"]

    def test_gate_commands_match_the_firmware_switch(self):
        """netra_modbus.c write_holding(): 0 lock, 1 unlock, 2 hold open."""
        assert GATE_COMMANDS == {"lock": 0, "unlock": 1, "hold_open": 2}
