"""A practice unit with the same calls as a serial link. No bytes leave the machine."""

from __future__ import annotations

from dataclasses import replace

from eid.atmosphere import altitude_ft_to_pressure_pa, inhg_to_pa
from eid.device import DeviceInfo, LinkError, Review
from eid.program import Program

PRESSURE_TOLERANCE_PA = 1.0


def review_from_program(program: Program, battery_v: float | None) -> Review:
    return Review(
        kind="program",
        pressure_pa=program.absolute_pressure_pa,
        pressure_disabled=not program.absolute_pressure_enabled,
        battery_v=battery_v,
        time_delay_enabled=program.time_delay_enabled,
        seconds=program.seconds,
        milliseconds=program.milliseconds,
        time_delay_primary=program.time_delay_primary,
        precharge=program.precharge,
        absolute_pressure_enabled=program.absolute_pressure_enabled,
        acceleration_enabled=program.acceleration_enabled,
        differential_pressure_enabled=program.differential_pressure_enabled,
        wireless_enabled=program.wireless_enabled,
    )


class FakeDevice:
    """Practice device sitting at 5,000 ft pressure altitude with a 3.61 V battery."""

    def __init__(self) -> None:
        self.info = DeviceInfo(
            serial="PRACTICE-001",
            min_pressure_pa=altitude_ft_to_pressure_pa(65_000),
            max_pressure_pa=inhg_to_pa(32.0),
            usb_powered=False,
        )
        self.ambient_pressure_pa = altitude_ft_to_pressure_pa(5_000)
        self.battery_v = 3.61
        self._program = Program.idle()
        self._review = review_from_program(self._program, battery_v=None)
        self.fail_read_after_send = False
        self._raise_on_read = 0
        self.corrupt_milliseconds: int | None = None
        self.corrupt_pressure_pa: float | None = None
        self.corrupt_wireless = False
        self.sends: list[Program] = []

    def connect(self) -> DeviceInfo:
        return self.info

    def send(self, program: Program) -> None:
        self._program = program
        self.sends.append(program)
        review = review_from_program(program, battery_v=self._review.battery_v)
        if self.corrupt_milliseconds is not None:
            review = replace(review, milliseconds=self.corrupt_milliseconds)
        if self.corrupt_pressure_pa is not None:
            review = replace(review, pressure_pa=self.corrupt_pressure_pa, pressure_disabled=False)
        if self.corrupt_wireless:
            review = replace(review, wireless_enabled=True)
        self._review = review
        if self.fail_read_after_send:
            self._raise_on_read = 1
            self.fail_read_after_send = False

    def live_sample(self) -> None:
        program = self._program
        # A live sample carries the air pressure while a countdown is programmed.
        pressure = self.ambient_pressure_pa
        disabled = False
        self._review = Review(
            kind="live",
            pressure_pa=pressure,
            pressure_disabled=disabled,
            battery_v=self.battery_v,
            time_delay_enabled=program.time_delay_enabled,
            seconds=program.seconds,
            milliseconds=program.milliseconds,
            time_delay_primary=program.time_delay_primary,
            precharge=program.precharge,
            absolute_pressure_enabled=program.absolute_pressure_enabled,
            acceleration_enabled=program.acceleration_enabled,
            differential_pressure_enabled=program.differential_pressure_enabled,
            wireless_enabled=program.wireless_enabled,
        )

    def read_back(self) -> Review:
        if self._raise_on_read:
            self._raise_on_read -= 1
            raise LinkError("The port closed before the readback.")
        return self._review

    def programmed(self) -> Program:
        return self._program


def programs_match(sent: Program, review: Review) -> list[str]:
    """Empty when the readback is the program that was sent."""
    if review.kind != "program":
        return ["Readback is a live sample, not the programmed settings."]
    gaps: list[str] = []
    if review.time_delay_enabled != sent.time_delay_enabled:
        gaps.append("time delay enable does not match")
    if review.seconds != sent.seconds or review.milliseconds != sent.milliseconds:
        gaps.append("time delay does not match")
    if review.time_delay_primary != sent.time_delay_primary:
        gaps.append("time delay is not primary")
    if review.precharge != sent.precharge:
        gaps.append("precharge does not match")
    if review.absolute_pressure_enabled != sent.absolute_pressure_enabled:
        gaps.append("absolute pressure enable does not match")
    if sent.absolute_pressure_enabled:
        if review.pressure_disabled or review.pressure_pa is None:
            gaps.append("absolute pressure read back disabled")
        elif abs(review.pressure_pa - sent.absolute_pressure_pa) > PRESSURE_TOLERANCE_PA:
            gaps.append("absolute pressure does not match")
    elif not review.pressure_disabled:
        gaps.append("absolute pressure was left on")
    if review.acceleration_enabled:
        gaps.append("acceleration was left on")
    if review.differential_pressure_enabled:
        gaps.append("differential pressure was left on")
    if review.wireless_enabled:
        gaps.append("wireless was left on")
    return gaps
