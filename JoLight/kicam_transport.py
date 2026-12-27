"""Finite JoCam gateway reads and the existing network-to-USB fallback.

Only explicit trusted local IPv4 HTTP endpoints; no discovery, provisioning,
credentials, stream, device settings, or automatic USB construction. Camera
responses are private data. Reported identity is not authentication.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address, IPv4Network
import json
import math
import time
from typing import Any, Mapping, Protocol
from urllib.parse import urlsplit

from .jocam_endpoints import _device_id, _normalize_url
from .jocam_pairing import _role
from .jocam_protocol import _unique_pairs, _invalid_constant, _finite_float, MAX_JPEG_BYTES

MAX_RESPONSE = 1_048_576
_LOCAL = tuple(IPv4Network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
_PATHS = {"/v1/identify", "/v1/health", "/v1/capabilities", "/v1/snapshot", "/v1/inference"}


@dataclass(frozen=True)
class UnifiedFrame:
    device_id: str = field(repr=False)
    role: str | None
    captured_at: str
    request_monotonic_ns: int
    receive_monotonic_ns: int
    jpeg: bytes = field(repr=False)
    width: int | None = None
    height: int | None = None
    sequence: int | None = None
    inference: tuple[Any, ...] = field(default=(), repr=False)
    rotate: int | None = None
    perf: tuple[Any, ...] = field(default=(), repr=False)
    provenance: tuple[dict[str, Any], ...] = field(default=(), repr=False)
    backend: str = "sscma_stock"
    transport: str = "serial"
    attempts: int = 1
    timeout_count: int = 0
    recovered: bool = False
    recovery_health_state: str | None = None
    retry_delays: tuple[float, ...] = ()
    frame_identity_reported: bool = False

    @property
    def device_authenticated(self) -> bool:
        return False

    @property
    def monotonic_ns(self) -> int:
        return (self.request_monotonic_ns + self.receive_monotonic_ns) // 2

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.jpeg).hexdigest()


class InvokeRecoveryError(RuntimeError):
    """Existing bounded INVOKE failure metadata; this module does not retry it."""
    def __init__(self, message: str, *, attempts: int, timeout_count: int,
                 health_state: str | None, retry_delays: tuple[float, ...]):
        super().__init__(message)
        self.attempts = attempts
        self.timeout_count = timeout_count
        self.recovery_health_state = health_state
        self.retry_delays = retry_delays


class KiCamTransport(Protocol):
    def identify(self) -> Mapping[str, Any]: ...
    def health(self) -> Mapping[str, Any]: ...
    def snapshot(self) -> UnifiedFrame: ...
    def inference(self) -> UnifiedFrame: ...
    def capabilities(self) -> Mapping[str, Any]: ...
    def close(self) -> None: ...


def _check_identity(value: Any, expected: str, role: str, *, required: bool):
    if not isinstance(value, Mapping):
        raise ValueError("invalid KiCam response")
    if (required or "device_id" in value) and value.get("device_id") != expected:
        raise ValueError("KiCam stable identity mismatch")
    if "role" in value and value["role"] != role:
        raise ValueError("KiCam role mismatch")


def _number(value, low, high):
    if value is not None and (type(value) is not int or not low <= value <= high):
        raise ValueError("invalid KiCam frame metadata")
    return value


def _markers(jpeg):
    if (type(jpeg) is not bytes or not 4 <= len(jpeg) <= MAX_JPEG_BYTES
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")):
        raise ValueError("invalid KiCam JPEG markers")


def _list(value):
    if not isinstance(value, list) or len(value) > 256:
        raise ValueError("invalid KiCam metadata list")
    return tuple(value)


class KiCamNetworkTransport:
    """Original finite JSON gateway GET endpoints, with bounded local transport."""
    transport_name = "network"

    def __init__(self, base_url: str, expected_device_id: str, role: str,
                 timeout: float = 3.0):
        parsed = urlsplit(_normalize_url(base_url))
        if parsed.scheme != "http":
            raise ValueError("explicit local IPv4 HTTP endpoint required")
        try:
            host = IPv4Address(parsed.hostname)
        except ValueError as exc:
            raise ValueError("explicit local IPv4 HTTP endpoint required") from exc
        if not any(host in net for net in _LOCAL):
            raise ValueError("local address required")
        if type(timeout) not in (int, float) or not 0 < timeout <= 10 or not math.isfinite(timeout):
            raise ValueError("invalid timeout")
        self._host, self._port, self._prefix = str(host), parsed.port or 80, parsed.path
        self.expected_device_id = _device_id(expected_device_id)
        self.role = _role(role)
        self.timeout = timeout
        self._closed = False

    def _json(self, path: str) -> Mapping[str, Any]:
        if self._closed:
            raise RuntimeError("KiCam transport closed")
        if path not in _PATHS:
            raise ValueError("unsupported KiCam endpoint")
        conn = HTTPConnection(self._host, self._port, timeout=self.timeout)
        try:
            conn.request("GET", self._prefix + path,
                         headers={"Accept": "application/json", "Connection": "close"})
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ConnectionError("KiCam network unavailable")
                if response.length is not None and response.length > MAX_RESPONSE:
                    raise ValueError("KiCam response too large")
                raw = response.read(MAX_RESPONSE + 1)
                if response.length not in (0, None):
                    raise ConnectionError("incomplete KiCam response")
        except (OSError, HTTPException) as exc:
            raise ConnectionError("KiCam network unavailable") from exc
        finally:
            conn.close()
        if len(raw) > MAX_RESPONSE:
            raise ValueError("KiCam response too large")
        try:
            value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                               parse_constant=_invalid_constant, parse_float=_finite_float)
        except (ValueError, RecursionError) as exc:
            raise ValueError("invalid KiCam response") from exc
        _check_identity(value, self.expected_device_id, self.role, required=False)
        return value

    def identify(self):
        value = self._json("/v1/identify")
        _check_identity(value, self.expected_device_id, self.role, required=True)
        return value

    def _bracketed_metadata(self, path):
        self.identify()
        value = self._json(path)
        self.identify()
        return value

    def health(self):
        return self._bracketed_metadata("/v1/health")

    def capabilities(self):
        return self._bracketed_metadata("/v1/capabilities")

    def _frame(self, path):
        self.identify()
        start = time.monotonic_ns()
        value = self._json(path)
        receive = time.monotonic_ns()
        captured_at = datetime.now(timezone.utc).isoformat()
        self.identify()
        encoded = value.get("jpeg")
        if not isinstance(encoded, str):
            raise ValueError("missing KiCam JPEG")
        try:
            jpeg = base64.b64decode(encoded.encode("ascii"), validate=True)
        except (ValueError, UnicodeError) as exc:
            raise ValueError("invalid KiCam JPEG encoding") from exc
        _markers(jpeg)
        dims = (_number(value.get("width"), 1, 8192), _number(value.get("height"), 1, 8192))
        if (dims[0] is None) != (dims[1] is None):
            raise ValueError("incomplete KiCam dimensions")
        return UnifiedFrame(
            self.expected_device_id, self.role, captured_at, start, receive, jpeg,
            *dims, _number(value.get("sequence"), 0, 2**63-1),
            _list(value.get("boxes", [])), _number(value.get("rotate"), -360, 360),
            _list(value.get("perf", [])), backend="xiao_esp32c3_gateway",
            transport="network", frame_identity_reported="device_id" in value,
        )

    def snapshot(self): return self._frame("/v1/snapshot")
    def inference(self): return self._frame("/v1/inference")
    def close(self): self._closed = True


class FallbackKiCamTransport:
    """Prefer network, then at most one independently checked injected USB path."""
    transport_name = "network_with_usb_fallback"
    _PRIMARY_ERRORS = (ConnectionError, TimeoutError, ValueError, KeyError, TypeError)

    def __init__(self, network: KiCamTransport | None, usb: KiCamTransport | None,
                 expected_device_id: str, role: str):
        self.network, self.usb = network, usb
        self.expected_device_id = _device_id(expected_device_id)
        self.role = _role(role)
        self.route_state = "not_checked"
        self.last_primary_error = None
        self._closed = False

    @staticmethod
    def _safe_primary_error(exc):
        if "identity mismatch" in str(exc).casefold():
            return "KiCam stable identity mismatch"
        if isinstance(exc, TimeoutError):
            return "network timeout"
        if isinstance(exc, ConnectionError):
            return "network unavailable"
        return "invalid network response"

    def _verified_call(self, source, name):
        identity = source.identify()
        _check_identity(identity, self.expected_device_id, self.role, required=True)
        result = identity if name == "identify" else getattr(source, name)()
        if name in ("snapshot", "inference"):
            if not isinstance(result, UnifiedFrame) or result.device_id != self.expected_device_id or result.role != self.role:
                raise ValueError("KiCam stable identity mismatch")
            _markers(result.jpeg)
        else:
            _check_identity(result, self.expected_device_id, self.role, required=name == "identify")
        if name != "identify":
            _check_identity(source.identify(), self.expected_device_id, self.role, required=True)
        return result

    def _call(self, name):
        if self._closed:
            raise RuntimeError("KiCam transport closed")
        self.route_state = "unavailable"
        self.last_primary_error = None
        if self.network is not None:
            try:
                result = self._verified_call(self.network, name)
            except self._PRIMARY_ERRORS as exc:
                self.last_primary_error = self._safe_primary_error(exc)
            else:
                self.route_state = "network_primary"
                return result
        if self.usb is None or self.usb is self.network:
            raise RuntimeError("no verified fallback available")
        try:
            result = self._verified_call(self.usb, name)
        except InvokeRecoveryError:
            raise
        except Exception as exc:
            raise RuntimeError("no verified USB fallback available") from exc
        self.route_state = "usb_fallback" if self.network is not None else "usb_primary"
        return result

    def identify(self): return self._call("identify")
    def health(self):
        value = dict(self._call("health"))
        value["transport_state"] = self.route_state
        value.pop("primary_error", None)
        if self.last_primary_error:
            value["primary_error"] = self.last_primary_error
        return value
    def snapshot(self): return self._call("snapshot")
    def inference(self): return self._call("inference")
    def capabilities(self): return self._call("capabilities")

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.route_state = "closed"
        closed = set()
        first_error = None
        for source in (self.network, self.usb):
            if source is None or id(source) in closed:
                continue
            closed.add(id(source))
            try:
                source.close()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error
