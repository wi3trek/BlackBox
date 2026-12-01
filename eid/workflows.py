"""Countdown, pressure-altitude, and battery steps."""

from __future__ import annotations

from dataclasses import dataclass

from eid.atmosphere import (
    AtmosphereError,
    altitude_ft_to_pressure_pa,
    pressure_pa_to_altitude_ft,
)
from eid.device import DeviceLink, LinkError, Review
from eid.fake import programs_match
from eid.program import Program, ProgramError, short_delay


@dataclass(frozen=True)
class HoldingGate:
    needs_holding: bool
    failed: bool
    message: str
    holding: Program | None = None
    wrote: bool = False
    readback: Review | None = None


@dataclass(frozen=True)
class SampleResult:
    ok: bool
    message: str
    pressure_pa: float | None = None
    altitude_ft: float | None = None
    battery_v: float | None = None


@dataclass(frozen=True)
class Quote:
    live_pressure_pa: float
    current_altitude_ft: float
    added_ft: float
    target_altitude_ft: float
    deployment_pressure_pa: float
    battery_v: float | None


@dataclass(frozen=True)
class QuoteResult:
    ok: bool
    message: str
    quote: Quote | None = None


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    message: str
    sent: Program | None
    readback: Review | None
    caution: str | None = None


@dataclass(frozen=True)
class BatteryResult:
    ok: bool
    message: str
    voltage: float | None
    program_unchanged: bool
    percent: int | None = None
    settings: Review | None = None
    live: Review | None = None


# A flight pack is treated as empty at 3.0 V and full at 3.6 V.
# Readings at 4 V and above are the computer cable, not that pack.
FLIGHT_BATTERY_EMPTY_V = 3.0
FLIGHT_BATTERY_FULL_V = 3.6
CABLE_VOLTAGE_V = 4.0


def flight_battery_percent(volts: float) -> int | None:
    if volts >= CABLE_VOLTAGE_V:
        return None
    span = FLIGHT_BATTERY_FULL_V - FLIGHT_BATTERY_EMPTY_V
    share = (volts - FLIGHT_BATTERY_EMPTY_V) / span * 100
    return max(0, min(100, round(share)))


NOT_AT_SETPOINT = "This unit is not at the deployment setpoint."


def countdown_program(seconds: int, milliseconds: int, precharge: bool) -> VerifyResult:
    """Build the countdown payload. Nothing is sent."""
    try:
        program = Program.countdown(seconds, milliseconds, precharge)
    except ProgramError as exc:
        return VerifyResult(False, str(exc), None, None, None)
    caution = None
    if short_delay(program) and not program.precharge:
        caution = (
            "This countdown is under one second. A short window sometimes needs "
            "precharge, because the output may not reach charge in time. Precharge "
            "uses more battery while the unit is in standby."
        )
    elif program.precharge:
        caution = "Precharge is on. Standby battery life will be shorter."
    return VerifyResult(True, "Countdown is ready to send.", program, None, caution)


def commit(link: DeviceLink, program: Program) -> VerifyResult:
    """Send a program and accept it only when the readback matches."""
    link.send(program)
    try:
        review = link.read_back()
    except LinkError:
        if program.absolute_pressure_enabled:
            message = f"The link dropped after the send. {NOT_AT_SETPOINT}"
        else:
            message = "The link dropped after the send. The countdown was not verified."
        return VerifyResult(False, message, program, None)
    gaps = programs_match(program, review)
    if gaps:
        detail = "; ".join(gaps)
        if program.absolute_pressure_enabled:
            message = f"Readback did not match ({detail}). {NOT_AT_SETPOINT}"
        else:
            message = f"Readback did not match ({detail}). The countdown on the unit is not the one you confirmed."
        return VerifyResult(False, message, program, review)
    message = "Pass. The cutter read this back."
    return VerifyResult(True, message, program, review)


