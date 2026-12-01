"""Bytes observed on COM11 while EID Mission Control talked to the unit.

Live sample is FF 08. The unit answers Set.
Receive is FF 01. The unit answers one ---EEPROM record.
Identify is FF 02. The unit answers ---SERIALVxxxxxNyyy===.
Send is FF 04 plus 17 bytes. The unit answers ---Set===.
Nothing in this module writes to a port.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from eid.atmosphere import mbar_to_pa, pa_to_mbar
from eid.device import Review
from eid.program import Program, ProgramError

LIVE_SAMPLE = b"\xff\x08"
RECEIVE = b"\xff\x01"
IDENTIFY = b"\xff\x02"
SEND = b"\xff\x04"
SAMPLE_DONE = b"Set"
SEND_DONE = b"---Set==="
MBAR_SCALE = 50
PSF_SCALE = 1.875
DISABLED_AXIS = 0x1FFF
DISABLED_TIME_MS = 3_600_000
HOLDING_PRESSURE_COUNTS = 1100 * MBAR_SCALE
HOLDING_DIFFERENTIAL = 972
OUTPUT_CODE = 0x55
P_BASE = 0x0C
BATTERY_COUNTS_PER_VOLT = 204.8
RECORD_START = "---EEPROM"
RECORD_END = "==="

# The first live-sample record from serial 21618848 on 2026-11-09.
# D is 65535 when the differential trigger is off. The dialog for this one
# sample was written down as 944.34 mbar, which is not 47652/50.
OBSERVED_RECORD = (
    "---EEPROMF8C0T3600000O85P12I4X65529Y0Z529D65535A47652B1043T2198==="
)

# Live sample after the 10.000 s countdown was programmed, barometer still off.
# Dialog cause was "Live Sample". T and I still show the programmed countdown.
OBSERVED_BARO_OFF_SAMPLE = (
    "---EEPROMF8C1T10000O85P12I2X202Y24Z485D65535A47613B1048T2533==="
)

# Live sample on serial 21618845. Dialog absolute pressure 950.8 mbar.
# 47540 / 50 = 950.8.
OBSERVED_LIVE_950_8 = (
    "---EEPROMF8C1T3600000O85P12I4X65475Y26Z533D65535A47540B1037T2493==="
)

# Record already stored on 21618845 before that sample. Dialog 862.42 mbar.
# 43121 / 50 = 862.42.
OBSERVED_EVENT_862_42 = (
    "---EEPROMF4C774T18715O85P12I4X1931Y64974Z64581D65535A43121B830T0==="
)


@dataclass(frozen=True)
class EepromRecord:
    """One ---EEPROM record.

    A is millibars times 50 on a program image and on a live sample. Disabled
    axes of 8191 mark the program image. A live sample's axes are counts.
    Do not send a live sample back as a program.
    """

    flags_hex: str
    time_delay_ms: int
    output_raw: int
    p_raw: int
    initiation_code: int
    x_raw: int
    y_raw: int
    z_raw: int
    differential_raw: int
    absolute_raw: int
    battery_raw: int
    thermistor_raw: int

    @property
    def differential_disabled(self) -> bool:
        return self.differential_raw == 65535


def parse_record(payload: bytes | str) -> EepromRecord:
    text = payload.decode("ascii") if isinstance(payload, bytes) else payload
    if not text.startswith(RECORD_START) or not text.endswith(RECORD_END):
        raise ValueError("EEPROM record is missing its ---EEPROM / === frame.")
    body = text[len(RECORD_START) : -len(RECORD_END)]
    fields = _fields(body)
    times = fields["T"]
    if len(times) != 2:
        raise ValueError("EEPROM record should carry the delay and the thermistor.")
    return EepromRecord(
        flags_hex=fields["F"][0],
        time_delay_ms=int(times[0]),
        output_raw=int(fields["O"][0]),
        p_raw=int(fields["P"][0]),
        initiation_code=int(fields["I"][0]),
        x_raw=int(fields["X"][0]),
        y_raw=int(fields["Y"][0]),
        z_raw=int(fields["Z"][0]),
        differential_raw=int(fields["D"][0]),
        absolute_raw=int(fields["A"][0]),
        battery_raw=int(fields["B"][0]),
        thermistor_raw=int(times[1]),
    )


def _fields(body: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    index = 0
    while index < len(body):
        tag = body[index]
        index += 1
        end = index
        if tag == "F":
            while end < len(body) and body[end] in "0123456789ABCDEFabcdef":
                end += 1
        else:
            while end < len(body) and body[end].isdigit():
                end += 1
        if end == index:
            raise ValueError(f"Field {tag} has no value.")
        found.setdefault(tag, []).append(body[index:end])
        index = end
    return found


# FF 04 and the 17-byte program sent to serial 21618848.
# Absolute pressure 1100 mbar, time delay and the other triggers off.
# Restored to this same frame at the end of the capture session.
OBSERVED_SEND = bytes.fromhex("ff0480ee3600d8d6cc03ff1fff1fff1f550c04")

# Countdown 10.000 s, primary, precharge off, absolute-pressure trigger off.
# The pressure and differential box values are still in the frame.
OBSERVED_COUNTDOWN = bytes.fromhex("ff0410270000d8d6cc03ff1fff1fff1f550c02")
OBSERVED_COUNTDOWN_RECORD = (
    "---EEPROMF255C0T10000O85P12I2X8191Y8191Z8191D972A55000B846T2533==="
)

# The same countdown with precharge on. Only the P byte changes, 0x0C to 0x0D.
OBSERVED_COUNTDOWN_PRECHARGE = bytes.fromhex("ff0410270000d8d6cc03ff1fff1fff1f550d02")
OBSERVED_COUNTDOWN_PRECHARGE_RECORD = (
    "---EEPROMF255C0T10000O85P13I2X8191Y8191Z8191D972A55000B846T2533==="
)

# Absolute pressure 1050 mbar, time delay off, precharge off.
OBSERVED_PRESSURE_1050 = bytes.fromhex("ff0480ee360014cdcc03ff1fff1fff1f550c04")
OBSERVED_PRESSURE_1050_RECORD = (
    "---EEPROMF255C0T3600000O85P12I4X8191Y8191Z8191D972A52500B846T0==="
)

# Tail of every captured send is O, P, I. O stayed 0x55.
# P bit 0 is precharge: 0x0C off, 0x0D on. The other P bits were not changed.
# I bit 1 (0x02) is time delay. I bit 2 (0x04) is absolute pressure.
# Both of those bits set at once has not been captured.
TIME_DELAY_FLAG = 0x02
ABSOLUTE_PRESSURE_FLAG = 0x04
PRECHARGE_FLAG = 0x01


@dataclass(frozen=True)
class SendProgram:
    """The 17 bytes after FF 04.

    The pressure and differential fields are sent even when those triggers
    are off. Time delay is 3600000 ms when that trigger is off, and the real
    delay in milliseconds when it is on. The tail is O, P, I.
    """

    time_delay_ms: int
    absolute_mbar: float
    differential_psf: float
    x_raw: int
    y_raw: int
    z_raw: int
    tail: bytes

    @property
    def axes_disabled(self) -> bool:
        return self.x_raw == self.y_raw == self.z_raw == DISABLED_AXIS

    @property
    def time_delay_enabled(self) -> bool:
        return bool(self.tail[2] & TIME_DELAY_FLAG)

    @property
    def absolute_pressure_enabled(self) -> bool:
        return bool(self.tail[2] & ABSOLUTE_PRESSURE_FLAG)

    @property
    def precharge(self) -> bool:
        return bool(self.tail[1] & PRECHARGE_FLAG)


def parse_send(payload: bytes) -> SendProgram:
    if len(payload) == 19 and payload[:2] == SEND:
        body = payload[2:]
    elif len(payload) == 17:
        body = payload
    else:
        raise ValueError("Send program is FF 04 plus 17 bytes.")
    time_ms, absolute, differential = struct.unpack_from("<IHH", body, 0)
    x_raw, y_raw, z_raw = struct.unpack_from("<HHH", body, 8)
    return SendProgram(
        time_delay_ms=time_ms,
        absolute_mbar=absolute / MBAR_SCALE,
        differential_psf=differential / PSF_SCALE,
        x_raw=x_raw,
        y_raw=y_raw,
        z_raw=z_raw,
        tail=body[14:],
    )


def encode_program(program: Program) -> bytes:
    """FF 04 plus the 17-byte body. Only the two captured program shapes."""
    if program.time_delay_enabled and program.absolute_pressure_enabled:
        raise ProgramError("A countdown and a pressure setpoint are not sent together.")
    if program.time_delay_enabled:
        delay = program.seconds * 1000 + program.milliseconds
        if not 1 <= delay < DISABLED_TIME_MS:
            raise ProgramError("Time delay must be from 0.001 s through 3599.999 s.")
        initiation = TIME_DELAY_FLAG
        pressure_counts = HOLDING_PRESSURE_COUNTS
    elif program.absolute_pressure_enabled:
        delay = DISABLED_TIME_MS
        initiation = ABSOLUTE_PRESSURE_FLAG
        if program.absolute_pressure_pa is None:
            raise ProgramError("Absolute pressure needs a setpoint.")
        pressure_counts = round(pa_to_mbar(program.absolute_pressure_pa) * MBAR_SCALE)
        if not 1 <= pressure_counts <= 0xFFFF:
            raise ProgramError("That pressure does not fit in the unit's pressure field.")
    else:
        raise ProgramError("Enable a countdown or an absolute pressure.")
    p_byte = P_BASE | (PRECHARGE_FLAG if program.precharge else 0)
    body = struct.pack("<IHH", delay, pressure_counts, HOLDING_DIFFERENTIAL)
    body += struct.pack("<HHH", DISABLED_AXIS, DISABLED_AXIS, DISABLED_AXIS)
    body += bytes((OUTPUT_CODE, p_byte, initiation))
    return SEND + body


def review_from_record(record: EepromRecord) -> Review:
    """Map a record to a review.

    Axes of 8191 are the program image. Any other axes are a live sample.
    When the absolute-pressure trigger is on, A divided by 50 is millibars.
    That matched Mission Control on serial 21618845: 47540 was 950.8 mbar
    and 43121 was 862.42 mbar.
    """
    program_image = record.x_raw == record.y_raw == record.z_raw == DISABLED_AXIS
    time_on = bool(record.initiation_code & TIME_DELAY_FLAG)
    pressure_on = bool(record.initiation_code & ABSOLUTE_PRESSURE_FLAG)
    if time_on:
        seconds, milliseconds = divmod(record.time_delay_ms, 1000)
    else:
        seconds, milliseconds = 0, 0
    if program_image:
        # A countdown program stores a filler pressure, not the air.
        if pressure_on:
            pressure_pa = mbar_to_pa(record.absolute_raw / MBAR_SCALE)
            pressure_disabled = False
        else:
            pressure_pa = None
            pressure_disabled = True
    elif 1 <= record.absolute_raw <= 65534:
        # A live sample's A count is millibars times 50 even while a countdown
        # is programmed. Captured A47613 while I was the time-delay flag.
        pressure_pa = mbar_to_pa(record.absolute_raw / MBAR_SCALE)
        pressure_disabled = False
    else:
        pressure_pa = None
        pressure_disabled = True
    return Review(
        kind="program" if program_image else "live",
        pressure_pa=pressure_pa,
        pressure_disabled=pressure_disabled,
        battery_v=record.battery_raw / BATTERY_COUNTS_PER_VOLT,
        time_delay_enabled=time_on,
        seconds=seconds,
        milliseconds=milliseconds,
        time_delay_primary=time_on,
        precharge=bool(record.p_raw & PRECHARGE_FLAG),
        absolute_pressure_enabled=pressure_on,
        acceleration_enabled=False,
        differential_pressure_enabled=False,
        wireless_enabled=False,
    )
