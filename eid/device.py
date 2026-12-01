"""What a link to an EID can do, whether the link is practice or serial."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from eid.program import Program


class LinkError(Exception):
    """The unit did not answer, or the port closed."""


@dataclass(frozen=True)
class DeviceInfo:
    serial: str
    min_pressure_pa: float
    max_pressure_pa: float
    usb_powered: bool


@dataclass(frozen=True)
class Review:
    """A Receive. Kind is 'program' after a Send, and 'live' after a live sample."""

    kind: str
    pressure_pa: float | None
    pressure_disabled: bool
    battery_v: float | None
    time_delay_enabled: bool
    seconds: int
    milliseconds: int
    time_delay_primary: bool
    precharge: bool
    absolute_pressure_enabled: bool
    acceleration_enabled: bool
    differential_pressure_enabled: bool
    wireless_enabled: bool


class DeviceLink(Protocol):
    info: DeviceInfo

    def connect(self) -> DeviceInfo:
        """Open the link and return the serial number and pressure range."""

    def send(self, program: Program) -> None:
        """Flash a program. Does not arm the unit."""

    def live_sample(self) -> None:
        """Store current sensor readings. Does not change the program."""

    def read_back(self) -> Review:
        """Read the stored review record."""

    def programmed(self) -> Program:
        """The program last flashed, not the live-sample review."""