def ensure_barometer(link: DeviceLink, *, confirm_holding: bool) -> HoldingGate:
    """Report whether the saved program already has the pressure trigger on.

    This does not write. A maximum-pressure program used to turn the barometer
    on, and that write makes the cutter stop answering. A live sample still
    carries the air pressure while a countdown is programmed.
    """
    del confirm_holding
    try:
        review = link.read_back()
    except LinkError as exc:
        return HoldingGate(False, True, str(exc))
    if review.absolute_pressure_enabled and not review.pressure_disabled:
        return HoldingGate(False, False, "The barometer is already enabled.")
    return HoldingGate(
        True,
        False,
        "The saved program is a countdown. Read the air before setting an altitude. "
        "That does not change the cutter.",
    )


def read_live_pressure(link: DeviceLink) -> SampleResult:
    link.live_sample()
    try:
        review = link.read_back()
    except LinkError as exc:
        return SampleResult(False, str(exc))
    if review.kind != "live":
        return SampleResult(False, "The unit did not return a live sample.")
    if review.pressure_pa is None:
        if review.pressure_disabled or not review.absolute_pressure_enabled:
            return SampleResult(
                False,
                "The barometer is still off, so there is no pressure to convert.",
                battery_v=review.battery_v,
            )
        return SampleResult(
            False,
            "The live sample includes a pressure count, and this app does not convert that count to millibars yet.",
            battery_v=review.battery_v,
        )
    try:
        altitude = pressure_pa_to_altitude_ft(review.pressure_pa)
    except AtmosphereError as exc:
        return SampleResult(False, str(exc), review.pressure_pa, None, review.battery_v)
    return SampleResult(True, "Live pressure is in.", review.pressure_pa, altitude, review.battery_v)


def deployment_quote(
    live_pressure_pa: float,
    altitude_ft: float,
    battery_v: float | None,
    min_pressure_pa: float,
    max_pressure_pa: float,
) -> QuoteResult:
    """Add deployment altitude to the live pressure altitude and convert back."""
    if altitude_ft < 0 or altitude_ft != altitude_ft:
        return QuoteResult(
            False,
            "Enter deployment altitude as feet above the live pressure altitude.",
        )
    try:
        current = pressure_pa_to_altitude_ft(live_pressure_pa)
        target = current + altitude_ft
        pressure = altitude_ft_to_pressure_pa(target)
    except AtmosphereError as exc:
        return QuoteResult(False, str(exc))
    quote = Quote(live_pressure_pa, current, altitude_ft, target, pressure, battery_v)
    if pressure > max_pressure_pa or pressure < min_pressure_pa:
        return QuoteResult(
            False,
            "That deployment pressure is outside the range this unit reported.",
            quote,
        )
    return QuoteResult(True, "Deployment pressure is ready to flash.", quote)


def check_battery(link: DeviceLink) -> BatteryResult:
    """Read the saved settings, then sample the battery. The program is left as it was."""
    before = link.programmed()
    try:
        stored = link.read_back()
    except LinkError as exc:
        return BatteryResult(False, str(exc), None, link.programmed() == before)
    link.live_sample()
    try:
        review = link.read_back()
    except LinkError as exc:
        return BatteryResult(False, str(exc), None, link.programmed() == before, settings=stored)
    unchanged = link.programmed() == before
    if review.battery_v is None:
        return BatteryResult(
            False,
            "The unit did not report a battery voltage.",
            None,
            unchanged,
            settings=stored,
            live=review,
        )
    percent = flight_battery_percent(review.battery_v)
    if percent is None:
        battery = f"Battery reads {review.battery_v:.2f} V from the computer cable, not the flight pack."
    else:
        battery = f"Battery reads {review.battery_v:.2f} V, {percent}%."
    if not unchanged:
        return BatteryResult(
            False,
            "The battery sample changed the stored program. Do not use this unit until you program it again and the readback matches.",
            review.battery_v,
            False,
            percent,
            stored,
            review,
        )
    return BatteryResult(
        True,
        f"{battery} The program was not changed.",
        review.battery_v,
        True,
        percent,
        stored,
        review,
    )
