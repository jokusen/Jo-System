"""Existing CalCam HTTP status and one-frame reader.

Explicit trusted local IPv4, read-only status and requested camera capture.
No discovery, control, automatic recovery, camera setup, background thread
or storage. A structural JPEG candidate is not a decoded image.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address, IPv4Network
import json
import math
import time
from datetime import datetime, timezone

from .calcam_stream import JpegStreamParser, image_route, MAX_JPEG_BYTES, MAX_CHUNK
from .jocam_protocol import _unique_pairs, _invalid_constant, _finite_float

_LOCAL = tuple(IPv4Network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
MAX_STATUS = 64 * 1024
MAX_STREAM_READ = 4 * 1024 * 1024


class CalCamError(RuntimeError):
    pass


@dataclass(frozen=True)
class CapturedJpeg:
    jpeg: bytes = field(repr=False)
    transport: str
    request_monotonic_ns: int
    receive_monotonic_ns: int
    received_at_utc: str
    camera_ready_reported: bool | None
    malformed_candidates: int

    def summary(self):
        return {
            "transport": self.transport,
            "jpeg_candidate_bytes": len(self.jpeg),
            "camera_ready_reported": self.camera_ready_reported,
            "malformed_candidates_before_return": self.malformed_candidates,
            "request_elapsed_ns": self.receive_monotonic_ns - self.request_monotonic_ns,
            "image_decoded": False,
            "device_identity_verified": False,
            "physical_measurement_verified": False,
        }


def _port(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise ValueError("invalid TCP port")
    return value


class CalCamReader:
    """Finite version of existing CalCamStream's snapshot/stream source."""
    def __init__(self, host: str, *, status_port: int = 80, timeout: float = 3.0):
        if not isinstance(host, str):
            raise ValueError("explicit IPv4 host required")
        try:
            address = IPv4Address(host)
        except ValueError as exc:
            raise ValueError("explicit IPv4 host required") from exc
        if not any(address in net for net in _LOCAL):
            raise ValueError("local address required")
        if type(timeout) not in (int, float) or not 0 < timeout <= 10 or not math.isfinite(timeout):
            raise ValueError("invalid network timeout")
        self._host = str(address)
        self._status_port = _port(status_port)
        self._timeout = timeout

    @contextmanager
    def _response(self, port, path):
        # Fixed GET routes only, direct HTTP (no proxy, redirect, DNS or
        # ambient credential), including a different advertised stream port.
        if path not in ("/api/v1/status", "/capture.jpg", "/stream"):
            raise ValueError("unsupported CalCam endpoint")
        conn = HTTPConnection(self._host, _port(port), timeout=self._timeout)
        try:
            conn.request("GET", path, headers={"Connection": "close"})
            with conn.getresponse() as response:
                if response.status != 200:
                    raise CalCamError("CalCam HTTP response unsuccessful")
                yield response
        except (OSError, HTTPException) as exc:
            raise CalCamError("CalCam HTTP read failed") from exc
        finally:
            conn.close()

    def _chunks(self, response, limit, *, finite):
        if finite and response.length is not None and response.length > limit:
            raise CalCamError("CalCam response too large")
        deadline = time.monotonic() + self._timeout
        seen = 0
        while True:
            if time.monotonic() >= deadline:
                raise CalCamError("CalCam read deadline exceeded")
            chunk = response.read1(min(MAX_CHUNK, limit + 1 - seen))
            if not chunk:
                if finite and response.length not in (0, None):
                    raise CalCamError("truncated HTTP response")
                return
            seen += len(chunk)
            if seen > limit:
                raise CalCamError("CalCam response too large")
            yield chunk

    def read_status(self) -> dict:
        """Read a private status object, not a stable device identity."""
        with self._response(self._status_port, "/api/v1/status") as response:
            raw = b"".join(self._chunks(response, MAX_STATUS, finite=True))
        try:
            status = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                                parse_constant=_invalid_constant, parse_float=_finite_float)
            image_route(status)
        except (ValueError, RecursionError) as exc:
            raise CalCamError("invalid CalCam status") from exc
        if "camera_ready" in status and type(status["camera_ready"]) is not bool:
            raise CalCamError("invalid CalCam readiness")
        return status

    def capture(self) -> CapturedJpeg:
        """Request one image candidate and close response, even for MJPEG."""
        doc = self.read_status()
        if doc.get("camera_ready") is False:
            raise CalCamError("CalCam reports camera not ready")
        route = image_route(doc)
        port = self._status_port if route.transport == "snapshot" else route.port
        parser = JpegStreamParser()
        start = time.monotonic_ns()
        with self._response(port, route.path) as response:
            if route.transport == "snapshot":
                # A finite compatibility snapshot must consist of exactly one
                # candidate, not HTML/noise before it, or a concatenated stream.
                raw = b"".join(self._chunks(response, MAX_JPEG_BYTES, finite=True))
                frames = []
                for i in range(0, len(raw), MAX_CHUNK):
                    frames.extend(parser.feed(raw[i:i + MAX_CHUNK]))
                parser.finish()
                if len(frames) != 1 or frames[0] != raw or parser.malformed_jpeg_frames:
                    raise CalCamError("invalid or incomplete CalCam snapshot")
                jpeg = frames[0]
            else:
                jpeg = None
                for chunk in self._chunks(response, MAX_STREAM_READ, finite=False):
                    frames = parser.feed(chunk)
                    if frames:
                        jpeg = frames[0]
                        break
                if jpeg is None:
                    raise CalCamError("no complete CalCam stream candidate")
            received = time.monotonic_ns()
        return CapturedJpeg(jpeg, route.transport, start, received,
                            datetime.now(timezone.utc).isoformat(),
                            doc.get("camera_ready"), parser.malformed_jpeg_frames)
