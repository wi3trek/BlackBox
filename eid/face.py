"""A picture of the cutter with the confirmed settings drawn on it."""

from __future__ import annotations

import tkinter as tk

CONFIRMED = "#1f7a3a"
UNCONFIRMED = "#a33b32"
READ = "#2f5f8a"
ASLEEP = "#8a8478"
PAPER = "#f7f4ee"
HOUSING = "#2a2f36"
HOUSING_EDGE = "#4a515c"


class CutterFace(tk.Canvas):
    """The EID body, with an overlay that shows only read-back settings."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(
            master,
            width=700,
            height=250,
            bg="#f3efe6",
            highlightthickness=0,
            borderwidth=0,
        )
        self.show_disconnected()

    def readout(self) -> str:
        parts = [self.itemcget(item, "text") for item in self.find_withtag("copy")]
        return "\n".join(part for part in parts if part)

    def lamp(self) -> str:
        items = self.find_withtag("lamp")
        if not items:
            return ""
        return str(self.itemcget(items[0], "fill"))

    def show_disconnected(self) -> None:
        self._draw(
            {
                "confirmed": None,
                "headline": "Not connected",
                "serial": "",
                "mode": "",
                "primary": "No cutter",
                "lines": [],
            }
        )

    def show_face(self, face: dict) -> None:
        self._draw(face)

    def _draw(self, face: dict) -> None:
        self.delete("all")
        confirmed = face.get("confirmed")
        mode = face.get("mode")
        if confirmed is False:
            ink = UNCONFIRMED
        elif mode in ("Countdown", "Pressure"):
            ink = CONFIRMED
        elif confirmed is True:
            ink = READ
        else:
            ink = ASLEEP
        self._housing(ink)
        self._overlay(face, ink)

    def _housing(self, ink: str) -> None:
        self.create_rectangle(36, 78, 248, 214, fill=HOUSING, outline=HOUSING_EDGE, width=2)
        self.create_rectangle(48, 96, 236, 200, fill="#1b1f25", outline="")
        self.create_text(142, 118, text="EID", fill="#8e97a3", font=("Segoe UI", 18, "bold"))
        self.create_oval(118, 36, 166, 84, fill="#c5c8ce", outline="#6d727a", width=2)
        self.create_oval(128, 46, 156, 74, fill=ink, outline="")
        self.create_rectangle(18, 132, 36, 160, fill="#5c636e", outline="")
        self.create_rectangle(0, 142, 18, 150, fill="#24282d", outline="")
        self.create_oval(228, 118, 248, 138, fill=ink, outline="#111418", width=2, tags="lamp")

    def _overlay(self, face: dict, ink: str) -> None:
        self.create_rectangle(286, 28, 676, 226, fill="#d9d3c8", outline="")
        self.create_rectangle(278, 22, 668, 220, fill=PAPER, outline=ink, width=3)
        self.create_rectangle(278, 22, 668, 58, fill=ink, outline="")
        self.create_text(
            292,
            40,
            text=str(face.get("headline") or ""),
            anchor="w",
            fill="white",
            font=("Segoe UI", 14, "bold"),
            tags="copy",
        )
        serial = str(face.get("serial") or "")
        if serial:
            self.create_text(
                650,
                40,
                text=serial,
                anchor="e",
                fill="white",
                font=("Segoe UI", 11),
                tags="copy",
            )
        mode = str(face.get("mode") or "")
        if mode:
            self.create_text(
                296,
                78,
                text=mode,
                anchor="w",
                fill="#5c584f",
                font=("Segoe UI", 11),
                tags="copy",
            )
        self.create_text(
            296,
            112,
            text=str(face.get("primary") or ""),
            anchor="w",
            fill="#1c1a16",
            font=("Segoe UI", 22, "bold"),
            tags="copy",
        )
        y = 152
        for line in face.get("lines") or []:
            self.create_text(
                296,
                y,
                text=str(line),
                anchor="w",
                fill="#1c1a16",
                font=("Segoe UI", 13),
                tags="copy",
            )
            y += 24
