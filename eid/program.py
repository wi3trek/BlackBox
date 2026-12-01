"""The only two programs this app will send."""

from __future__ import annotations

from dataclasses import dataclass


class ProgramError(ValueError):
    """A countdown or pressure program is not usable."""


@dataclass(frozen=True)
class Program:
    time_delay_enabled: bool
    seconds: int
    milliseconds: int
    time_delay_primary: bool
    precharge: bool
    absolute_pressure_enabled: bool
    absolute_pressure_pa: float | None
    acceleration_enabled: bool = False
    differential_pressure_enabled: bool = False
    wireless_enabled: bool = False

    def __post_init__(self) -> None:
        if int(self.seconds) != self.seconds or self.seconds < 0:
            raise ProgramError("Seconds must be a whole number, zero or greater.")
        if int(self.milliseconds) != self.milliseconds or not 0 <= self.milliseconds <= 999:
            raise ProgramError("Milliseconds must be a whole number from 0 through 999.")
        if self.time_delay_enabled:
            if self.seconds == 0 and self.milliseconds == 0:
                raise ProgramError("Time delay must be greater than zero.")
            if not self.time_delay_primary:
                raise ProgramError("A countdown is sent as the primary time delay.")
        elif self.time_delay_primary:
            raise ProgramError("Time delay is marked primary while it is off.")
        if self.precharge and not self.time_delay_enabled:
            raise ProgramError("Precharge is only sent with a countdown.")
        if self.absolute_pressure_enabled and self.absolute_pressure_pa is None:
            raise ProgramError("Absolute pressure needs a setpoint.")
        if not self.absolute_pressure_enabled and self.absolute_pressure_pa is not None:
            raise ProgramError("A pressure setpoint is set while absolute pressure is off.")
        if self.acceleration_enabled or self.differential_pressure_enabled or self.wireless_enabled:
            raise ProgramError(
                "Acceleration, differential pressure, and wireless stay off."
            )

    @staticmethod
    def idle() -> "Program":
        return Program(
            time_delay_enabled=False,
            seconds=0,
            milliseconds=0,
            time_delay_primary=False,
            precharge=False,
            absolute_pressure_enabled=False,
            absolute_pressure_pa=None,
        )

    @staticmethod
    def countdown(seconds: int, milliseconds: int, precharge: bool) -> "Program":
        return Program(
            time_delay_enabled=True,
            seconds=int(seconds),
            milliseconds=int(milliseconds),
            time_delay_primary=True,
            precharge=bool(precharge),
            absolute_pressure_enabled=False,
            absolute_pressure_pa=None,
        )

    @staticmethod
    def pressure(pressure_pa: float) -> "Program":
        if pressure_pa <= 0:
            raise ProgramError("Deployment pressure must be positive.")
        return Program(
            time_delay_enabled=False,
            seconds=0,
            milliseconds=0,
            time_delay_primary=False,
            precharge=False,
            absolute_pressure_enabled=True,
            absolute_pressure_pa=float(pressure_pa),
        )


def short_delay(program: Program) -> bool:
    """True when the countdown is under one second and may need precharge."""
    return program.time_delay_enabled and (program.seconds + program.milliseconds / 1000) < 1
