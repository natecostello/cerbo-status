"""Tests for CerboMonitor.

These replay recorded frames and build frames by hand. They never open a CAN
interface and write no files. Run from the repository root:

    uv run pytest
"""

import os

import can
import pytest

import cerbo
from cerbo import CerboMonitor

DATA = os.path.join(os.path.dirname(__file__), "data")


def frame(ident, payload):
    """A frame from text such as ('1CEFFFE1', '66 99 FF 0F B8 0B 00 00')."""
    return can.Message(
        arbitration_id=int(ident, 16),
        data=bytes.fromhex(payload.replace(" ", "")),
        is_extended_id=len(ident) > 3,
    )


def register(reg, value_bytes, ident="1CEFFFE1"):
    data = cerbo.VICTRON + reg.to_bytes(2, "little") + value_bytes
    return can.Message(arbitration_id=int(ident, 16), data=data, is_extended_id=True)


def engine_start_2022():
    """Cerbo frames from a candump of an engine start, 2022-06-16. Lines look
    like:  can0  1CEFFFE1   [8]  66 99 FF 0F B8 0B 00 00"""
    with open(os.path.join(DATA, "engine_start_2022_cerbo.txt")) as handle:
        for line in handle:
            parts = line.split()
            if len(parts) >= 4 and parts[0] == "can0":
                yield frame(parts[1], " ".join(parts[3:]))


def capture_2026():
    """Cerbo frames from the van's CAN capture, 2026-12-20 15:19-15:22 UTC
    (the start of an alternator run). candump -L lines:
    (1797779940.941355) can0 1CEFFFE1#6699FF0FC4220000"""
    with open(os.path.join(DATA, "capture_2026_cerbo.log")) as handle:
        for line in handle:
            ident, payload = line.split()[2].split("#")
            yield frame(ident, payload)


def test_no_value_before_the_first_frame():
    monitor = CerboMonitor()
    assert set(monitor.allmeasurements.values()) == {""}
    assert list(monitor.allmeasurements) == monitor.parameters


def test_columns_are_named_and_ordered():
    assert CerboMonitor().parameters == [
        "cerbo-can.SOC.%",
        "cerbo-can.Charge Voltage Setpoint.V",
        "cerbo-can.Battery Voltage Sense.V",
        "cerbo-can.Battery Temperature Sense.C",
        "cerbo-can.Network Mode.int",
        "cerbo-can.Network Mode.string",
        "cerbo-can.Register 0x201C.raw",
    ]


def test_each_register_is_scaled_as_documented():
    monitor = CerboMonitor()
    monitor(register(cerbo.SOC, bytes.fromhex("C4220000")))  # 8900
    monitor(register(cerbo.CHARGE_VOLTAGE_SETPOINT, bytes.fromhex("F00A0000")))  # 2800
    monitor(register(cerbo.BATTERY_VOLTAGE_SENSE, bytes.fromhex("E60A0000")))  # 2790
    monitor(register(cerbo.BATTERY_TEMPERATURE_SENSE, bytes.fromhex("E2040000")))  # 1250
    monitor(register(cerbo.NETWORK_MODE, bytes.fromhex("0D000000")))  # 13
    monitor(register(cerbo.UNDOCUMENTED_201C, bytes.fromhex("70690000")))  # 26992
    assert monitor.allmeasurements == {
        "cerbo-can.SOC.%": "89.0",
        "cerbo-can.Charge Voltage Setpoint.V": "28.0",
        "cerbo-can.Battery Voltage Sense.V": "27.9",
        "cerbo-can.Battery Temperature Sense.C": "12.5",
        "cerbo-can.Network Mode.int": "13",
        "cerbo-can.Network Mode.string": "Networked; External control; BMS controlled",
        "cerbo-can.Register 0x201C.raw": "26992",
    }


def test_signed_registers_go_negative():
    monitor = CerboMonitor()
    monitor(register(cerbo.BATTERY_TEMPERATURE_SENSE, (-250).to_bytes(2, "little", signed=True)))
    monitor(register(cerbo.UNDOCUMENTED_201C, (-38000).to_bytes(4, "little", signed=True)))
    assert monitor.getmeasurement("cerbo-can.Battery Temperature Sense.C") == "-2.5"
    assert monitor.getmeasurement("cerbo-can.Register 0x201C.raw") == "-38000"


