import tempfile
import unittest
from pathlib import Path

from eid.atmosphere import altitude_ft_to_pressure_pa, pressure_pa_to_altitude_ft
from eid.fake import FakeDevice
from eid.program import Program
from eid.workflows import (
    check_battery,
    flight_battery_percent,
    commit,
    countdown_program,
    deployment_quote,
    ensure_barometer,
    read_live_pressure,
)


class WorkflowTests(unittest.TestCase):
    def test_countdown_matches_and_leaves_pressure_off(self):
        preview = countdown_program(12, 250, False)
        self.assertTrue(preview.ok)
        self.assertIsNone(preview.caution)
        device = FakeDevice()
        device.connect()
        result = commit(device, preview.sent)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(device.programmed().seconds, 12)
        self.assertEqual(device.programmed().milliseconds, 250)
        self.assertFalse(device.programmed().precharge)
        self.assertFalse(device.programmed().absolute_pressure_enabled)

    def test_short_countdown_cautions_until_precharge_is_on(self):
        bare = countdown_program(0, 200, False)
        self.assertIn("precharge", bare.caution.lower())
        charged = countdown_program(0, 200, True)
        self.assertIn("standby", charged.caution.lower())
        device = FakeDevice()
        device.connect()
        result = commit(device, charged.sent)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(device.programmed().precharge)

    def test_countdown_readback_mismatch(self):
        device = FakeDevice()
        device.connect()
        device.corrupt_milliseconds = 1
        result = commit(device, Program.countdown(10, 0, False))
        self.assertFalse(result.ok)
        self.assertIn("countdown", result.message.lower())
        self.assertNotIn("deployment setpoint", result.message)

    def test_live_air_is_read_during_a_countdown_without_writing(self):
        device = FakeDevice()
        device.connect()
        commit(device, Program.countdown(10, 0, False))
        sends = len(device.sends)
        blocked = ensure_barometer(device, confirm_holding=True)
        self.assertTrue(blocked.needs_holding)
        self.assertFalse(blocked.wrote)
        self.assertEqual(len(device.sends), sends)
        self.assertEqual(device.programmed(), Program.countdown(10, 0, False))

        sample = read_live_pressure(device)
        self.assertTrue(sample.ok, sample.message)
        self.assertAlmostEqual(sample.altitude_ft, 5_000, delta=0.1)
        self.assertAlmostEqual(sample.battery_v, 3.61)
        self.assertEqual(device.programmed(), Program.countdown(10, 0, False))

        quoted = deployment_quote(
            sample.pressure_pa,
            1_500,
            sample.battery_v,
            device.info.min_pressure_pa,
            device.info.max_pressure_pa,
        )
        self.assertTrue(quoted.ok, quoted.message)
        self.assertAlmostEqual(quoted.quote.target_altitude_ft, 6_500, delta=0.1)
        self.assertAlmostEqual(
            quoted.quote.deployment_pressure_pa,
            altitude_ft_to_pressure_pa(6_500),
            delta=1.0,
        )
        self.assertNotAlmostEqual(
            quoted.quote.deployment_pressure_pa,
            device.info.max_pressure_pa,
            delta=100,
        )

        result = commit(device, Program.pressure(quoted.quote.deployment_pressure_pa))
        self.assertTrue(result.ok, result.message)
        self.assertAlmostEqual(
            pressure_pa_to_altitude_ft(device.programmed().absolute_pressure_pa),
            6_500,
            delta=0.1,
        )

        again = ensure_barometer(device, confirm_holding=False)
        self.assertFalse(again.needs_holding)
        self.assertEqual(len(device.sends), sends + 1)

    def test_pressure_readback_mismatch_and_dropped_link(self):
        device = FakeDevice()
        device.connect()
        sample = read_live_pressure(device)
        quoted = deployment_quote(
            sample.pressure_pa, 1_000, sample.battery_v, device.info.min_pressure_pa, device.info.max_pressure_pa
        )
        device.corrupt_pressure_pa = altitude_ft_to_pressure_pa(1_000)
        result = commit(device, Program.pressure(quoted.quote.deployment_pressure_pa))
        self.assertFalse(result.ok)
        self.assertIn("not at the deployment setpoint", result.message)

    def test_wireless_left_on_fails_the_readback(self):
        device = FakeDevice()
        device.connect()
        device.corrupt_wireless = True
        result = commit(device, Program.countdown(5, 0, False))
        self.assertFalse(result.ok)
        self.assertIn("wireless", result.message)

    def test_flight_pack_percentage_stops_at_cable_voltage(self):
        self.assertEqual(flight_battery_percent(3.0), 0)
        self.assertEqual(flight_battery_percent(3.3), 50)
        self.assertEqual(flight_battery_percent(3.61), 100)
        self.assertIsNone(flight_battery_percent(5.07))

    def test_battery_does_not_change_the_program_when_the_barometer_is_off(self):
        device = FakeDevice()
        device.connect()
        before = device.programmed()
        result = check_battery(device)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.program_unchanged)
        self.assertAlmostEqual(result.voltage, 3.61)
        self.assertEqual(result.percent, 100)
        self.assertIn("100%", result.message)
        self.assertEqual(device.programmed(), before)
        self.assertEqual(device.read_back().kind, "live")
        self.assertFalse(device.read_back().absolute_pressure_enabled)
        self.assertAlmostEqual(device.read_back().pressure_pa, device.ambient_pressure_pa)

    def test_battery_after_a_countdown_keeps_that_countdown(self):
        device = FakeDevice()
        device.connect()
        commit(device, Program.countdown(8, 0, True))
        result = check_battery(device)
        self.assertTrue(result.program_unchanged)
        self.assertEqual(device.programmed(), Program.countdown(8, 0, True))

    def test_negative_and_too_high_altitude(self):
        low = deployment_quote(altitude_ft_to_pressure_pa(5_000), -10, None, 1, 200_000)
        self.assertFalse(low.ok)
        high = deployment_quote(altitude_ft_to_pressure_pa(5_000), 70_000, None, 1, 200_000)
        self.assertFalse(high.ok)
        self.assertIn("65,617", high.message)


