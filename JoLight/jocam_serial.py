"""Existing stock SSCMA serial protocol and finite camera adapter.

An explicitly selected local serial port only, with the original six commands.
No enumeration, firmware, configuration, automatic reconnect or retry. A failed
transaction retires this transport; a new explicit session may be needed.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import math
import json
import re
import threading
import time

from .jocam_endpoints import _device_id
from .jocam_pairing import _role
from .jocam_protocol import JoCamError, JoCamProtocolError, _parse_event, _decode_jpeg
from .jocam_transaction import (
    SSCMATransaction, SIMPLE, RESULTS, MAX_EVENTS, MAX_TRANSACTION_BYTES,
    MAX_DIAGNOSTIC_LINES, inspect_transaction,
)
from .kicam_transport import UnifiedFrame, _number, _list

MAX_SERIAL_LINE = 3_000_000
DEFAULT_TIMEOUT = 8.0
QUIET_DRAIN_SECONDS = .08
_COMMANDS = SIMPLE | RESULTS


class JoCamTimeout(JoCamError):
    pass


def _port(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"(?:COM[1-9][0-9]{0,3}|/dev/(?:tty[A-Za-z0-9._-]+|serial/by-id/[A-Za-z0-9._:-]+|pts/[0-9]+))", value):
        raise ValueError("explicit local serial endpoint required")
    if value.rsplit("/", 1)[-1] in (".", ".."):
        raise ValueError("invalid serial endpoint")
    return value


def _timeout(value, minimum, maximum):
    if type(value) not in (int, float) or not minimum <= value <= maximum or not math.isfinite(value):
        raise ValueError("invalid serial timeout")
    return value


class SSCMASerialTransport:
    def __init__(self, port: str, baudrate: int = 921600, serial_factory=None,
                 ready_timeout: float = 3.0):
        self.endpoint = _port(port)
        _timeout(ready_timeout, 0, 5)
        if type(baudrate) is not int or not 1 <= baudrate <= 4_000_000:
            raise ValueError("invalid baud rate")
        if serial_factory is None:
            try:
                import serial
            except ImportError as exc:
                raise JoCamError("pyserial is required for actual serial I/O") from exc
            serial_factory = serial.Serial
        self._lock = threading.Lock()
        self._closed = False
        self._retired = False
        self.parser_failures = 0
        self.ready_seen = False
        try:
            self._serial = serial_factory(port=port, baudrate=baudrate, timeout=.15, write_timeout=1)
        except Exception as exc:
            raise JoCamError("could not open selected serial endpoint") from exc
        try:
            self._wait_ready(ready_timeout)
        except Exception:
            self.close()
            raise

    def _read_chunk(self, buffer):
        # pyserial read_until can return a partial line on timeout. Never parse
        # it as a complete reply, or silently discard its prefix.
        chunk = self._serial.read_until(b"\n", MAX_SERIAL_LINE + 1 - len(buffer))
        if not isinstance(chunk, bytes) or len(buffer) + len(chunk) > MAX_SERIAL_LINE:
            raise JoCamProtocolError("serial line size limit")
        buffer.extend(chunk)
        if b"\n" in buffer:
            if buffer.find(b"\n") != len(buffer) - 1:
                raise JoCamProtocolError("unexpected combined serial lines")
            raw = bytes(buffer)
            buffer.clear()
            return raw, len(chunk)
        return None, len(chunk)

    def _wait_ready(self, timeout):
        deadline = time.monotonic() + timeout
        buffer = bytearray()
        lines = total = 0
        while time.monotonic() < deadline and lines < MAX_DIAGNOSTIC_LINES:
            raw, count = self._read_chunk(buffer)
            total += count
            if total > MAX_TRANSACTION_BYTES:
                raise JoCamProtocolError("serial startup size limit")
            if raw is None:
                continue
            lines += 1
            start = raw.find(b"{")
            if start < 0:
                continue
            try:
                event = _parse_event(raw[start:].strip())
            except JoCamProtocolError:
                self.parser_failures += 1
                continue
            if (event.name == "INIT@STAT?" and event.code == 0
                    and isinstance(event.data, dict) and type(event.data.get("is_ready")) is int
                    and event.data["is_ready"] == 1):
                self.ready_seen = True
                return

    def transact(self, command: str, timeout: float = DEFAULT_TIMEOUT) -> SSCMATransaction:
        if not isinstance(command, str) or command not in _COMMANDS:
            raise JoCamError("unsupported SSCMA command")
        _timeout(timeout, .1, 30)
        with self._lock:
            if self._closed or self._retired:
                raise JoCamError("serial transport closed or retired")
            started = time.monotonic_ns()
            deadline = time.monotonic() + timeout
            first = completion_at = None
            events = []
            diagnostics = []
            buffer = bytearray()
            total = 0
            name = _COMMANDS[command]
            try:
                self._serial.reset_input_buffer()
                wire = (command + "\r\n").encode("ascii")
                if self._serial.write(wire) != len(wire):
                    raise JoCamError("incomplete serial write")
                while time.monotonic() < deadline:
                    if completion_at is not None and not buffer and time.monotonic() - completion_at >= QUIET_DRAIN_SECONDS:
                        break
                    raw, count = self._read_chunk(buffer)
                    total += count
                    if total > MAX_TRANSACTION_BYTES:
                        raise JoCamProtocolError("serial transaction size limit")
                    if raw is None:
                        if count and completion_at is not None:
                            completion_at = time.monotonic()
                        continue
                    now = time.monotonic_ns()
                    if first is None:
                        first = now
                    start = raw.find(b"{")
                    if start < 0:
                        if len(diagnostics) < MAX_DIAGNOSTIC_LINES:
                            diagnostics.append("non-JSON serial line")
                        if completion_at is not None:
                            completion_at = time.monotonic()
                        continue
                    try:
                        event = _parse_event(raw[start:].strip(), now)
                    except JoCamProtocolError:
                        self.parser_failures += 1
                        raise
                    if len(events) >= MAX_EVENTS:
                        raise JoCamProtocolError("too many serial events")
                    events.append(event)
                    if event.name == name and event.code != 0:
                        raise JoCamProtocolError("SSCMA reported command failure")
                    if event.name == name and (command in SIMPLE or event.type == 1):
                        completion_at = time.monotonic()
                    elif completion_at is not None:
                        completion_at = time.monotonic()
                if (completion_at is None or buffer
                        or time.monotonic() - completion_at < QUIET_DRAIN_SECONDS):
                    raise JoCamTimeout("incomplete SSCMA reply or quiet drain")
                tx = SSCMATransaction(command, started, first, time.monotonic_ns(),
                                      tuple(events), tuple(diagnostics))
                if not inspect_transaction(json.loads(json.dumps(asdict(tx), allow_nan=False)))["complete"]:
                    raise JoCamProtocolError("invalid SSCMA result")
                return tx
            except JoCamError:
                self._retired = True
                raise
            except Exception as exc:
                self._retired = True
                raise JoCamError("serial transaction failed") from exc

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._serial.close()


def _event(tx, name, event_type=None):
    value = tx.successful(name, event_type)
    if value is None:
        raise JoCamProtocolError("missing SSCMA result")
    return value


class StockKiCamTransport:
    """Stock camera adapter implementing the public KiCamTransport interface.

    A single caller owns the supplied transport. Identity is compared before
    and after capture; the stock frame itself does not attest device identity.
    """
    transport_name = "serial"

    def __init__(self, transport: SSCMASerialTransport, expected_device_id: str, role: str):
        self.transport = transport
        self.expected_device_id = _device_id(expected_device_id)
        self.role = _role(role)
        self._sequence = 0
        self._lock = threading.RLock()

    def identify(self):
        with self._lock:
            event = _event(self.transport.transact("AT+ID?"), "ID?")
            if event.data != self.expected_device_id:
                raise JoCamProtocolError("KiCam stable identity mismatch")
            return {"device_id": self.expected_device_id, "role": self.role, "transport": "serial"}

    def health(self):
        with self._lock:
            identity = self.identify()
            return {**identity, "state": "OK", "reported_identity_match": True,
                    "device_authenticated": False}

    def capabilities(self):
        with self._lock:
            identity = self.identify()
            version = _event(self.transport.transact("AT+VER?"), "VER?").data
            sensors = _event(self.transport.transact("AT+SENSORS?"), "SENSORS?").data
            sensor = _event(self.transport.transact("AT+SENSOR?"), "SENSOR?").data
            self.identify()
            return {**identity, "version": version, "sensors": sensors, "sensor": sensor,
                    "device_authenticated": False}

    def _frame(self, command, timeout):
        with self._lock:
            self.identify()
            tx = self.transport.transact(command, timeout)
            event = _event(tx, RESULTS[command], 1)
            data = event.data
            self.identify()
            jpeg = _decode_jpeg(data["image"])
            try:
                rotate = _number(data.get("rotate"), -360, 360)
                perf = _list(data.get("perf", []))
            except ValueError as exc:
                raise JoCamProtocolError("invalid SSCMA frame metadata") from exc
            self._sequence += 1
            return UnifiedFrame(
                self.expected_device_id, self.role, datetime.now(timezone.utc).isoformat(),
                tx.started_monotonic_ns, event.receive_monotonic_ns, jpeg,
                *data["resolution"], sequence=self._sequence,
                inference=tuple(data.get("boxes", [])) if command == "AT+INVOKE=1,0,0" else (),
                rotate=rotate, perf=perf, frame_identity_reported=False,
            )

    def snapshot(self): return self._frame("AT+SAMPLE=1", 8.0)
    def inference(self): return self._frame("AT+INVOKE=1,0,0", 12.0)
    def close(self):
        with self._lock:
            self.transport.close()
