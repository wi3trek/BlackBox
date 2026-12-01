"""Desktop window for the EID cutter. No browser and no web server."""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk

from eid.face import CutterFace
from eid.link import eid_port_order, list_ports
from eid.service import App

HOLDING_NOTE = (
    "This is a safe holding pressure, above normal air. It is not the altitude you asked for."
)

COLORS = {
    "pass": "#e5f2e9",
    "fail": "#f8e6e2",
    "caution": "#f8f1d8",
    "plain": "#f6f3ec",
}


def result_kind(data: dict) -> str:
    if data.get("needs_holding") or (data.get("caution") and not data.get("readback")):
        return "caution"
    if data.get("ok"):
        return "pass"
    return "fail"


def result_text(data: dict) -> str:
    """Short labeled lines. The firing pressure and the air right now stay apart."""
    parts: list[str] = []
    message = str(data.get("message") or "").strip()
    quote = data.get("quote")
    sent = data.get("sent")
    readback = data.get("readback")
    check = data.get("check")
    ok = bool(data.get("ok"))

    if check:
        if message and not ok:
            parts.append(message)
        parts.append(_block(_check_lines(check, data)))
        return "\n\n".join(part for part in parts if part).strip()

    if message and not (quote and ok and not sent):
        parts.append(message)
    if data.get("caution"):
        parts.append(str(data["caution"]))
    if data.get("needs_holding"):
        parts.append(HOLDING_NOTE)
        holding = data.get("holding") or {}
        if holding:
            parts.append(f"Holding pressure: {holding.get('absolute_pressure', 'off')}")
        parts.append("Read the air. That does not change the cutter.")
    if sent and readback and not ok:
        parts.append(_block(_mismatch_lines(sent, readback)))
    elif quote and sent and readback and ok:
        parts.append(_block(_quote_lines(quote, firing_first=True)))
    elif quote:
        parts.append(_block(_quote_lines(quote, firing_first=False)))
    elif sent and readback and ok:
        parts.append(_block(_setting_lines(readback)))
    elif sent:
        parts.append(_block(_setting_lines(sent)))
    return "\n\n".join(part for part in parts if part).strip()


def _block(lines: list[str]) -> str:
    return "\n".join(lines).strip("\n")


def _quote_lines(quote: dict, *, firing_first: bool) -> list[str]:
    air = [
        f"Air right now: {quote['live_pressure']}",
        f"PA here: {quote['current_altitude']}",
    ]
    fires = [
        f"Fires at: {quote['added']} above the ground",
        f"PA: {quote['target_altitude']}",
        f"Firing pressure: {quote['deployment_pressure']}",
    ]
    if firing_first:
        return [*fires, "", *air]
    return [*air, "", *fires]


def _setting_lines(view: dict) -> list[str]:
    lines: list[str] = []
    delay = view.get("time_delay", "off")
    pressure = view.get("absolute_pressure", "off")
    if delay != "off":
        lines.append(f"Countdown: {delay}")
        lines.append(f"Precharge: {'on' if view.get('precharge') else 'off'}")
    if pressure not in (None, "off", "disabled"):
        lines.append(f"Firing pressure: {pressure}")
    if delay == "off" and pressure in (None, "off", "disabled"):
        lines.append("Countdown: off")
        lines.append("Firing pressure: off")
    for label, key in (
        ("Acceleration", "acceleration"),
        ("Differential", "differential_pressure"),
        ("Wireless", "wireless"),
    ):
        if view.get(key) not in (None, "off"):
            lines.append(f"{label}: on")
    return lines


def _mismatch_lines(sent: dict, readback: dict) -> list[str]:
    if readback.get("kind") == "live":
        return ["The cutter returned a live air sample. The firing pressure is the one from the last Pass."]
    pairs = [
        ("Countdown", sent.get("time_delay"), readback.get("time_delay")),
        ("Precharge", "on" if sent.get("precharge") else "off", "on" if readback.get("precharge") else "off"),
        ("Firing pressure", sent.get("absolute_pressure"), readback.get("absolute_pressure")),
    ]
    for label, key in (
        ("Acceleration", "acceleration"),
        ("Differential", "differential_pressure"),
        ("Wireless", "wireless"),
    ):
        if sent.get(key) not in (None, "off") or readback.get(key) not in (None, "off"):
            pairs.append((label, sent.get(key), readback.get(key)))
    lines: list[str] = []
    for label, left, right in pairs:
        if left == right:
            continue
        lines.extend([label, f"  You sent: {left}", f"  Cutter has: {right}"])
    return lines or ["The cutter read back something different."]