class AppTests(unittest.TestCase):
    def test_app_pressure_and_battery(self):
        from eid.service import App

        with tempfile.TemporaryDirectory() as directory:
            app = App(log_path=Path(directory) / "session.log")
            app.connect("practice")
            quoted = app.pressure_prepare(1500, False)
            self.assertTrue(quoted["ok"], quoted)
            self.assertFalse(quoted.get("needs_holding", False))
            self.assertEqual(quoted["quote"]["current_altitude"], "5,000 ft")
            self.assertEqual(quoted["quote"]["target_altitude"], "6,500 ft")
            self.assertIn("V", quoted["quote"]["battery"])
            flashed = app.pressure_commit(1500)
            self.assertTrue(flashed["ok"], flashed)
            self.assertIn("Pass", flashed["message"])
            self.assertEqual(flashed["sent"]["absolute_pressure"], flashed["readback"]["absolute_pressure"])
            self.assertEqual(flashed["readback"]["precharge"], False)
            battery = app.battery()
            self.assertTrue(battery["ok"], battery)
            self.assertEqual(battery["voltage"], "3.61 V")
            self.assertEqual(battery["percent"], 100)
            self.assertIn("100%", battery["message"])
            self.assertIn("mbar", battery["message"])
            self.assertIn("PA 6,500 ft", battery["message"])
            self.assertIn("AGL 1,500 ft", battery["message"])
            self.assertTrue(battery["program_unchanged"])
            self.assertIn("did not change the program", battery["review_note"].lower())
            still = app.pressure_prepare(2000, False)
            self.assertFalse(still.get("needs_holding", False))
            self.assertEqual(still["quote"]["target_altitude"], "7,000 ft")


class WindowTests(unittest.TestCase):
    def test_desktop_window_runs_the_three_jobs(self):
        import tkinter as tk

        from eid.service import App
        from eid.window import CutterWindow

        with tempfile.TemporaryDirectory() as directory:
            root = tk.Tk()
            root.withdraw()
            try:
                window = CutterWindow(root, App(log_path=Path(directory) / "session.log"), autodetect=False)
                self.assertEqual(window.root.title(), "EID cutter")
                window.connect()
                self.assertIn("PRACTICE-001", window.device_line.get())
                self.assertIn("On the cutter", window.cutter.readout())
                self.assertIn("No fire setting", window.cutter.readout())
                window.review_countdown()
                self.assertIn("ready to send", window.result.get("1.0", "end"))
                self.assertIn("No fire setting", window.cutter.readout())
                window.send_countdown()
                self.assertIn("Pass", window.result.get("1.0", "end"))
                self.assertIn("Written and confirmed", window.cutter.readout())
                self.assertIn("10.000 s", window.cutter.readout())
                self.assertEqual(window.cutter.lamp(), "#1f7a3a")

                window.read_pressure()
                self.assertIn("6,500 ft", window.result.get("1.0", "end"))
                self.assertIn("10.000 s", window.cutter.readout())
                window.flash()
                self.assertIn("6,500 ft", window.result.get("1.0", "end"))
                self.assertIn("Pass", window.result.get("1.0", "end"))
                self.assertNotIn("barometer is off", window.result.get("1.0", "end").lower())
                self.assertIn("6,500 ft PA", window.cutter.readout())
                self.assertIn("Written and confirmed", window.cutter.readout())

                window.altitude.set("2000")
                window.requote()
                window.flash()
                flashed = window.result.get("1.0", "end")
                self.assertIn("Pass", flashed)
                self.assertIn("7,000 ft", flashed)
                self.assertIn("7,000 ft PA", window.cutter.readout())
                held = window.cutter.readout()
                self.assertIn("Firing pressure:", flashed)
                self.assertIn("Air right now:", flashed)
                self.assertIn("inHg", flashed)
                self.assertIn("mbar", flashed)

                window.check_battery()
                battery = window.result.get("1.0", "end")
                self.assertIn("Firing pressure:", battery)
                self.assertIn("AGL:", battery)
                self.assertIn("3.61 V", battery)
                self.assertIn("did not change the program", battery.lower())
                self.assertIn("Barometer on", window.device_line.get())
                self.assertEqual(window.cutter.readout(), held)

                window.port.set("COM99")
                window.connect()
                self.assertIn("Could not open COM99", window.result.get("1.0", "end"))
                self.assertIn("PRACTICE-001", window.device_line.get())
                self.assertEqual(window.cutter.readout(), held)
            finally:
                root.destroy()


if __name__ == "__main__":
    unittest.main()