@pytest.mark.parametrize(
    "reg, not_available",
    [
        (cerbo.SOC, "FFFF"),
        (cerbo.CHARGE_VOLTAGE_SETPOINT, "FFFF"),
        (cerbo.BATTERY_VOLTAGE_SENSE, "FFFF"),
        (cerbo.BATTERY_TEMPERATURE_SENSE, "FF7F"),
        (cerbo.NETWORK_MODE, "FF"),
        (cerbo.UNDOCUMENTED_201C, "FFFFFF7F"),
    ],
)
def test_not_available_empties_a_value(reg, not_available):
    monitor = CerboMonitor()
    monitor(register(reg, bytes.fromhex("01000000")))
    assert any(monitor.allmeasurements.values())
    monitor(register(reg, bytes.fromhex(not_available.ljust(8, "0"))))
    assert set(monitor.allmeasurements.values()) == {""}


def test_frames_that_are_not_victron_register_broadcasts_are_ignored():
    monitor = CerboMonitor()
    for message in [
        register(cerbo.SOC, bytes.fromhex("C4220000"), ident="1CEF20E1"),  # to one address
        register(cerbo.SOC, bytes.fromhex("C4220000"), ident="1DEFFFE1"),  # data page 1
        register(cerbo.SOC, bytes.fromhex("C4220000"), ident="1CEEFFE1"),  # other PGN
        frame("1CEFFFE1", "6699FF0F"),  # too short for a value
        frame("1CEFFFE1", "1234FF0FC4220000"),  # another maker
        frame("351", "6699FF0FC4220000"),  # 11-bit id
        frame("18EEFFE1", "6A01004380001AE1"),  # the Cerbo's address claim
    ]:
        monitor(message)
        assert not monitor.reads(message)
    assert set(monitor.allmeasurements.values()) == {""}


def test_a_frame_too_short_for_its_register_keeps_the_last_value():
    monitor = CerboMonitor()
    monitor(register(cerbo.UNDOCUMENTED_201C, bytes.fromhex("70690000")))
    short = register(cerbo.UNDOCUMENTED_201C, bytes.fromhex("7069"))
    monitor(short)
    assert not monitor.reads(short)
    assert monitor.getmeasurement("cerbo-can.Register 0x201C.raw") == "26992"


def test_an_unknown_register_is_not_read_and_changes_nothing():
    monitor = CerboMonitor()
    message = register(0x2015, bytes.fromhex("64000000"))
    monitor(message)
    assert not monitor.reads(message)
    assert set(monitor.allmeasurements.values()) == {""}


def test_any_source_address_is_accepted():
    monitor = CerboMonitor()
    message = register(cerbo.SOC, bytes.fromhex("C4220000"), ident="1CEFFF64")
    monitor(message)
    assert monitor.reads(message)
    assert monitor.getmeasurement("cerbo-can.SOC.%") == "89.0"


def test_network_mode_names():
    assert cerbo.network_mode_names(0) == "Stand-alone"
    assert cerbo.network_mode_names(0b0100001) == "Networked; Charge instance master"
    assert cerbo.network_mode_names(0x80) == "Stand-alone"  # bit 7 is reserved


def test_the_2022_engine_start_decodes():
    monitor = CerboMonitor()
    read = 0
    for message in engine_start_2022():
        monitor(message)
        read += monitor.reads(message)
    assert read == 289
    values = monitor.allmeasurements
    # In 2022 the Cerbo did not yet send the charge voltage set-point or the
    # network mode.
    assert values["cerbo-can.Charge Voltage Setpoint.V"] == ""
    assert values["cerbo-can.Network Mode.int"] == ""
    assert values["cerbo-can.SOC.%"] == "30.0"
    assert values["cerbo-can.Battery Voltage Sense.V"] == "26.09"
    assert values["cerbo-can.Battery Temperature Sense.C"] == "27.5"
    assert values["cerbo-can.Register 0x201C.raw"] == "1900"


def test_the_2026_capture_decodes_every_register():
    monitor = CerboMonitor()
    seen = {}
    for message in capture_2026():
        monitor(message)
        for name, value in monitor.allmeasurements.items():
            if value:
                seen.setdefault(name, set()).add(value)
    assert set(seen) == set(monitor.parameters)
    assert seen["cerbo-can.Network Mode.string"] == {"Networked; External control; BMS controlled"}
    assert all(70 <= float(v) <= 100 for v in seen["cerbo-can.SOC.%"])
    assert all(26 <= float(v) <= 29 for v in seen["cerbo-can.Battery Voltage Sense.V"])
    assert all(5 <= float(v) <= 30 for v in seen["cerbo-can.Battery Temperature Sense.C"])
