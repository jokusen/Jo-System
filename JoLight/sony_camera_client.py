"""Finite Sony Camera Remote API client adapted from JoLight's Wi-Fi capture.

Read available APIs or explicitly capture one JPEG candidate in an exclusively
owned live-view session. No discovery, record-mode changes, recording or automatic retry. An explicitly
owned preview session is also available for the desktop adapter.
"""
from __future__ import annotations

from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address, IPv4Network
import json
import math
import time
from urllib.parse import urlsplit

from .jocam_protocol import _unique_pairs, _invalid_constant, _finite_float
from .sony_liveview import SonyCameraError, read_packet, LiveviewPacket, MAX_CAPTURE, MAX_PAYLOAD

_LOCAL = tuple(IPv4Network(x) for x in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
MAX_REPLY = 64 * 1024
MAX_PACKETS = 64
MAX_STREAM = min(MAX_CAPTURE, 16 * 1024 * 1024)


def _local_ip(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("explicit IPv4 required")
    address = IPv4Address(value)
    if not any(address in net for net in _LOCAL):
        raise ValueError("local IPv4 required")
    return str(address)


def _route(url: str):
    if (not isinstance(url, str) or not 1 <= len(url) <= 2048
            or any(ord(c) <= 32 or ord(c) >= 127 for c in url)
            or "\\" in url or "#" in url):
        raise ValueError("invalid Sony URL")
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.username is not None or parsed.password is not None:
        raise ValueError("direct HTTP without credentials required")
    host = _local_ip(parsed.hostname)
    port = parsed.port if parsed.port is not None else 80
    if not 1 <= port <= 65535 or not parsed.path.startswith("/") or parsed.path.startswith("//"):
        raise ValueError("invalid Sony route")
    return host, port, parsed.path + ("?" + parsed.query if parsed.query else "")


class _BoundedStream:
    """Bound response bytes and check elapsed time between socket reads."""
    def __init__(self, response, timeout, limit):
        self.response = response
        self.deadline = time.monotonic() + timeout
        self.remaining = limit

    def read(self, size):
        if time.monotonic() >= self.deadline:
            raise SonyCameraError("Sony read deadline exceeded")
        if self.remaining <= 0:
            raise SonyCameraError("Sony response limit exceeded")
        chunk = self.response.read1(min(size, self.remaining, 65536))
        self.remaining -= len(chunk)
        return chunk


class _Rejected(SonyCameraError):
    pass


class SonyClient:
    """Use a known Sony camera IPv4 endpoint and optional local source address.

    HTTP provides no device authentication. Use a trusted camera network.
    capture_exclusive assumes no other program owns the live-view session.
    """
    def __init__(self, endpoint: str, *, source_ip: str | None = None, timeout: float = 3.0):
        self._api_route = _route(endpoint)
        if self._api_route[2] != "/sony/camera":
            raise ValueError("explicit /sony/camera endpoint required")
        self._source = (_local_ip(source_ip), 0) if source_ip is not None else None
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 10:
            raise ValueError("invalid timeout")
        self._timeout = timeout

    @contextmanager
    def _response(self, route, method, body=None):
        host, port, path = route
        if host != self._api_route[0]:
            raise SonyCameraError("Sony stream host differs from API host")
        conn = HTTPConnection(host, port, timeout=self._timeout, source_address=self._source)
        headers = {"Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, path, body=body, headers=headers)
            with conn.getresponse() as response:
                if response.status != 200:
                    raise SonyCameraError("Sony HTTP response unsuccessful")
                yield response
        except (OSError, HTTPException) as exc:
            raise SonyCameraError("Sony network read failed") from exc
        finally:
            conn.close()

    def _post(self, method):
        if method not in ("getAvailableApiList", "startLiveview", "stopLiveview"):
            raise ValueError("unsupported Sony API method")
        body = json.dumps({"method": method, "params": [], "id": 1,
                           "version": "1.0"}).encode("utf-8")
        with self._response(self._api_route, "POST", body) as response:
            if response.length is not None and response.length > MAX_REPLY:
                raise SonyCameraError("Sony API reply too large")
            stream = _BoundedStream(response, self._timeout, MAX_REPLY + 1)
            raw = bytearray()
            while True:
                block = stream.read(65536)
                if not block:
                    break
                raw.extend(block)
                if len(raw) > MAX_REPLY:
                    raise SonyCameraError("Sony API reply too large")
            if response.length not in (None, 0):
                raise SonyCameraError("truncated Sony API reply")
        try:
            doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                             parse_constant=_invalid_constant, parse_float=_finite_float)
        except (ValueError, RecursionError) as exc:
            raise SonyCameraError("invalid Sony API reply") from exc
        if not isinstance(doc, dict) or type(doc.get("id")) is not int or doc["id"] != 1:
            raise SonyCameraError("invalid Sony API reply identity")
        if "error" in doc:
            if "result" in doc:
                raise SonyCameraError("contradictory Sony API reply")
            raise _Rejected("Sony API rejected request")
        # A confirmed successful start needs cleanup even if its result
        # subsequently fails URL validation.
        if "result" not in doc:
            raise SonyCameraError("missing Sony API result")
        return doc["result"]

    def available_apis(self) -> set[str]:
        values = self._post("getAvailableApiList")
        if (not isinstance(values, list) or len(values) != 1
                or not isinstance(values[0], list) or len(values[0]) > 256
                or any(not isinstance(x, str) or not 1 <= len(x) <= 128 for x in values[0])):
            raise SonyCameraError("invalid Sony API list")
        return set(values[0])

    @contextmanager
    def _exclusive_response(self):
        """One confirmed start and one confirmed stop; same selected host."""
        if "startLiveview" not in self.available_apis():
            raise SonyCameraError("startLiveview unavailable")
        try:
            result = self._post("startLiveview")
        except _Rejected:
            raise
        except SonyCameraError as exc:
            raise SonyCameraError("Sony start outcome unconfirmed; check camera before retry") from exc
        try:
            if not isinstance(result, list) or len(result) != 1 or not isinstance(result[0], str):
                raise SonyCameraError("invalid Sony stream result")
            try:
                route = _route(result[0])
            except ValueError as exc:
                raise SonyCameraError("invalid Sony stream URL") from exc
            if route[0] != self._api_route[0]:
                raise SonyCameraError("Sony stream host differs from API host")
            with self._response(route, "GET") as response:
                yield response
        finally:
            try:
                stopped = self._post("stopLiveview")
                if not (isinstance(stopped, list) and len(stopped) == 1
                        and type(stopped[0]) is int and stopped[0] == 0):
                    raise SonyCameraError("invalid Sony stop result")
            except SonyCameraError as exc:
                raise SonyCameraError("Sony live-view cleanup unconfirmed; check camera before retry") from exc

    def capture_exclusive(self) -> LiveviewPacket:
        """Explicitly start, read one candidate, and confirm stop."""
        with self._exclusive_response() as response:
            stream = _BoundedStream(response, self._timeout, MAX_STREAM)
            for _ in range(MAX_PACKETS):
                packet = read_packet(stream)
                if packet is None:
                    break
                if packet.jpeg is not None:
                    return packet
            raise SonyCameraError("no Sony JPEG candidate")

    @contextmanager
    def preview_exclusive(self):
        """Read multiple frames of the same explicitly owned live-view session.

        Every frame read has a timeout and byte/packet bound. No record-mode
        change, re-discovery, automatic restart or reconnect. Exiting confirms
        stop even after an unsuccessful or malformed frame.
        """
        with self._exclusive_response() as response:
            def read():
                stream = _BoundedStream(response,self._timeout,
                                        min(MAX_STREAM, MAX_PAYLOAD + 136 + 255))
                for _ in range(MAX_PACKETS):
                    packet=read_packet(stream)
                    if packet is None:
                        break
                    if packet.jpeg is not None:
                        return packet
                raise SonyCameraError("no Sony JPEG candidate")
            yield read
