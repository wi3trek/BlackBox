import unittest

from eid.device import LinkError, Review
from eid.fake import review_from_program
from eid.wire import (
    IDENTIFY,
    LIVE_SAMPLE,
    OBSERVED_BARO_OFF_SAMPLE,
    OBSERVED_EVENT_862_42,
    OBSERVED_LIVE_950_8,
    OBSERVED_COUNTDOWN,
    OBSERVED_COUNTDOWN_PRECHARGE,
    OBSERVED_COUNTDOWN_PRECHARGE_RECORD,
    OBSERVED_COUNTDOWN_RECORD,
    OBSERVED_PRESSURE_1050,
    OBSERVED_PRESSURE_1050_RECORD,
    OBSERVED_RECORD,
    OBSERVED_SEND,
    RECEIVE,
    SAMPLE_DONE,
    SEND,
    SEND_DONE,
    encode_program,
    parse_record,
    parse_send,
)
from eid.link import (
    ProtocolNotLoaded,
    SerialLink,
    SerialSettings,
    capture_status,
    eid_port_order,
    list_ports,
    load_codec,
)
from eid.atmosphere import mbar_to_pa
from eid.program import Program, ProgramError


class MemoryTransport:
    def __init__(self) -> None:
        self.opened = None
        self.written = b""
        self.closed = False
        self.incoming = b""
        self.replies: list[bytes] = []
        self.fail_reads = 0
        self.resets = 0

    def open(self, port: str, settings: SerialSettings) -> None:
        self.opened = (port, settings)

    def write(self, payload: bytes) -> None:
        self.written += payload

    def read(self, first_byte_timeout: float = 6) -> bytes:
        if self.fail_reads:
            self.fail_reads -= 1
            raise LinkError("The unit did not answer.")
        if self.replies:
            return self.replies.pop(0)
        return self.incoming

    def reset_input(self) -> None:
        self.resets += 1

    def close(self) -> None:
        self.closed = True


class StubCodec:
    """Test double. These bytes are not an EID command set."""

    def encode_send(self, program: Program) -> bytes:
        return b"SEND"

    def encode_live_sample(self) -> bytes:
        return b"LIVE"

    def encode_read(self) -> bytes:
        return b"READ"

    def decode(self, payload: bytes) -> Review:
        return review_from_program(Program.idle(), 3.5)


