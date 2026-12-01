"""Serial port settings and the codec learned from the COM11 capture.

Line settings are 1200 baud, 8 data bits, no parity, one stop bit. Sends use
the countdown and absolute-pressure frames captured from EID Mission Control.
A program with both of those triggers on is refused. A live sample's
absolute pressure is the count divided by 50.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

from eid.atmosphere import altitude_ft_to_pressure_pa, inhg_to_pa
from eid.device import DeviceInfo, LinkError, Review
from eid.program import Program
from eid.wire import (
    IDENTIFY,
    LIVE_SAMPLE,
    RECEIVE,
    SAMPLE_DONE,
    SEND_DONE,
    encode_program,
    parse_record,
    review_from_record,
)

@dataclass(frozen=True)
class SerialSettings:
    baud_rate: int = 1200
    data_bits: int = 8
    parity: str = "N"
    stop_bits: float = 1
    confirmed: bool = True
    source: str = (
        "From EID Mission Control Options: COM4, parity none, 1200 baud, "
        "one stop bit, 8 data bits."
    )


class ProtocolNotLoaded(LinkError):
    """Refusing to open a live unit or write bytes."""


class Codec(Protocol):
    """Byte mapping learned from a capture. Not a guess."""

    def encode_send(self, program: Program) -> bytes: ...

    def encode_live_sample(self) -> bytes: ...

    def encode_read(self) -> bytes: ...

    def decode(self, payload: bytes) -> Review: ...


def capture_status(path: Path | None = None) -> str:
    del path
    return (
        "Countdown and absolute pressure use the frames captured on COM11. "
        "A live sample's absolute pressure is the count divided by 50."
    )


class EidCodec:
    """Bytes from the COM11 capture. This class does not open a port."""

    def encode_identify(self) -> bytes:
        return IDENTIFY

    def encode_send(self, program: Program) -> bytes:
        return encode_program(program)

    def encode_live_sample(self) -> bytes:
        return LIVE_SAMPLE

    def encode_read(self) -> bytes:
        return RECEIVE

    def decode_identity(self, payload: bytes) -> str:
        try:
            text = payload.decode("ascii")
        except UnicodeDecodeError as exc:
            raise LinkError("The unit did not identify.") from exc
        if not text.startswith("---SERIALV") or not text.endswith("==="):
            raise LinkError("The unit did not identify.")
        body = text[len("---SERIALV") : -len("===")]
        left, separator, right = body.partition("N")
        if separator != "N" or not left.isdigit() or not right.isdigit():
            raise LinkError("The unit did not identify.")
        return left + right

    def accept_send_ack(self, payload: bytes) -> None:
        if payload != SEND_DONE:
            raise LinkError("The unit did not confirm the program.")

    def accept_sample_ack(self, payload: bytes) -> None:
        if payload != SAMPLE_DONE:
            raise LinkError("The unit did not take a live sample.")

    def decode(self, payload: bytes) -> Review:
        try:
            record = parse_record(payload)
        except (UnicodeDecodeError, ValueError) as exc:
            raise LinkError("The unit did not return an EEPROM record.") from exc
        return review_from_record(record)


def load_codec(path: Path | None = None) -> EidCodec:
    del path
    return EidCodec()


class Transport(Protocol):
    def open(self, port: str, settings: SerialSettings) -> None: ...

    def write(self, payload: bytes) -> None: ...

    def read(self) -> bytes: ...

    def close(self) -> None: ...


class SerialTransport:
    """1200 8N1 port. Reads one reply, through === or the three bytes Set."""

    def __init__(self) -> None:
        self._port = None

    def open(self, port: str, settings: SerialSettings) -> None:
        import serial

        try:
            self._port = serial.Serial(
                port,
                baudrate=settings.baud_rate,
                bytesize=settings.data_bits,
                parity=settings.parity,
                stopbits=settings.stop_bits,
                timeout=6,
                write_timeout=3,
            )
        except serial.SerialException as exc:
            raise LinkError(f"Could not open {port}.") from exc
        self._port.reset_input_buffer()

    def write(self, payload: bytes) -> None:
        import serial

        port = self._require()
        try:
            for byte in payload:
                port.write(bytes((byte,)))
            port.flush()
        except serial.SerialException as exc:
            raise LinkError("The unit disconnected.") from exc

    def read(self, first_byte_timeout: float = 6) -> bytes:
        import serial

        port = self._require()
        previous = port.timeout
        port.timeout = first_byte_timeout
        buf = bytearray()
        try:
            while True:
                try:
                    chunk = port.read(1)
                except serial.SerialException as exc:
                    raise LinkError("The unit disconnected.") from exc
                if not chunk:
                    if buf:
                        raise LinkError("The unit stopped answering mid-reply.")
                    raise LinkError("The unit did not answer.")
                buf.extend(chunk)
                port.timeout = 0.5
                if bytes(buf) == SAMPLE_DONE or buf.endswith(b"==="):
                    return bytes(buf)
        finally:
            port.timeout = previous

    def reset_input(self) -> None:
        port = self._require()
        port.reset_input_buffer()

    def close(self) -> None:
        if self._port is not None:
            self._port.close()
            self._port = None

    def _require(self):
        if self._port is None:
            raise LinkError("The port is closed.")
        return self._port


class SerialLink:
    """COM link. Writes only what a loaded codec encodes, and only after connect."""

    def __init__(
        self,
        port: str,
        codec: Codec | None = None,
        settings: SerialSettings | None = None,
        transport: Transport | None = None,
    ) -> None:
        self.port = port
        self.codec = codec
        self.settings = settings or SerialSettings()
        self._transport = transport
        self._opened = False
        self._program = Program.idle()
        self._review: Review | None = None
        self.barometer_enabled = False
        self.info = DeviceInfo(
            serial="",
            min_pressure_pa=0,
            max_pressure_pa=0,
            usb_powered=True,
        )

    def connect(self) -> DeviceInfo:
        if self.codec is None:
            raise ProtocolNotLoaded(capture_status())
        if self._transport is None:
            raise ProtocolNotLoaded(capture_status())
        self._transport.open(self.port, self.settings)
        self._opened = True
        try:
            identify = getattr(self.codec, "encode_identify", None)
            if identify is not None:
                serial = self.codec.decode_identity(self._exchange(identify()))
                self.info = DeviceInfo(
                    serial=serial,
                    min_pressure_pa=altitude_ft_to_pressure_pa(65_000),
                    max_pressure_pa=inhg_to_pa(32.0),
                    usb_powered=True,
                )
        except Exception:
            self.close()
            raise
        return self.info

    def send(self, program: Program) -> None:
        codec = self._codec()
        frame = codec.encode_send(program)
        accept = getattr(codec, "accept_send_ack", None)
        if accept is None:
            self._write(frame)
        else:
            accept(self._exchange(frame))
        # The cutter writes EEPROM before it will take another command.
        time.sleep(0.5)
        self._program = program

    def live_sample(self) -> None:
        codec = self._codec()
        frame = codec.encode_live_sample()
        accept = getattr(codec, "accept_sample_ack", None)
        if accept is None:
            self._write(frame)
        else:
            accept(self._exchange(frame))
        # Mission Control waited 1.2 s after "Set" before the next command.
        # Sending sooner is when this cutter stops answering.
        time.sleep(1.25)

    def read_back(self) -> Review:
        payload = self._exchange(self._codec().encode_read())
        self._review = self._codec().decode(payload)
        self.barometer_enabled = (
            self._review.absolute_pressure_enabled and not self._review.pressure_disabled
        )
        return self._review

    def programmed(self) -> Program:
        return self._program

    def close(self) -> None:
        if self._opened and self._transport is not None:
            self._transport.close()
        self._opened = False

    def _codec(self) -> Codec:
        if self.codec is None or not self._opened or self._transport is None:
            raise ProtocolNotLoaded(capture_status())
        return self.codec

    def _write(self, payload: bytes) -> None:
        self._codec()
        if self._transport is None:
            raise ProtocolNotLoaded(capture_status())
        self._transport.write(payload)

    def _exchange(self, payload: bytes) -> bytes:
        """Write a command and read its reply.

        A program (FF 04) is sent once. Sending it again while the cutter is
        still storing the first copy is what leaves the unit silent. Identify,
        receive, and live sample may be sent one more time if the reply is silent.
        """
        self._codec()
        if self._transport is None:
            raise ProtocolNotLoaded(capture_status())
        program_write = payload.startswith(b"\xff\x04")
        attempts = 1 if program_write else 2
        first_byte_timeout = 12 if program_write else 6
        error: LinkError | None = None
        for attempt in range(attempts):
            try:
                self._transport.write(payload)
                read = self._transport.read
                try:
                    return read(first_byte_timeout=first_byte_timeout)
                except TypeError:
                    return read()
            except LinkError as exc:
                error = exc
                if attempt + 1 < attempts:
                    reset = getattr(self._transport, "reset_input", None)
                    if reset is not None:
                        reset()
                    time.sleep(0.25)
        assert error is not None
        raise error


def eid_port_order(entries) -> tuple[list[str], list[str]]:
    """FTDI cutter cables first, then other USB serial ports.

    Bluetooth links are left out. Opening one can stall the window for a
    long time, and these cutters are not on those ports.
    """
    preferred: list[str] = []
    others: list[str] = []
    for entry in entries:
        if entry.vid is None:
            continue
        description = (entry.description or "").lower()
        if "bluetooth" in description:
            continue
        if entry.vid == 0x0403 and entry.pid == 0x6015:
            preferred.append(entry.device)
        else:
            others.append(entry.device)
    return preferred, others


def find_eid_port() -> str | None:
    """Return the COM port for the cutter cable.

    The FTDI cable is tried with the captured identify command. If that
    cable is present but does not answer, it is still the port to select.
    Bluetooth ports are not opened.
    """
    try:
        import serial
        from serial.tools import list_ports as serial_ports
    except ImportError:
        return None
    from eid.wire import IDENTIFY

    preferred, others = eid_port_order(serial_ports.comports())
    for device in preferred:
        if _answers_identify(device, serial, IDENTIFY):
            return device
    if preferred:
        return preferred[0]
    for device in others:
        if _answers_identify(device, serial, IDENTIFY):
            return device
    return None


def _answers_identify(device: str, serial, identify: bytes) -> bool:
    try:
        port = serial.Serial(
            device,
            baudrate=1200,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=1.2,
            write_timeout=1.2,
        )
    except serial.SerialException:
        return False
    try:
        port.reset_input_buffer()
        for byte in identify:
            port.write(bytes((byte,)))
        port.flush()
        buf = bytearray()
        while len(buf) <= 80:
            chunk = port.read(1)
            if not chunk:
                return False
            buf.extend(chunk)
            port.timeout = 0.3
            if buf.endswith(b"==="):
                return bytes(buf).startswith(b"---SERIAL")
        return False
    except serial.SerialException:
        return False
    finally:
        port.close()


def list_ports() -> list[dict[str, object]]:
    ports: list[dict[str, object]] = [
        {"id": "practice", "label": "Practice (no cutter)", "available": True}
    ]
    try:
        from serial.tools import list_ports as serial_ports
    except ImportError:
        return ports
    for entry in serial_ports.comports():
        ports.append(
            {
                "id": entry.device,
                "label": entry.device if not entry.description or entry.description == "n/a" else f"{entry.device} — {entry.description}",
                "available": True,
            }
        )
    return ports
