"""Decode what a Victron Cerbo GX sends on a CAN bus.

The Cerbo broadcasts some of its values as Victron registers ("VREGs") in a
proprietary NMEA 2000 / J1939 message, PGN 0xEF00 sent to the broadcast
address 0xFF (CAN id 0x1CEFFFxx, xx = the Cerbo's source address):

    bytes 0-1  0x66 0x99   Victron's manufacturer code (358), little endian
    bytes 2-3  register    little endian
    bytes 4-   value       little endian, as wide as the register's type

Register names, types and scaling are from Victron's published documents:

- "VE.Can registers - Victron Registers in NMEA 2000", version 24
  https://www.victronenergy.com/upload/documents/VE.Can-registers-public.pdf
- "VE.Direct Protocol - BlueSolar HEX protocol", rev 18 (registers 0x20xx)
  https://www.victronenergy.com/upload/documents/BlueSolar-HEX-protocol.pdf

Register 0x201C is in neither document; its raw value is passed through.
"""

from can.listener import Listener
from instrument_logger import Instrument

VICTRON = b"\x66\x99"
VREG_PF = 0xEF  # PDU1 format of PGN 0xEF00; the PS byte is the destination
BROADCAST = 0xFF

SOC = 0x0FFF
CHARGE_VOLTAGE_SETPOINT = 0x2001
BATTERY_VOLTAGE_SENSE = 0x2002
BATTERY_TEMPERATURE_SENSE = 0x2003
NETWORK_MODE = 0x200E
UNDOCUMENTED_201C = 0x201C

# Bytes of value each register carries.
SIZES = {
    SOC: 2,
    CHARGE_VOLTAGE_SETPOINT: 2,
    BATTERY_VOLTAGE_SENSE: 2,
    BATTERY_TEMPERATURE_SENSE: 2,
    NETWORK_MODE: 1,
    UNDOCUMENTED_201C: 4,
}

# Register 0x200E, bit by bit (BlueSolar HEX protocol). Bit 7 is reserved.
NETWORK_MODE_BITS = (
    "Networked",
    "Slave mode",
    "External control",
    "BMS controlled",
    "Charge group master",
    "Charge instance master",
    "Standby",
)


def _value(data, size, signed):
    """The little-endian value of the given size after the register id, or
    None when the frame is too short or holds the type's "not available"
    value (0xFF / 0xFFFF / 0xFFFFFFFF unsigned, 0x7F... signed)."""
    if len(data) < 4 + size:
        return None
    value = int.from_bytes(data[4 : 4 + size], "little", signed=signed)
    bits = 8 * size
    not_available = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
    return None if value == not_available else value


def vreg(arbitration_id, is_extended_id, data):
    """(register, data) for a broadcast Victron register frame, else None."""
    if not is_extended_id or len(data) < 4 or bytes(data[:2]) != VICTRON:
        return None
    data_page = (arbitration_id >> 24) & 0x1
    pdu_format = (arbitration_id >> 16) & 0xFF
    destination = (arbitration_id >> 8) & 0xFF
    if data_page or pdu_format != VREG_PF or destination != BROADCAST:
        return None
    return int.from_bytes(data[2:4], "little"), bytes(data)


def network_mode_names(mode):
    """'Networked; External control; BMS controlled' for 13, 'Stand-alone'
    for 0 (the document's name for no bit set)."""
    names = [name for bit, name in enumerate(NETWORK_MODE_BITS) if mode & (1 << bit)]
    return "; ".join(names) if names else "Stand-alone"


class CerboMonitor(Listener, Instrument):
    """Keeps the latest value of each Cerbo register heard on the bus.

    Every value is None (an empty string from getmeasurement) until a frame
    provides it, and goes back to None when the Cerbo sends the register's
    "not available" value. A frame from any source address is accepted: on
    a bus with a second Victron device broadcasting the same registers their
    values would mix.
    """

    def __init__(self):
        self.soc = None
        self.charge_voltage_setpoint = None
        self.battery_voltage = None
        self.battery_temperature = None
        self.network_mode = None
        self.register_201c = None

    @property
    def name(self) -> str:
        """Required for Instrument"""
        return "cerbo-can"

    @property
    def parameters(self) -> "list[str]":
        """Required for Instrument. The order never changes; new columns go
        at the end."""
        return [
            self.name + ".SOC.%",
            self.name + ".Charge Voltage Setpoint.V",
            self.name + ".Battery Voltage Sense.V",
            self.name + ".Battery Temperature Sense.C",
            self.name + ".Network Mode.int",
            self.name + ".Network Mode.string",
            self.name + ".Register 0x201C.raw",
        ]

    @property
    def allmeasurements(self) -> "dict":
        """Required for Instrument"""
        return {param: self.getmeasurement(param) for param in self.parameters}

    def getmeasurement(self, name: str) -> str:
        """Required for Instrument. An empty string means no value."""
        mode = self.network_mode
        values = {
            self.name + ".SOC.%": self.soc,
            self.name + ".Charge Voltage Setpoint.V": self.charge_voltage_setpoint,
            self.name + ".Battery Voltage Sense.V": self.battery_voltage,
            self.name + ".Battery Temperature Sense.C": self.battery_temperature,
            self.name + ".Network Mode.int": mode,
            self.name + ".Network Mode.string": None if mode is None else network_mode_names(mode),
            self.name + ".Register 0x201C.raw": self.register_201c,
        }
        value = values.get(name)
        return "" if value is None else str(value)

    def on_message_received(self, msg):
        """Required method for Listener"""
        self.translateMessageAndUpdate(msg)

    def __call__(self, msg):
        """method for Listener"""
        self.on_message_received(msg)

    def translateMessageAndUpdate(self, message):
        # A frame too short for its register's value is not read, so it
        # leaves the last value as it was.
        if not self.reads(message):
            return
        register, data = vreg(message.arbitration_id, message.is_extended_id, message.data)
        size = SIZES[register]

        def scaled(signed, scale):
            raw = _value(data, size, signed)
            return None if raw is None else round(raw * scale, 2)

        if register == SOC:
            self.soc = scaled(False, 0.01)
        elif register == CHARGE_VOLTAGE_SETPOINT:
            self.charge_voltage_setpoint = scaled(False, 0.01)
        elif register == BATTERY_VOLTAGE_SENSE:
            self.battery_voltage = scaled(False, 0.01)
        elif register == BATTERY_TEMPERATURE_SENSE:
            self.battery_temperature = scaled(True, 0.01)
        elif register == NETWORK_MODE:
            self.network_mode = _value(data, size, False)
        elif register == UNDOCUMENTED_201C:
            self.register_201c = _value(data, size, True)

    def reads(self, message):
        """True if this frame is one the monitor decodes: a register it
        knows, long enough to hold the value (to tell when the Cerbo has
        gone silent)."""
        found = vreg(message.arbitration_id, message.is_extended_id, message.data)
        if found is None or found[0] not in SIZES:
            return False
        return len(found[1]) >= 4 + SIZES[found[0]]