def _check_lines(check: dict, data: dict) -> list[str]:
    lines: list[str] = []
    if check.get("note") and not check.get("firing_pressure"):
        lines.extend([str(check["note"]), ""])
    if check.get("countdown"):
        lines.extend(
            [
                f"Countdown: {check['countdown']}",
                f"Precharge: {'on' if check.get('precharge') else 'off'}",
                "",
            ]
        )
    if check.get("firing_pressure"):
        lines.append(f"Firing pressure: {check['firing_pressure']}")
        if check.get("pa"):
            lines.append(f"PA: {check['pa']}")
        if check.get("agl"):
            lines.append(f"AGL: {check['agl']}")
        lines.append("")
    if check.get("air_pressure"):
        lines.append(f"Air right now: {check['air_pressure']}")
        if check.get("air_pa"):
            lines.append(f"PA here: {check['air_pa']}")
        lines.append("")
    if check.get("note") and check.get("firing_pressure"):
        lines.extend([str(check["note"]), ""])
    voltage = data.get("voltage")
    if voltage:
        percent = data.get("percent")
        if percent is not None:
            lines.append(f"Battery: {voltage}, {percent}%")
        elif data.get("usb_note"):
            lines.append(f"Battery: {voltage} from the cable, not the flight pack")
        else:
            lines.append(f"Battery: {voltage}")
        lines.append("")
    if data.get("review_note"):
        lines.append(str(data["review_note"]))
    return lines


