"""Countdown, pressure-altitude, and battery actions shared by the desktop window."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path

from eid.atmosphere import AtmosphereError, pa_to_inhg, pa_to_mbar, pressure_pa_to_altitude_ft
from eid.device import LinkError
from eid.fake import FakeDevice
from eid.link import SerialLink, SerialSettings, SerialTransport, capture_status, load_codec
from eid.program import Program
from eid.workflows import (
    check_battery,
    commit,
    countdown_program,
    deployment_quote,
    read_live_pressure,
)

DEFAULT_LOG = Path(__file__).resolve().parents[1] / "logs" / "eid-session.log"

USB_NOTE = (
    "On an EID1R, communications mode is USB-powered. A reading taken while "
    "the cable is plugged in can be USB bus voltage rather than the flight battery."
)
REVIEW_NOTE = "This did not change the program."


def feet_text(feet: float) -> str:
    if abs(feet - round(feet)) < 0.05:
        return f"{feet:,.0f} ft"
    return f"{feet:,.1f} ft"


def face_from_review(review, *, confirmed: bool, headline: str, serial: str) -> dict[str, object]:
    """Settings for the cutter picture. Only a program readback can be confirmed."""
    if review is None:
        return _open_face(False, "Not confirmed", serial, "The cutter did not read back")
    if review.kind != "program":
        return _open_face(False, "Not the saved setting", serial, "A live sample is stored")
    lines: list[str] = []
    if review.time_delay_enabled:
        mode = "Countdown"
        primary = f"{review.seconds}.{review.milliseconds:03d} s"
        lines.append("Precharge on" if review.precharge else "Precharge off")
    elif review.absolute_pressure_enabled and review.pressure_pa is not None and not review.pressure_disabled:
        mode = "Pressure"
        lines.append(pressure_text(review.pressure_pa))
        try:
            primary = f"{feet_text(pressure_pa_to_altitude_ft(review.pressure_pa))} PA"
        except AtmosphereError:
            primary = "Outside the altitude table"
    else:
        mode = "Idle"
        primary = "No fire setting"
        lines.extend(["Countdown off", "Firing pressure off"])
    if review.acceleration_enabled:
        lines.append("Acceleration on")
    if review.differential_pressure_enabled:
        lines.append("Differential on")
    if review.wireless_enabled:
        lines.append("Wireless on")
    return {
        "confirmed": confirmed,
        "headline": headline if confirmed else "Not what was sent",
        "serial": serial,
        "mode": mode,
        "primary": primary,
        "lines": lines,
    }


def _open_face(confirmed: bool, headline: str, serial: str, primary: str) -> dict[str, object]:
    return {
        "confirmed": confirmed,
        "headline": headline,
        "serial": serial,
        "mode": "",
        "primary": primary,
        "lines": [],
    }


def pressure_text(pascals: float | None) -> str:
    if pascals is None:
        return "off"
    return f"{pa_to_inhg(pascals):.2f} inHg ({pa_to_mbar(pascals):.1f} mbar)"


def delay_text(seconds: int, milliseconds: int) -> str:
    return f"{seconds}.{milliseconds:03d} s"


def program_view(program: Program) -> dict[str, object]:
    return {
        "time_delay": delay_text(program.seconds, program.milliseconds) if program.time_delay_enabled else "off",
        "time_delay_primary": program.time_delay_primary,
        "precharge": program.precharge,
        "absolute_pressure": pressure_text(program.absolute_pressure_pa) if program.absolute_pressure_enabled else "off",
        "acceleration": "on" if program.acceleration_enabled else "off",
        "differential_pressure": "on" if program.differential_pressure_enabled else "off",
        "wireless": "on" if program.wireless_enabled else "off",
    }


def review_view(review) -> dict[str, object]:
    pressure = "disabled" if review.pressure_disabled else pressure_text(review.pressure_pa)
    return {
        "kind": review.kind,
        "time_delay": delay_text(review.seconds, review.milliseconds) if review.time_delay_enabled else "off",
        "time_delay_primary": review.time_delay_primary,
        "precharge": review.precharge,
        "absolute_pressure": pressure,
        "acceleration": "on" if review.acceleration_enabled else "off",
        "differential_pressure": "on" if review.differential_pressure_enabled else "off",
        "wireless": "on" if review.wireless_enabled else "off",
        "battery": None if review.battery_v is None else f"{review.battery_v:.2f} V",
    }


def _settings_sentence(review) -> str:
    if review is None:
        return ""
    if review.time_delay_enabled:
        sentence = f"Countdown {review.seconds}.{review.milliseconds:03d} seconds."
        sentence += " Precharge is on." if review.precharge else " Precharge is off."
    elif review.absolute_pressure_enabled and review.pressure_pa is not None and not review.pressure_disabled:
        name = "Saved pressure" if review.kind == "program" else "Live pressure"
        sentence = f"{name} {pressure_text(review.pressure_pa)}. Timer is off."
    else:
        sentence = "Timer is off and the pressure trigger is off."
    if review.kind != "program":
        sentence += " A live sample was already stored, so this is not the saved setpoint."
    return sentence


def _altitude_sentence(stored, live) -> str:
    """Pressure altitude of a saved setpoint, and feet above the air right now."""
    if stored is None or stored.kind != "program":
        return ""
    if not stored.absolute_pressure_enabled or stored.pressure_disabled or stored.pressure_pa is None:
        return ""
    try:
        setting_ft = pressure_pa_to_altitude_ft(stored.pressure_pa)
    except AtmosphereError:
        return "That pressure is outside the altitude table."
    line = f"PA {feet_text(setting_ft)}."
    if live is None or live.pressure_pa is None or live.pressure_disabled:
        return line + " AGL needs a live pressure reading, and this sample did not include one."
    try:
        here_ft = pressure_pa_to_altitude_ft(live.pressure_pa)
    except AtmosphereError:
        return line
    agl = setting_ft - here_ft
    if agl >= 0:
        return (
            f"{line} AGL {feet_text(agl)} above the cutter right now "
            f"(the air here is PA {feet_text(here_ft)})."
        )
    return (
        f"{line} The cutter is already {feet_text(abs(agl))} above that altitude "
        f"(the air here is PA {feet_text(here_ft)})."
    )


def check_view(stored, live) -> dict[str, object]:
    """Labeled facts for the check readout. A live sample is air, not the firing pressure."""
    view: dict[str, object] = {
        "countdown": None,
        "precharge": None,
        "firing_pressure": None,
        "pa": None,
        "agl": None,
        "air_pressure": None,
        "air_pa": None,
        "note": None,
    }
    if stored is None:
        return view
    if stored.kind != "program":
        view["note"] = (
            "This is the air right now. A live sample replaced the record this check can read. "
            "The firing pressure is the one from the last Pass."
        )
        _put_air(view, stored)
        return view
    if stored.time_delay_enabled:
        view["countdown"] = f"{stored.seconds}.{stored.milliseconds:03d} s"
        view["precharge"] = bool(stored.precharge)
        return view
    if not stored.absolute_pressure_enabled or stored.pressure_disabled or stored.pressure_pa is None:
        view["note"] = "Countdown is off and the firing pressure is off."
        return view
    view["firing_pressure"] = pressure_text(stored.pressure_pa)
    try:
        setting_ft = pressure_pa_to_altitude_ft(stored.pressure_pa)
    except AtmosphereError:
        view["note"] = "That pressure is outside the altitude table."
        return view
    view["pa"] = feet_text(setting_ft)
    if live is None or live.pressure_pa is None or live.pressure_disabled:
        view["note"] = "AGL needs a live pressure reading, and this sample did not include one."
        return view
    try:
        here_ft = pressure_pa_to_altitude_ft(live.pressure_pa)
    except AtmosphereError:
        return view
    _put_air(view, live)
    agl = setting_ft - here_ft
    if agl >= 0:
        view["agl"] = f"{feet_text(agl)} above the cutter right now"
    else:
        view["agl"] = f"The cutter is already {feet_text(abs(agl))} above that altitude"
    return view


def _put_air(view: dict[str, object], review) -> None:
    if review.pressure_pa is None or review.pressure_disabled:
        return
    view["air_pressure"] = pressure_text(review.pressure_pa)
    try:
        view["air_pa"] = feet_text(pressure_pa_to_altitude_ft(review.pressure_pa))
    except AtmosphereError:
        return


def quote_view(quote) -> dict[str, object]:
    battery = None if quote.battery_v is None else f"{quote.battery_v:.2f} V"
    return {
        "live_pressure": pressure_text(quote.live_pressure_pa),
        "current_altitude": feet_text(quote.current_altitude_ft),
        "added": feet_text(quote.added_ft),
        "target_altitude": feet_text(quote.target_altitude_ft),
        "deployment_pressure": pressure_text(quote.deployment_pressure_pa),
        "battery": battery,
        "added_ft": quote.added_ft,
    }


class App:
    def __init__(self, log_path: Path | None = None) -> None:
        self.log_path = log_path or DEFAULT_LOG
        self._lock = threading.Lock()
        self.link: FakeDevice | SerialLink | None = None
        self.live_pressure_pa: float | None = None
        self.live_battery: float | None = None

    def status(self) -> dict[str, object]:
        with self._lock:
            if self.link is None:
                return {
                    "connected": False,
                    "message": capture_status(),
                    "settings": _settings_view(),
                    "log_path": str(self.log_path),
                }
            program = self.link.programmed()
            port = "practice" if isinstance(self.link, FakeDevice) else self.link.port
            if isinstance(self.link, SerialLink):
                barometer = self.link.barometer_enabled
            else:
                barometer = program.absolute_pressure_enabled
            return {
                "connected": True,
                "serial": self.link.info.serial,
                "port": port,
                "barometer_enabled": barometer,
                "settings": _settings_view(),
                "log_path": str(self.log_path),
                "usb_note": USB_NOTE,
            }

    def connect(self, port: str) -> dict[str, object]:
        with self._lock:
            if port == "practice":
                self._close()
                self.link = FakeDevice()
                info = self.link.connect()
                review = self.link.read_back()
                self.live_pressure_pa = None
                self.live_battery = None
                self._log(f"{info.serial} connected on the practice device")
                return {
                    "ok": True,
                    "message": f"Connected to {info.serial}.",
                    "serial": info.serial,
                    "face": face_from_review(
                        review,
                        confirmed=review.kind == "program",
                        headline="On the cutter",
                        serial=info.serial,
                    ),
                }
            candidate = SerialLink(port, codec=load_codec(), transport=SerialTransport())
            try:
                info = candidate.connect()
                try:
                    review = candidate.read_back()
                except LinkError as exc:
                    review = None
                    self._log(f"{info.serial} connected, program was not read: {exc}")
            except LinkError as exc:
                self._log(f"refused {port}; {exc}")
                return {"ok": False, "message": str(exc)}
            self._close()
            self.link = candidate
            self.live_pressure_pa = None
            self.live_battery = None
            self._log(f"{info.serial} connected on {port}")
            if review is None:
                face = _open_face(False, "Not confirmed", info.serial, "The cutter did not read back")
            else:
                face = face_from_review(
                    review,
                    confirmed=review.kind == "program",
                    headline="On the cutter",
                    serial=info.serial,
                )
            return {
                "ok": True,
                "message": f"Connected to {info.serial} on {port}.",
                "serial": info.serial,
                "face": face,
            }

    def disconnect(self) -> dict[str, object]:
        with self._lock:
            serial = self.link.info.serial if self.link else "unit"
            self._close()
            self.live_pressure_pa = None
            self.live_battery = None
            self._log(f"{serial} disconnected")
            return {"ok": True, "message": "Disconnected."}

    def countdown(self, seconds: object, milliseconds: object, precharge: bool, confirm: bool) -> dict[str, object]:
        whole_seconds = _whole(seconds, "Seconds")
        whole_ms = _whole(milliseconds, "Milliseconds")
        if isinstance(whole_seconds, str) or isinstance(whole_ms, str):
            return {"ok": False, "message": whole_seconds if isinstance(whole_seconds, str) else whole_ms}
        preview = countdown_program(whole_seconds, whole_ms, precharge)
        if not preview.ok or preview.sent is None:
            return {"ok": False, "message": preview.message}
        if not confirm:
            return {
                "ok": True,
                "needs_confirm": True,
                "message": preview.message,
                "caution": preview.caution,
                "sent": program_view(preview.sent),
            }
        with self._lock:
            link = self._require()
            if isinstance(link, dict):
                return link
            result = commit(link, preview.sent)
            self.live_pressure_pa = None
            self._log(
                f"{link.info.serial} countdown {'PASS' if result.ok else 'FAIL'} "
                f"{delay_text(preview.sent.seconds, preview.sent.milliseconds)} "
                f"precharge={'on' if preview.sent.precharge else 'off'}"
            )
            return _verify_body(result, preview.caution, link.info.serial)

    def pressure_prepare(self, altitude_ft: object, confirm_holding: bool = False) -> dict[str, object]:
        """Read the air and quote a firing pressure. Nothing is written.

        confirm_holding is ignored. A 32 inHg program used to turn the
        barometer on, and that write is what makes this cutter stop answering.
        The live sample already contains the air pressure during a countdown.
        """
        del confirm_holding
        altitude = _real(altitude_ft, "Deployment altitude")
        if isinstance(altitude, str):
            return {"ok": False, "message": altitude}
        with self._lock:
            link = self._require()
            if isinstance(link, dict):
                return link
            sample = read_live_pressure(link)
            if not sample.ok or sample.pressure_pa is None:
                self.live_pressure_pa = None
                self._log(f"{link.info.serial} FAIL {sample.message}")
                return {"ok": False, "message": sample.message}
            self.live_pressure_pa = sample.pressure_pa
            self.live_battery = sample.battery_v
            quoted = deployment_quote(
                sample.pressure_pa,
                altitude,
                sample.battery_v,
                link.info.min_pressure_pa,
                link.info.max_pressure_pa,
            )
            self._log(
                f"{link.info.serial} live {pressure_text(sample.pressure_pa)} "
                f"battery {sample.battery_v}"
            )
            return self._quote_body(quoted)

    def pressure_requote(self, altitude_ft: object) -> dict[str, object]:
        altitude = _real(altitude_ft, "Deployment altitude")
        if isinstance(altitude, str):
            return {"ok": False, "message": altitude}
        with self._lock:
            link = self._require()
            if isinstance(link, dict):
                return link
            if self.live_pressure_pa is None:
                return {"ok": False, "message": "Read a live pressure before calculating a deployment pressure."}
            quoted = deployment_quote(
                self.live_pressure_pa,
                altitude,
                self.live_battery,
                link.info.min_pressure_pa,
                link.info.max_pressure_pa,
            )
            return self._quote_body(quoted)

    def pressure_commit(self, altitude_ft: object) -> dict[str, object]:
        altitude = _real(altitude_ft, "Deployment altitude")
        if isinstance(altitude, str):
            return {"ok": False, "message": altitude}
        with self._lock:
            link = self._require()
            if isinstance(link, dict):
                return link
            if self.live_pressure_pa is None:
                return {"ok": False, "message": "Read a live pressure before flashing."}
            quoted = deployment_quote(
                self.live_pressure_pa,
                altitude,
                self.live_battery,
                link.info.min_pressure_pa,
                link.info.max_pressure_pa,
            )
            if not quoted.ok or quoted.quote is None:
                self._log(f"{link.info.serial} FAIL {quoted.message}")
                return self._quote_body(quoted)
            program = Program.pressure(quoted.quote.deployment_pressure_pa)
            result = commit(link, program)
            self._log(
                f"{link.info.serial} pressure {'PASS' if result.ok else 'FAIL'} "
                f"{pressure_text(program.absolute_pressure_pa)} "
                f"target {feet_text(quoted.quote.target_altitude_ft)}"
            )
            body = _verify_body(result, None, link.info.serial)
            body["quote"] = quote_view(quoted.quote)
            return body

    def battery(self) -> dict[str, object]:
        with self._lock:
            link = self._require()
            if isinstance(link, dict):
                return link
            result = check_battery(link)
            self._log(
                f"{link.info.serial} battery "
                f"{'none' if result.voltage is None else f'{result.voltage:.2f} V'} "
                f"program_unchanged={result.program_unchanged}"
            )
            settings = _settings_sentence(result.settings)
            altitude = _altitude_sentence(result.settings, result.live)
            battery = result.message
            message = " ".join(part for part in (settings, altitude, battery) if part)
            return {
                "ok": result.ok,
                "message": message,
                "check": check_view(result.settings, result.live),
                "voltage": None if result.voltage is None else f"{result.voltage:.2f} V",
                "percent": result.percent,
                "program_unchanged": result.program_unchanged,
                "review_note": REVIEW_NOTE,
                "usb_note": "" if result.percent is not None else USB_NOTE,
            }

    def _quote_body(self, quoted) -> dict[str, object]:
        return {
            "ok": quoted.ok,
            "message": quoted.message,
            "quote": None if quoted.quote is None else quote_view(quoted.quote),
            "usb_note": USB_NOTE,
        }

    def _close(self) -> None:
        link = self.link
        self.link = None
        if link is not None and hasattr(link, "close"):
            link.close()

    def _require(self) -> FakeDevice | SerialLink | dict[str, object]:
        if self.link is None:
            return {"ok": False, "message": "Connect a unit first."}
        return self.link

    def _log(self, text: str) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {text}\n")


def _verify_body(result, caution: str | None, serial: str) -> dict[str, object]:
    if result.ok:
        face = face_from_review(
            result.readback,
            confirmed=True,
            headline="Written and confirmed",
            serial=serial,
        )
    elif result.readback is not None:
        face = face_from_review(
            result.readback,
            confirmed=False,
            headline="Not what was sent",
            serial=serial,
        )
    else:
        face = _open_face(False, "Not confirmed", serial, "The cutter did not read back")
    return {
        "ok": result.ok,
        "message": result.message,
        "caution": caution,
        "sent": None if result.sent is None else program_view(result.sent),
        "readback": None if result.readback is None else review_view(result.readback),
        "face": face,
    }


def _settings_view() -> dict[str, object]:
    settings = SerialSettings()
    return {
        "baud_rate": settings.baud_rate,
        "data_bits": settings.data_bits,
        "parity": settings.parity,
        "stop_bits": settings.stop_bits,
        "confirmed": settings.confirmed,
        "source": settings.source,
    }


def _real(value: object, name: str) -> float | str:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return f"{name} needs a number."
    if number != number or number in (float("inf"), float("-inf")):
        return f"{name} needs a finite number."
    return number


def _whole(value: object, name: str) -> int | str:
    number = _real(value, name)
    if isinstance(number, str):
        return number
    if abs(number - round(number)) > 1e-9:
        return f"{name} must be a whole number."
    return int(round(number))
