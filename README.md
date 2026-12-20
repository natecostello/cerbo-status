# cerbo-status

Decodes what a Victron Cerbo GX sends on a CAN bus, for a recorded or live
stream of frames. It reads frames only; it never sends one.

The Cerbo broadcasts some of its values as Victron registers in a proprietary
NMEA 2000 message (PGN 0xEF00 to the broadcast address; CAN id `1CEFFFxx`,
where `xx` is the Cerbo's source address). Bytes 0-1 are Victron's maker code
`66 99`, bytes 2-3 the register, and the rest the value, all little endian.

## Use

```python
import can
from cerbo import CerboMonitor

monitor = CerboMonitor()
monitor(can.Message(arbitration_id=0x1CEFFFE1, is_extended_id=True,
                    data=bytes.fromhex("6699FF0FC4220000")))
monitor.allmeasurements   # {'cerbo-can.SOC.%': '89.0', ...}
```

`CerboMonitor` has the same interface as `CanBusMonitor` in
[rec_bms_status](https://github.com/natecostello/rec_bms_status) and
`WakespeedMonitor` in
[wakespeed-status](https://github.com/natecostello/wakespeed-status): it is a
python-can `Listener` and an `Instrument` from
[instrument_logger](https://github.com/natecostello/instrument_logger).
`monitor.reads(message)` says whether a frame is one it decodes.

## Values

| Column | Register | Type | Scaling |
|---|---|---|---|
| `cerbo-can.SOC.%` | 0x0FFF State of charge | un16 | 0.01 % |
| `cerbo-can.Charge Voltage Setpoint.V` | 0x2001 Charge voltage set-point | un16 | 0.01 V |
| `cerbo-can.Battery Voltage Sense.V` | 0x2002 Battery voltage sense | un16 | 0.01 V |
| `cerbo-can.Battery Temperature Sense.C` | 0x2003 Battery temperature sense | sn16 | 0.01 degrees C |
| `cerbo-can.Network Mode.int` | 0x200E Network mode | un8 | bit mask |
| `cerbo-can.Network Mode.string` | 0x200E, as names | | `Networked; External control; BMS controlled` for 13; `Stand-alone` for 0 |
| `cerbo-can.Register 0x201C.raw` | 0x201C, not documented | sn32 | raw value |

A value is empty until a frame provides it, and empty again when the Cerbo
sends the register's "not available" value (`0xFFFF` for un16, `0x7FFF` for
sn16, `0xFF` for un8, `0x7FFFFFFF` for sn32). Other registers are ignored.
Columns are only ever added at the end.

Register 0x201C is in none of Victron's documents. On one van (December
2026) it behaved like a signed current in mA: with no alternator charging it
tracked the battery current closely; while the alternator charger ran it
stayed at a few amps. It is passed through unscaled until it is identified.

A frame from any source address is accepted. On a bus with a second Victron
device broadcasting the same registers their values would mix.

The Cerbo seen in a June 2022 recording sent only 0x0FFF, 0x2002, 0x2003 and
0x201C; by December 2026 it also sent 0x2001 and 0x200E.

## Sources

- "VE.Can registers - Victron Registers in NMEA 2000", version 24, 2026-10-27:
  https://www.victronenergy.com/upload/documents/VE.Can-registers-public.pdf
  (framing, 0x0FFF)
- "VE.Direct Protocol - BlueSolar HEX protocol", rev 18, 2021-11-15:
  https://www.victronenergy.com/upload/documents/BlueSolar-HEX-protocol.pdf
  (0x2001, 0x2002, 0x2003, 0x200E and its bits)

## Tests

```
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

The tests replay frames recorded on a van (`tests/data/`) and build frames by
hand. They never open a CAN interface and write no files.