class CutterWindow:
    def __init__(self, root: tk.Tk, app: App, autodetect: bool = True) -> None:
        self.root = root
        self.app = app
        self._busy = False
        self._port_chosen_by_user = False
        self.quoted_altitude: float | None = None
        self.quote_ok = False
        self._ids: dict[str, str] = {}
        root.title("EID cutter")
        root.minsize(760, 860)
        root.configure(bg="#f3efe6")
        style = ttk.Style()
        style.configure("TLabel", font=("Segoe UI", 12))
        style.configure("TButton", font=("Segoe UI", 12), padding=(12, 8))
        style.configure("TCheckbutton", font=("Segoe UI", 12))
        style.configure("Header.TLabel", font=("Segoe UI", 22))
        style.configure("Section.TLabel", font=("Segoe UI", 14, "bold"))
        style.configure("Quiet.TLabel", font=("Segoe UI", 10), foreground="#5c584f")

        outer = ttk.Frame(root, padding=18)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="EID cutter", style="Header.TLabel").pack(anchor="w")
        ttk.Label(
            outer,
            text="Set a countdown, or set the altitude where the cutter fires on the way down.",
            wraplength=660,
        ).pack(anchor="w", pady=(2, 12))

        connect = ttk.Frame(outer)
        connect.pack(fill="x")
        ttk.Label(connect, text="Cutter").pack(side="left")
        self.port = tk.StringVar(value="Practice (no cutter)")
        self.port_box = ttk.Combobox(connect, textvariable=self.port, state="readonly", width=36, font=("Segoe UI", 12))
        self.port_box.pack(side="left", padx=8)
        self.port_box.bind("<<ComboboxSelected>>", self._user_picked_port)
        self.connect_btn = ttk.Button(connect, text="Connect", command=self._on_connect)
        self.connect_btn.pack(side="left")
        self.disconnect_btn = ttk.Button(connect, text="Disconnect", command=self._on_disconnect)
        self.disconnect_btn.pack(side="left", padx=6)
        self.disconnect_btn.state(["disabled"])

        self.device_line = tk.StringVar(value="Not connected.")
        ttk.Label(outer, textvariable=self.device_line, font=("Segoe UI", 13)).pack(anchor="w", pady=(10, 0))
        self.cutter = CutterFace(outer)
        self.cutter.pack(fill="x", pady=(8, 0))

        countdown = ttk.LabelFrame(outer, text="Countdown", padding=12)
        countdown.pack(fill="x", pady=(12, 0))
        self._build_countdown(countdown)

        pressure = ttk.LabelFrame(outer, text="Pressure altitude", padding=12)
        pressure.pack(fill="x", pady=(10, 0))
        self._build_pressure(pressure)

        check = ttk.Frame(outer)
        check.pack(fill="x", pady=(12, 0))
        self.battery_btn = ttk.Button(check, text="Check what's on the cutter", command=self._on_check)
        self.battery_btn.pack(side="left")
        ttk.Label(
            check,
            text="Shows the saved settings and the battery. It does not change the cutter.",
            style="Quiet.TLabel",
            wraplength=420,
        ).pack(side="left", padx=12)

        self.result = tk.Text(outer, height=8, wrap="word", font=("Segoe UI", 13), relief="flat", padx=12, pady=10)
        self.result.pack(fill="both", expand=True, pady=(12, 0))
        self.result.configure(state="disabled", bg=COLORS["plain"])
        self.log_line = tk.StringVar()
        ttk.Label(outer, textvariable=self.log_line, style="Quiet.TLabel").pack(anchor="w", pady=(6, 0))
        self.refresh_ports()
        self.refresh_status()
        self._set_jobs_enabled(False)
        if autodetect:
            self._select_known_cable()

    def _build_countdown(self, parent: ttk.LabelFrame) -> None:
        row = ttk.Frame(parent)
        row.pack(fill="x")
        ttk.Label(row, text="Seconds").grid(row=0, column=0, sticky="w")
        ttk.Label(row, text="Milliseconds").grid(row=0, column=1, sticky="w", padx=(16, 0))
        self.seconds = tk.StringVar(value="10")
        self.milliseconds = tk.StringVar(value="0")
        seconds = ttk.Spinbox(row, from_=0, to=99999, textvariable=self.seconds, width=8, font=("Segoe UI", 14), command=self._countdown_edited)
        millis = ttk.Spinbox(row, from_=0, to=999, textvariable=self.milliseconds, width=8, font=("Segoe UI", 14), command=self._countdown_edited)
        seconds.grid(row=1, column=0, sticky="w", pady=(2, 0))
        millis.grid(row=1, column=1, sticky="w", padx=(16, 0), pady=(2, 0))
        self.seconds.trace_add("write", self._countdown_edited)
        self.milliseconds.trace_add("write", self._countdown_edited)
        self.precharge = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            parent,
            text="Precharge (only when the countdown is under one second)",
            variable=self.precharge,
            command=self._countdown_edited,
        ).pack(anchor="w", pady=(8, 0))
        actions = ttk.Frame(parent)
        actions.pack(anchor="w", pady=(8, 0))
        self.review_btn = ttk.Button(actions, text="Review countdown", command=self.review_countdown)
        self.review_btn.pack(side="left")
        self.send_btn = ttk.Button(actions, text="Send countdown", command=self._on_send)
        self.send_btn.pack(side="left", padx=8)
        self.send_btn.state(["disabled"])

    def _build_pressure(self, parent: ttk.LabelFrame) -> None:
        ttk.Label(parent, text="Feet above the ground").pack(anchor="w")
        self.altitude = tk.StringVar(value="1500")
        self.altitude.trace_add("write", self._altitude_edited)
        ttk.Spinbox(parent, from_=0, to=70000, textvariable=self.altitude, width=8, font=("Segoe UI", 14)).pack(anchor="w", pady=(2, 0))
        ttk.Label(
            parent,
            text="The cutter fires on the way down, when the air pressure rises back to this altitude. Read the air, then set this altitude.",
            wraplength=640,
            style="Quiet.TLabel",
        ).pack(anchor="w", pady=(4, 0))
        actions = ttk.Frame(parent)
        actions.pack(anchor="w", pady=(8, 0))
        self.read_btn = ttk.Button(actions, text="Read the air", command=self._on_read)
        self.read_btn.pack(side="left")
        self.requote_btn = ttk.Button(actions, text="Recalculate", command=self.requote)
        self.requote_btn.pack(side="left", padx=8)
        self.flash_btn = ttk.Button(actions, text="Set this altitude", command=self._on_flash)
        self.flash_btn.pack(side="left")
        self._hide_pressure_actions()

    def refresh_ports(self) -> None:
        ports = [port for port in list_ports() if port["available"]]
        self._ids = {str(port["label"]): str(port["id"]) for port in ports}
        labels = list(self._ids)
        self.port_box.configure(values=labels or ["Practice (no cutter)"])
        current = self.port.get()
        known = current in self._ids or current in self._ids.values()
        if not known:
            self.port.set(labels[0] if labels else "Practice (no cutter)")
        status = self.app.status()
        self.log_line.set(f"Session log: {status['log_path']}")

    def _user_picked_port(self, _event=None) -> None:
        self._port_chosen_by_user = True

    def _select_known_cable(self) -> None:
        """Select the FTDI cutter cable from the port list. Nothing is opened."""
        if self._port_chosen_by_user or self.app.status().get("connected"):
            return
        try:
            from serial.tools import list_ports as serial_ports
        except ImportError:
            return
        preferred, _others = eid_port_order(serial_ports.comports())
        if not preferred:
            return
        found = preferred[0]
        for label, ident in self._ids.items():
            if ident == found:
                self.port.set(label)
                self.refresh_status()
                return

    def _run(self, status: str, work, apply) -> None:
        """Run a cutter exchange off the window thread, then update the screen."""
        if self._busy:
            return
        self._busy = True
        self.device_line.set(status)
        self._set_jobs_enabled(False)
        self.connect_btn.state(["disabled"])
        self.disconnect_btn.state(["disabled"])
        self.send_btn.state(["disabled"])

        def runner() -> None:
            try:
                result = work()
                error = None
            except Exception as exc:
                result = None
                error = exc
            self.root.after(0, lambda result=result, error=error: self._finish_run(result, error, apply))

        threading.Thread(target=runner, daemon=True).start()

    def _finish_run(self, result, error: Exception | None, apply) -> None:
        self._busy = False
        if error is not None:
            self.show({"ok": False, "message": str(error)})
            self.refresh_status()
            self._restore_buttons()
            return
        apply(result)
        self._restore_buttons()

    def _restore_buttons(self) -> None:
        connected = bool(self.app.status()["connected"])
        self._set_jobs_enabled(connected)
        self.send_btn.state(["disabled"])
        if connected:
            self.connect_btn.state(["disabled"])
            self.disconnect_btn.state(["!disabled"])
        else:
            self.connect_btn.state(["!disabled"])
            self.disconnect_btn.state(["disabled"])

    def _on_connect(self) -> None:
        port = self._selected_port()
        self._run("Connecting...", lambda: self.app.connect(port), self._apply_connect)

    def _on_disconnect(self) -> None:
        self._run("Disconnecting...", self.app.disconnect, self._apply_disconnect)

    def _on_send(self) -> None:
        seconds = self.seconds.get()
        milliseconds = self.milliseconds.get()
        precharge = self.precharge.get()
        self._run(
            "Sending the countdown...",
            lambda: self.app.countdown(seconds, milliseconds, precharge, True),
            self._apply_send,
        )

    def _on_read(self) -> None:
        altitude = self.altitude.get()
        self._run("Reading the air...", lambda: self.app.pressure_prepare(altitude, False), self._apply_pressure)

    def _on_flash(self) -> None:
        altitude = self.altitude.get()
        self._run("Setting the altitude...", lambda: self.app.pressure_commit(altitude), self._apply_flash)

    def _on_check(self) -> None:
        self._run("Checking the cutter...", self.app.battery, self._apply_check)

    def _selected_port(self) -> str:
        current = self.port.get()
        return self._ids.get(current, current)

    def refresh_status(self) -> None:
        status = self.app.status()
        self.log_line.set(f"Session log: {status['log_path']}")
        if not status["connected"]:
            chosen = self._selected_port()
            if chosen == "practice":
                self.device_line.set("Not connected. Practice runs this window without a cutter.")
            else:
                self.device_line.set(f"{chosen} is selected. Press Connect.")
            return
        barometer = "on" if status["barometer_enabled"] else "off"
        place = "the practice device" if status.get("port") == "practice" else str(status.get("port"))
        self.device_line.set(f"{status['serial']} on {place}. Barometer {barometer}.")

    def connect(self) -> None:
        self._apply_connect(self.app.connect(self._selected_port()))
        self._restore_buttons()

    def _apply_connect(self, data: dict) -> None:
        self.show(data)
        self.refresh_status()

    def disconnect(self) -> None:
        self._apply_disconnect(self.app.disconnect())
        self._restore_buttons()

    def _apply_disconnect(self, data: dict) -> None:
        self.quoted_altitude = None
        self.quote_ok = False
        self._hide_pressure_actions()
        self.cutter.show_disconnected()
        self.show(data)
        self.refresh_status()

    def review_countdown(self) -> None:
        data = self.app.countdown(self.seconds.get(), self.milliseconds.get(), self.precharge.get(), False)
        self.show(data)
        if data.get("ok") and data.get("sent"):
            self.send_btn.state(["!disabled"])
        else:
            self.send_btn.state(["disabled"])

    def send_countdown(self) -> None:
        self._apply_send(
            self.app.countdown(self.seconds.get(), self.milliseconds.get(), self.precharge.get(), True)
        )
        self._restore_buttons()

    def _apply_send(self, data: dict) -> None:
        self.send_btn.state(["disabled"])
        self.show(data)
        self.refresh_status()

    def read_pressure(self) -> None:
        self._apply_pressure(self.app.pressure_prepare(self.altitude.get(), False))
        self._restore_buttons()

    def requote(self) -> None:
        self._apply_pressure(self.app.pressure_requote(self.altitude.get()))

    def flash(self) -> None:
        """Write the firing pressure from the last air reading."""
        self._apply_flash(self.app.pressure_commit(self.altitude.get()))
        self._restore_buttons()

    def _apply_pressure(self, data: dict) -> None:
        self.show(data)
        self._hide_pressure_actions()
        quote = data.get("quote")
        if quote:
            self.quoted_altitude = float(quote["added_ft"])
            self.quote_ok = bool(data.get("ok"))
            if self.quote_ok:
                self.flash_btn.pack(side="left")
        self.refresh_status()

    def _hide_pressure_actions(self) -> None:
        self.requote_btn.pack_forget()
        self.flash_btn.pack_forget()

    def _apply_flash(self, data: dict) -> None:
        self.quoted_altitude = None
        self.quote_ok = False
        self._hide_pressure_actions()
        self.show(data)
        self.refresh_status()

    def check_battery(self) -> None:
        self._apply_check(self.app.battery())
        self._restore_buttons()

    def _apply_check(self, data: dict) -> None:
        self.show(data)
        self.refresh_status()

    def show(self, data: dict) -> None:
        kind = result_kind(data)
        text = result_text(data)
        self.result.configure(state="normal", bg=COLORS[kind])
        self.result.delete("1.0", "end")
        self.result.insert("1.0", text)
        self.result.configure(state="disabled")
        if "face" in data:
            self.cutter.show_face(data["face"])

    def _countdown_edited(self, *_args) -> None:
        self.send_btn.state(["disabled"])

    def _altitude_edited(self, *_args) -> None:
        if self.quoted_altitude is None:
            return
        try:
            current = float(self.altitude.get())
        except ValueError:
            current = None
        if current == self.quoted_altitude and self.quote_ok:
            return
        self.flash_btn.pack_forget()
        self.requote_btn.pack(side="left", padx=8)

    def _set_jobs_enabled(self, enabled: bool) -> None:
        state = ["!disabled"] if enabled else ["disabled"]
        for button in (self.review_btn, self.read_btn, self.requote_btn, self.flash_btn, self.battery_btn):
            button.state(state)


def main() -> None:
    root = tk.Tk()
    CutterWindow(root, App())
    root.mainloop()