class LinkTests(unittest.TestCase):
    def test_settings_match_the_options_dialog(self):
        settings = SerialSettings()
        self.assertEqual(settings.baud_rate, 1200)
        self.assertEqual(settings.data_bits, 8)
        self.assertEqual(settings.parity, "N")
        self.assertEqual(settings.stop_bits, 1)
        self.assertTrue(settings.confirmed)
        self.assertIn("COM4", settings.source)

    def test_live_port_is_not_opened_without_a_codec(self):
        transport = MemoryTransport()
        link = SerialLink("COM4", codec=None, transport=transport)
        with self.assertRaises(ProtocolNotLoaded):
            link.connect()
        self.assertIsNone(transport.opened)
        self.assertEqual(transport.written, b"")
        self.assertIn("count divided by 50", capture_status())
        self.assertEqual(load_codec().encode_read(), RECEIVE)

    def test_loaded_codec_writes_only_its_own_bytes(self):
        transport = MemoryTransport()
        link = SerialLink("COM4", codec=StubCodec(), transport=transport)
        link.connect()
        port, settings = transport.opened
        self.assertEqual(port, "COM4")
        self.assertEqual(settings.baud_rate, 1200)
        self.assertTrue(settings.confirmed)
        self.assertEqual(settings.parity, "N")
        self.assertEqual(settings.data_bits, 8)
        self.assertEqual(settings.stop_bits, 1)
        link.send(Program.countdown(1, 0, False))
        link.live_sample()
        review = link.read_back()
        self.assertEqual(transport.written, b"SENDLIVEREAD")
        self.assertEqual(review.battery_v, 3.5)
        self.assertEqual(link.programmed(), Program.countdown(1, 0, False))
        link.close()
        self.assertTrue(transport.closed)

    def test_observed_com11_record(self):
        self.assertEqual(LIVE_SAMPLE, b"\xff\x08")
        self.assertEqual(RECEIVE, b"\xff\x01")
        self.assertEqual(SAMPLE_DONE, b"Set")
        record = parse_record(OBSERVED_RECORD)
        self.assertEqual(record.flags_hex, "8C0")
        self.assertEqual(record.time_delay_ms, 3_600_000)
        self.assertEqual(record.output_raw, 85)
        self.assertEqual(record.p_raw, 12)
        self.assertEqual(record.initiation_code, 4)
        self.assertEqual(record.x_raw, 65529)
        self.assertEqual(record.y_raw, 0)
        self.assertEqual(record.z_raw, 529)
        self.assertEqual(record.differential_raw, 65535)
        self.assertTrue(record.differential_disabled)
        self.assertEqual(record.absolute_raw, 47652)
        self.assertEqual(record.battery_raw, 1043)
        self.assertEqual(record.thermistor_raw, 2198)

    def test_observed_send(self):
        self.assertEqual(IDENTIFY, b"\xff\x02")
        self.assertEqual(SEND, b"\xff\x04")
        self.assertEqual(SEND_DONE, b"---Set===")
        program = parse_send(OBSERVED_SEND)
        self.assertEqual(program.time_delay_ms, 3_600_000)
        self.assertEqual(program.absolute_mbar, 1100)
        self.assertEqual(program.differential_psf, 518.4)
        self.assertTrue(program.axes_disabled)
        self.assertEqual(program.tail.hex(), "550c04")
        self.assertFalse(program.time_delay_enabled)
        self.assertTrue(program.absolute_pressure_enabled)
        self.assertFalse(program.precharge)

    def test_captured_countdown_and_pressure_programs(self):
        countdown = parse_send(OBSERVED_COUNTDOWN)
        self.assertEqual(countdown.time_delay_ms, 10_000)
        self.assertEqual(countdown.absolute_mbar, 1100)
        self.assertTrue(countdown.time_delay_enabled)
        self.assertFalse(countdown.absolute_pressure_enabled)
        self.assertFalse(countdown.precharge)
        readback = parse_record(OBSERVED_COUNTDOWN_RECORD)
        self.assertEqual(readback.time_delay_ms, 10_000)
        self.assertEqual(readback.absolute_raw, 55_000)
        self.assertEqual(readback.p_raw, 12)
        self.assertEqual(readback.initiation_code, 2)
        self.assertEqual(readback.x_raw, 8191)

        charged = parse_send(OBSERVED_COUNTDOWN_PRECHARGE)
        self.assertTrue(charged.precharge)
        self.assertTrue(charged.time_delay_enabled)
        self.assertEqual(parse_record(OBSERVED_COUNTDOWN_PRECHARGE_RECORD).p_raw, 13)

        pressure = parse_send(OBSERVED_PRESSURE_1050)
        self.assertEqual(pressure.absolute_mbar, 1050)
        self.assertEqual(pressure.time_delay_ms, 3_600_000)
        self.assertTrue(pressure.absolute_pressure_enabled)
        self.assertFalse(pressure.time_delay_enabled)
        self.assertFalse(pressure.precharge)
        pressure_readback = parse_record(OBSERVED_PRESSURE_1050_RECORD)
        self.assertEqual(pressure_readback.absolute_raw, 52_500)
        self.assertEqual(pressure_readback.initiation_code, 4)

        sample = parse_record(OBSERVED_BARO_OFF_SAMPLE)
        self.assertEqual(sample.time_delay_ms, 10_000)
        self.assertEqual(sample.absolute_raw, 47613)
        self.assertNotEqual(sample.absolute_raw, 55_000)
        self.assertTrue(sample.differential_disabled)

    def test_codec_reproduces_the_captured_frames(self):
        codec = load_codec()
        self.assertEqual(codec.encode_send(Program.countdown(10, 0, False)), OBSERVED_COUNTDOWN)
        self.assertEqual(codec.encode_send(Program.countdown(10, 0, True)), OBSERVED_COUNTDOWN_PRECHARGE)
        self.assertEqual(codec.encode_send(Program.pressure(mbar_to_pa(1100))), OBSERVED_SEND)
        self.assertEqual(codec.encode_send(Program.pressure(mbar_to_pa(1050))), OBSERVED_PRESSURE_1050)
        self.assertEqual(codec.encode_live_sample(), LIVE_SAMPLE)
        countdown = codec.decode(OBSERVED_COUNTDOWN_RECORD.encode("ascii"))
        self.assertEqual(countdown.kind, "program")
        self.assertEqual(countdown.seconds, 10)
        self.assertEqual(countdown.milliseconds, 0)
        self.assertTrue(countdown.time_delay_primary)
        self.assertFalse(countdown.precharge)
        self.assertTrue(countdown.pressure_disabled)
        self.assertTrue(codec.decode(OBSERVED_COUNTDOWN_PRECHARGE_RECORD.encode("ascii")).precharge)
        pressure = codec.decode(OBSERVED_PRESSURE_1050_RECORD.encode("ascii"))
        self.assertFalse(pressure.time_delay_enabled)
        self.assertAlmostEqual(pressure.pressure_pa, mbar_to_pa(1050))
        sample = codec.decode(OBSERVED_BARO_OFF_SAMPLE.encode("ascii"))
        self.assertEqual(sample.kind, "live")
        self.assertTrue(sample.time_delay_enabled)
        self.assertFalse(sample.absolute_pressure_enabled)
        self.assertFalse(sample.pressure_disabled)
        self.assertAlmostEqual(sample.pressure_pa, mbar_to_pa(47613 / 50))
        room = codec.decode(OBSERVED_LIVE_950_8.encode("ascii"))
        self.assertEqual(room.kind, "live")
        self.assertFalse(room.pressure_disabled)
        self.assertAlmostEqual(room.pressure_pa, mbar_to_pa(950.8))
        event = codec.decode(OBSERVED_EVENT_862_42.encode("ascii"))
        self.assertAlmostEqual(event.pressure_pa, mbar_to_pa(862.42))
        self.assertAlmostEqual(sample.battery_v, 1048 / 204.8, places=3)
        with self.assertRaises(ProgramError):
            encode_program(Program.idle())
        with self.assertRaises(ProgramError):
            encode_program(
                Program(
                    time_delay_enabled=True,
                    seconds=10,
                    milliseconds=0,
                    time_delay_primary=True,
                    precharge=False,
                    absolute_pressure_enabled=True,
                    absolute_pressure_pa=mbar_to_pa(1100),
                )
            )

    def test_serial_link_identifies_then_sends_the_captured_countdown(self):
        transport = MemoryTransport()
        transport.replies = [
            b"---SERIALV21618N848===",
            SEND_DONE,
            OBSERVED_COUNTDOWN_RECORD.encode("ascii"),
        ]
        link = SerialLink("COM11", codec=load_codec(), transport=transport)
        info = link.connect()
        self.assertEqual(info.serial, "21618848")
        self.assertTrue(info.usb_powered)
        link.send(Program.countdown(10, 0, False))
        review = link.read_back()
        self.assertEqual(review.kind, "program")
        self.assertEqual(review.seconds, 10)
        self.assertFalse(review.precharge)
        self.assertEqual(transport.written, IDENTIFY + OBSERVED_COUNTDOWN + RECEIVE)
        link.close()
        self.assertTrue(transport.closed)

    def test_a_silent_program_is_not_sent_twice(self):
        transport = MemoryTransport()
        transport.incoming = b"---SERIALV21618N848==="
        link = SerialLink("COM11", codec=load_codec(), transport=transport)
        link.connect()
        transport.written = b""
        transport.fail_reads = 1
        with self.assertRaises(LinkError):
            link.send(Program.countdown(5, 0, False))
        self.assertEqual(transport.written.count(b"\xff\x04"), 1)
        self.assertEqual(len(transport.written), 19)
        self.assertEqual(transport.resets, 0)
        link.close()

    def test_a_silent_identify_is_sent_again(self):
        transport = MemoryTransport()
        transport.incoming = b"---SERIALV21618N848==="
        transport.fail_reads = 1
        link = SerialLink("COM11", codec=load_codec(), transport=transport)
        info = link.connect()
        self.assertEqual(info.serial, "21618848")
        self.assertEqual(transport.written, IDENTIFY + IDENTIFY)
        self.assertEqual(transport.resets, 1)

    def test_bluetooth_ports_are_not_probed(self):
        from types import SimpleNamespace

        entries = [
            SimpleNamespace(device="COM3", vid=None, pid=None, description="Standard Serial over Bluetooth link (COM3)"),
            SimpleNamespace(device="COM5", vid=None, pid=None, description="Standard Serial over Bluetooth link (COM5)"),
            SimpleNamespace(device="COM11", vid=0x0403, pid=0x6015, description="USB Serial Port (COM11)"),
            SimpleNamespace(device="COM8", vid=0x1234, pid=0x1, description="Some other USB serial"),
        ]
        preferred, others = eid_port_order(entries)
        self.assertEqual(preferred, ["COM11"])
        self.assertEqual(others, ["COM8"])

    def test_port_list_offers_the_practice_device(self):
        ports = list_ports()
        self.assertEqual(ports[0]["id"], "practice")
        self.assertTrue(ports[0]["available"])
        for port in ports[1:]:
            self.assertTrue(port["available"])


if __name__ == "__main__":
    unittest.main()
