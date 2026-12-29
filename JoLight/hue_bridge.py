"""Explicit local Hue v1 bridge/configuration and scoped ambient-light control.

The original JoLight bridge, pairing, staged restore and snapshot functions
are separated from live VisionLab. Default access is read-only. No discovery,
pairing, lamp writes or recovery happens automatically.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import stat
import tempfile
import time
from typing import Any, Iterable
from urllib.parse import urlsplit

from .ambient_analysis import AmbientScene, MAX_AMBIENT_PERCENT
from .hue_inventory import HueRoom, MAX_BYTES, MAX_ITEMS, parse_lights, parse_rooms
from .hue_models import HueLight

PAIR_DEVICE_TYPE = "jolight#vision-lab"
_KEY = re.compile(r"[A-Za-z0-9_-]{1,128}")
_ID = re.compile(r"[1-9][0-9]{0,9}")
_LOCAL = tuple(ipaddress.IPv4Network(x) for x in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
_STATE_FIELDS = frozenset({"on", "bri", "ct", "hue", "sat", "xy", "colormode"})


class HueBridgeError(RuntimeError):
    """Credential-safe failure from the local adapter."""


class HueApiError(HueBridgeError):
    def __init__(self, error_type: int | None, address: str | None=None):
        self.error_type = error_type
        self.address = address if isinstance(address, str) and re.fullmatch(
            r"/lights/[1-9][0-9]{0,9}/state/(ct|hue|sat|bri|xy)", address) else None
        super().__init__("Bridge link button not confirmed" if error_type == 101
                         else "Hue API rejected the request")


@dataclass(frozen=True, slots=True)
class HueRestoreReport:
    success: bool
    attempts: int
    restored_light_ids: tuple[str, ...] = ()
    failed_lights: dict[str, str] = field(default_factory=dict)
    verified: bool = False
    verification_reads: int = 0
    staged_restore: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"success": self.success, "attempts": self.attempts,
                "restored_light_ids": list(self.restored_light_ids),
                "failed_lights": dict(self.failed_lights), "verified": self.verified,
                "verification_reads": self.verification_reads, "staged_restore": self.staged_restore,
                "physical_output_verified": False}


class HueRestoreError(HueBridgeError):
    def __init__(self, message: str, report: HueRestoreReport):
        super().__init__(message)
        self.report = report


def _clean_host(value: str) -> str:
    """Only explicit literal IPv4 private LAN/loopback origins; no DNS or URLs."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9.]+(?::[0-9]{1,5})?", value):
        raise HueBridgeError("Invalid local Hue address")
    host, _, port = value.partition(":")
    try:
        addr = ipaddress.IPv4Address(host)
        if not any(addr in subnet for subnet in _LOCAL):
            raise ValueError
        if port and not 1 <= int(port) <= 65535:
            raise ValueError
    except ValueError:
        raise HueBridgeError("Invalid local Hue address") from None
    return str(addr) + (f":{int(port)}" if port else "")


def _key(value: str, *, optional: bool = False) -> str:
    if optional and value == "":
        return ""
    if not isinstance(value, str) or not _KEY.fullmatch(value):
        raise HueBridgeError("Invalid Hue application key")
    return value


def _label(value: Any, *, optional: bool = False) -> str:
    if not isinstance(value, str) or len(value) > 256 or (not optional and not value.strip()):
        raise HueBridgeError("Invalid Hue metadata")
    return value


def _light_id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise HueBridgeError("Invalid Hue light ID")
    return value


def _selected(values: Iterable[str], *, empty: bool = False) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise HueBridgeError("Supply explicit light IDs")
    items = tuple(values)
    ids = tuple(_light_id(item) for item in items)
    if len(ids) > MAX_ITEMS or len(set(ids)) != len(ids) or (not empty and not ids):
        raise HueBridgeError("Invalid or empty selected light set")
    return ids


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("Invalid JSON constant")


def _json(raw: bytes) -> Any:
    if len(raw) > MAX_BYTES:
        raise HueBridgeError("Hue response or file exceeds size limit")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                          parse_constant=_invalid_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise HueBridgeError("Invalid Hue JSON") from None


def _json_bytes(value: Any) -> bytes:
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True).encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        raise HueBridgeError("Invalid Hue JSON data") from None
    if len(raw) > MAX_BYTES:
        raise HueBridgeError("Hue data exceeds size limit")
    return raw


def _read_private(path: Path) -> Any:
    if path.is_symlink():
        raise HueBridgeError("Hue private file must not be a symlink")
    try:
        with path.open("rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise HueBridgeError("Hue private file must be regular")
            return _json(stream.read(MAX_BYTES + 1))
    except FileNotFoundError:
        raise
    except OSError:
        raise HueBridgeError("Hue private file not readable") from None


def _write_private(path: Path, value: Any) -> str:
    payload = _json_bytes(value)
    if path.is_symlink() or not path.parent.is_dir():
        raise HueBridgeError("Choose an existing private directory and regular file path")
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".hue-", dir=path.parent)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
        return str(path)
    except OSError:
        raise HueBridgeError("Hue private file could not be saved") from None
    finally:
        if temporary is not None:
            try: os.unlink(temporary)
            except OSError: pass


def _byte(value: Any, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise HueBridgeError("Invalid Hue state value")
    return value


def _checked_state(value: Any) -> dict[str, Any]:
    """Strict copied restorable subset, with a single selected color mode."""
    if not isinstance(value, dict) or set(value) - _STATE_FIELDS or type(value.get("on")) is not bool:
        raise HueBridgeError("Invalid Hue lamp state")
    state = dict(value)
    for key, low, high in (("bri", 1, 254), ("ct", 1, 65535),
                           ("hue", 0, 65535), ("sat", 0, 254)):
        if key in state:
            _byte(state[key], low, high)
    if "xy" in state:
        xy = state["xy"]
        if not isinstance(xy, (tuple, list)) or len(xy) != 2 or any(
                type(x) not in (int, float) or not math.isfinite(x) or not 0 <= x <= 1 for x in xy):
            raise HueBridgeError("Invalid Hue color coordinates")
        state["xy"] = list(xy)
    mode = state.get("colormode")
    required = {"ct": {"ct"}, "xy": {"xy"}, "hs": {"hue", "sat"}}
    families = [kind for kind, keys in required.items() if keys & state.keys()]
    if mode is not None and (not isinstance(mode, str) or mode not in required
                             or not required[mode] <= state.keys()):
        raise HueBridgeError("Invalid Hue color mode")
    if mode is None and families:
        if len(families) != 1 or not required[families[0]] <= state.keys():
            raise HueBridgeError("Ambiguous Hue color mode")
        state["colormode"] = families[0]
    return state


def _checked_snapshot(snapshot: Any, *, empty: bool = False) -> dict[str, dict[str, Any]]:
    if not isinstance(snapshot, dict):
        raise HueBridgeError("Invalid Hue snapshot")
    _selected(snapshot.keys(), empty=empty)
    return {key: _checked_state(value) for key, value in snapshot.items()}


@dataclass(frozen=True, slots=True)
class HueBridgeInfo:
    host: str
    name: str = "Hue Bridge"
    bridge_id: str = ""


def _ssdp_headers(payload: bytes) -> dict[str, str]:
    text = payload.decode("utf-8", errors="ignore").replace("\r\n", "\n")
    lines = text.split("\n")
    if not lines or not lines[0].startswith("HTTP/1.1 200"):
        return {}
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        if key in headers:
            return {}
        headers[key] = value.strip()
    return headers


def discover_hue_bridges(timeout: float=1.6, *, socket_factory=socket.socket) -> list[HueBridgeInfo]:
    """Explicit, bounded local SSDP discovery; returned identities are reported only."""
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not .1 <= timeout <= 5:
        raise HueBridgeError("Invalid Hue discovery timeout")
    query = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
             'MAN: "ssdp:discover"\r\nMX: 1\r\nST: ssdp:all\r\n\r\n').encode("ascii")
    found: dict[str,HueBridgeInfo] = {}
    sock = socket_factory(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.sendto(query, ("239.255.255.250",1900))
        deadline = time.monotonic() + timeout
        for _ in range(128):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sock.settimeout(remaining)
            try: data, address = sock.recvfrom(65535)
            except socket.timeout: break
            headers = _ssdp_headers(data)
            bridge_id = headers.get("hue-bridgeid", "")
            if not bridge_id and "hue" not in headers.get("server", "").casefold():
                continue
            try:
                host = _clean_host(address[0])
                location = headers.get("location")
                if location:
                    parsed = urlsplit(location)
                    if parsed.scheme != "http" or parsed.hostname != host or parsed.username or parsed.password:
                        continue
                bridge_id = _label(bridge_id, optional=True)
            except (HueBridgeError, ValueError):
                continue
            # Never follow an advertised URL or authenticate a reported device.
            found[host] = HueBridgeInfo(host=host, bridge_id=bridge_id)
    except OSError:
        raise HueBridgeError("Local Hue discovery failed") from None
    finally:
        sock.close()
    return sorted(found.values(), key=lambda item: item.host)


@dataclass(slots=True)
class HueConfig:
    host: str = ""
    username: str = field(default="", repr=False)
    bridge_id: str = ""
    enabled: bool = False
    selected_light_ids: tuple[str, ...] = ()
    room_id: str = ""
    room_name: str = ""


class HueConfigStore:
    """Explicit private local config and bridge-bound pending/last restore state."""
    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self.pending_restore_path = self.path.with_name("hue_restore_pending.json")
        self.last_restore_path = self.path.with_name("hue_restore_last_session.json")
        if self.path in {self.pending_restore_path, self.last_restore_path}:
            raise HueBridgeError("Hue configuration path conflicts with restore file")

    def load(self) -> HueConfig:
        try: raw = _read_private(self.path)
        except FileNotFoundError: return HueConfig()
        if not isinstance(raw, dict) or set(raw) != {"version", "host", "username", "bridge_id",
                                                     "enabled", "selected_light_ids", "room_id", "room_name"} or raw["version"] != 2:
            raise HueBridgeError("Invalid Hue configuration")
        if type(raw["enabled"]) is not bool or not isinstance(raw["selected_light_ids"], list):
            raise HueBridgeError("Invalid Hue configuration fields")
        return HueConfig(_clean_host(raw["host"]), _key(raw["username"], optional=True),
                         _label(raw["bridge_id"], optional=True), raw["enabled"],
                         _selected(raw["selected_light_ids"], empty=True),
                         _label(raw["room_id"], optional=True), _label(raw["room_name"], optional=True))

    def save(self, config: HueConfig) -> str:
        if not isinstance(config, HueConfig) or type(config.enabled) is not bool:
            raise HueBridgeError("Invalid Hue configuration")
        return _write_private(self.path, {"version": 2, "host": _clean_host(config.host),
            "username": _key(config.username, optional=True), "bridge_id": _label(config.bridge_id, optional=True),
            "enabled": config.enabled, "selected_light_ids": list(_selected(config.selected_light_ids, empty=True)),
            "room_id": _label(config.room_id, optional=True), "room_name": _label(config.room_name, optional=True)})

    def _binding(self, snapshot: Any) -> tuple[HueConfig, dict[str, dict[str, Any]]]:
        config = self.load()
        states = _checked_snapshot(snapshot)
        if not config.bridge_id or not set(states) <= set(config.selected_light_ids):
            raise HueBridgeError("Restore states are outside the configured bridge or selected lights")
        return config, states

    def _save_restore(self, path: Path, snapshot: dict[str,dict[str,Any]]) -> str:
        config, states = self._binding(snapshot)
        return _write_private(path, {"version": 2, "created_at": time.time(),
            "bridge_id": config.bridge_id, "states": states})

    def _load_restore(self, path: Path) -> dict[str,dict[str,Any]]:
        try: raw = _read_private(path)
        except FileNotFoundError: return {}
        if not isinstance(raw, dict) or set(raw) != {"version", "created_at", "bridge_id", "states"} or raw["version"] != 2:
            raise HueBridgeError("Unbound or invalid Hue restore snapshot")
        config, states = self._binding(raw["states"])
        if raw["bridge_id"] != config.bridge_id:
            raise HueBridgeError("Hue restore bridge does not match configuration")
        return states

    def save_pending_restore(self, snapshot: dict[str,dict[str,Any]]) -> str:
        return self._save_restore(self.pending_restore_path, snapshot)

    def load_pending_restore(self) -> dict[str,dict[str,Any]]:
        return self._load_restore(self.pending_restore_path)

    def clear_pending_restore(self) -> None:
        try: self.pending_restore_path.unlink()
        except FileNotFoundError: pass

    def save_last_restore(self, snapshot: dict[str,dict[str,Any]]) -> str:
        return self._save_restore(self.last_restore_path, snapshot)

    def load_last_restore(self) -> dict[str,dict[str,Any]]:
        return self._load_restore(self.last_restore_path)


class _DirectResponse:
    def __init__(self, payload): self.payload = payload
    def raise_for_status(self): pass
    def json(self): return self.payload


class _DirectSession:
    """No proxies, redirects, cookies, ambient credentials or automatic retries."""
    def request(self, method, url, json=None, timeout=None):
        parsed = urlsplit(url)
        origin = _clean_host(parsed.netloc)
        if parsed.scheme != "http" or parsed.query or parsed.fragment:
            raise HueBridgeError("Invalid Hue request origin")
        body = _json_bytes(json) if json is not None else None
        connection = http.client.HTTPConnection(origin, timeout=timeout)
        try:
            connection.request(method, parsed.path, body=body,
                               headers={"Accept": "application/json", "Content-Type": "application/json"})
            with connection.getresponse() as response:
                if not 200 <= response.status < 300:
                    raise HueBridgeError("Hue HTTP request failed")
                return _DirectResponse(_json(response.read(MAX_BYTES + 1)))
        finally:
            connection.close()


class HueBridgeClient:
    """Local Hue API v1 client. No lamp writes before explicit bridge/light scope."""
    def __init__(self, host: str, username: str="", *, session: Any=None, timeout: float=2.5,
                 sleep_fn: Any=time.sleep):
        self.host = _clean_host(host)
        self.username = _key(username, optional=True)
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not .1 <= timeout <= 10:
            raise HueBridgeError("Invalid Hue request timeout")
        self.session = _DirectSession() if session is None else session
        self.timeout = float(timeout)
        self._sleep = sleep_fn
        self._control = None

    @property
    def paired(self) -> bool:
        return bool(self.username)

    def _url(self, path: str="", *, authenticated: bool=True) -> str:
        host = _clean_host(self.host)
        if authenticated:
            return f"http://{host}/api/{_key(self.username)}{path}"
        return f"http://{host}/api{path}"

    def _request(self, method: str, path: str="", *, payload: Any=None,
                 authenticated: bool=True) -> Any:
        if not ((method == "GET" and authenticated and path in {"/config", "/lights", "/groups"})
                or (method == "POST" and not authenticated and path == "")
                or (method == "PUT" and authenticated and re.fullmatch(r"/lights/[1-9][0-9]{0,9}/state", path))):
            raise HueBridgeError("Unsupported Hue API request")
        try:
            response = self.session.request(method, self._url(path, authenticated=authenticated),
                                            json=payload, timeout=self.timeout)
            response.raise_for_status()
            data = _json(_json_bytes(response.json()))
        except HueBridgeError:
            raise
        except Exception:
            raise HueBridgeError("Local Hue request failed") from None
        rows = data if isinstance(data, list) else [data]
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("error"), dict):
                kind = row["error"].get("type")
                raise HueApiError(kind if type(kind) is int else None, row["error"].get("address"))
        return data

    def pair(self, *, local_operator_confirmed: bool=False) -> str:
        if local_operator_confirmed is not True:
            raise HueBridgeError("Explicit local pairing confirmation required")
        self.revoke_control()
        data = self._request("POST", payload={"devicetype": PAIR_DEVICE_TYPE}, authenticated=False)
        try: username = _key(data[0]["success"]["username"])
        except (KeyError, IndexError, TypeError):
            raise HueBridgeError("Hue pairing did not return a key") from None
        self.username = username
        return username

    def bridge_info(self) -> HueBridgeInfo:
        data = self._request("GET", "/config")
        if not isinstance(data, dict):
            raise HueBridgeError("Invalid Hue bridge metadata")
        return HueBridgeInfo(self.host, _label(data.get("name", "Hue Bridge")),
                             _label(data.get("bridgeid")))

    def authorize_control(self, expected_bridge_id: str, selected_light_ids: Iterable[str], *,
                          local_operator_confirmed: bool=False) -> None:
        self.revoke_control()
        if local_operator_confirmed is not True:
            raise HueBridgeError("Explicit local control confirmation required")
        bridge_id = _label(expected_bridge_id)
        ids = frozenset(_selected(selected_light_ids))
        if self.bridge_info().bridge_id != bridge_id:
            raise HueBridgeError("Hue bridge identity mismatch")
        self._control = (self.host, self.username, bridge_id, ids)

    def revoke_control(self) -> None:
        self._control = None

    def _check_control(self, ids: Iterable[str], *, verify_bridge: bool=True) -> None:
        selected = frozenset(_selected(ids))
        scope = self._control
        if not scope or scope[:2] != (self.host, self.username) or not selected <= scope[3]:
            raise HueBridgeError("Hue control is not authorized for these lights")
        if verify_bridge and self.bridge_info().bridge_id != scope[2]:
            self.revoke_control()
            raise HueBridgeError("Hue bridge identity changed")

    def lights(self) -> list[HueLight]:
        try: return parse_lights(self._request("GET", "/lights"))
        except ValueError: raise HueBridgeError("Invalid Hue light inventory") from None

    def rooms(self) -> list[HueRoom]:
        try: return parse_rooms(self._request("GET", "/groups"))
        except ValueError: raise HueBridgeError("Invalid Hue room inventory") from None

    def capture_state(self, light_ids: Iterable[str]) -> dict[str,dict[str,Any]]:
        ids = _selected(light_ids)
        raw = self._request("GET", "/lights")
        if not isinstance(raw, dict):
            raise HueBridgeError("Invalid Hue light inventory")
        result = {}
        for light_id in ids:
            item = raw.get(light_id)
            state = item.get("state") if isinstance(item, dict) else None
            if not isinstance(state, dict) or state.get("reachable") is not True:
                raise HueBridgeError("A selected Hue lamp has no reachable state")
            result[light_id] = _checked_state({key: state[key] for key in _STATE_FIELDS if key in state})
        return result

    def _put_state(self, light_id: str, state: dict[str,Any]) -> None:
        self._check_control((light_id,), verify_bridge=False)
        payload = dict(state)
        payload.setdefault("transitiontime", 3)
        data = self._request("PUT", f"/lights/{_light_id(light_id)}/state", payload=payload)
        prefix = f"/lights/{light_id}/state/"
        if not isinstance(data, list) or not data:
            raise HueBridgeError("Unconfirmed Hue state update")
        acknowledged = {}
        for row in data:
            if not isinstance(row, dict) or set(row) != {"success"} or not isinstance(row["success"], dict) or not row["success"]:
                raise HueBridgeError("Unconfirmed Hue state update")
            for path, value in row["success"].items():
                if not path.startswith(prefix):
                    raise HueBridgeError("Unconfirmed Hue state update")
                key = path[len(prefix):]
                if key not in payload or key in acknowledged or type(value) is not type(payload[key]) or value != payload[key]:
                    raise HueBridgeError("Unconfirmed Hue state update")
                acknowledged[key] = value
        # Hue may omit a transition duration acknowledgement, but never
        # report a partial set of state properties as a successful write.
        if set(payload) - {"transitiontime"} - acknowledged.keys():
            raise HueBridgeError("Unconfirmed Hue state update")

    def _apply_restore_state(self, light_id: str, state: dict[str,Any]) -> None:
        """Original wake -> color -> brightness -> on sequence; off stays off."""
        base, color = self._restore_payloads(state)
        if not base["on"]:
            try:
                self._put_state(light_id, {**color, **base, "on":False, "transitiontime":0})
            except HueApiError as exc:
                # Older Hue bridges may reject dormant color/brightness
                # changes (201). Always explicitly confirm OFF; do not wake
                # a lamp that was originally off merely to set hidden values.
                dormant_fields=(set(color)|set(base))-{"on"}
                if exc.error_type!=201 or exc.address not in {
                        f"/lights/{light_id}/state/{key}" for key in dormant_fields}:
                    raise
                self._put_state(light_id, {"on":False,"transitiontime":0})
                # Exact stored color/brightness still requires readback.
                # If they differ, the normal restore report stays pending.
                raise HueBridgeError("Hue declined dormant state; OFF confirmed, metadata not confirmed") from exc
            return
        self._put_state(light_id, {"on":True, "transitiontime":0})
        self._sleep(.16)
        if color: self._put_state(light_id, {**color, "transitiontime":2})
        if "bri" in base:
            self._put_state(light_id, {"on":True, "bri":base["bri"], "transitiontime":4})
        self._put_state(light_id, {"on":True, "transitiontime":0})

    @staticmethod
    def _test_payload(percent: int, tone: str) -> dict[str, Any]:
        if type(percent) is not int or not 0 <= percent <= MAX_AMBIENT_PERCENT:
            raise HueBridgeError("Ambient brightness must be between 0 and 15 percent")
        if tone not in {"neutral", "warm", "cool", "red", "green", "blue"}:
            raise HueBridgeError("Unsupported ambient tone")
        if percent == 0: return {"on":False}
        payload = {"on": True, "bri": max(1, min(254, int(round(254 * percent / 100))))}
        if tone in {"warm", "cool", "neutral"}:
            payload["ct"] = {"warm":454, "cool":153, "neutral":250}[tone]
        else:
            payload.update({"hue":{"red":0, "green":21845, "blue":43690}[tone], "sat":254})
        return payload

    def _apply_test_payload(self, light_id: str, payload: dict[str, Any]) -> None:
        try:
            self._put_state(light_id, payload)
        except HueApiError as exc:
            # Preserve the original white-only lamp fallback, but only on an
            # explicit unsupported-color error for this exact selected light;
            # never retry an ambiguous transport failure.
            color_fields = {key for key in ("ct", "hue", "sat") if key in payload}
            if exc.error_type != 6 or exc.address not in {
                    f"/lights/{light_id}/state/{key}" for key in color_fields}:
                raise
            self._put_state(light_id, {key: value for key, value in payload.items() if key in {"on", "bri"}})

    def set_light(self, light_id: str, *, percent: int, tone: str="neutral") -> None:
        payload = self._test_payload(percent, tone)
        self._check_control((light_id,))
        self._apply_test_payload(light_id, payload)

    def all_off(self, light_ids: Iterable[str]) -> None:
        ids = _selected(light_ids)
        self._check_control(ids)
        for light_id in ids: self._put_state(light_id, {"on": False})

    def apply_scene(self, scene: AmbientScene) -> None:
        if not isinstance(scene, AmbientScene) or not isinstance(scene.states, dict):
            raise HueBridgeError("Invalid ambient scene")
        ids = _selected(scene.states)
        payloads = {}
        for light_id in ids:
            state = scene.states[light_id]
            if not isinstance(state, dict) or set(state) != {"percent", "tone"}:
                raise HueBridgeError("Invalid ambient scene state")
            payloads[light_id] = self._test_payload(state["percent"], state["tone"])
        self._check_control(ids)
        for light_id in ids:
            self._apply_test_payload(light_id, payloads[light_id])

    @staticmethod
    def _restore_payloads(state: dict[str,Any]) -> tuple[dict[str,Any],dict[str,Any]]:
        state = _checked_state(state)
        base = {key:state[key] for key in ("on","bri") if key in state}
        mode = state.get("colormode")
        color = {key:state[key] for key in {"ct":("ct",), "xy":("xy",), "hs":("hue","sat")}.get(mode, ())}
        return base, color

    @staticmethod
    def _state_matches(current: dict[str,Any], expected: dict[str,Any]) -> tuple[bool,str]:
        if current.get("reachable") is not True:
            return False, "Lamp not reachable"
        mismatches = []
        for key, wanted in expected.items():
            actual = current.get(key)
            if key == "on": equal = type(actual) is bool and actual == wanted
            elif key == "colormode": equal = isinstance(actual, str) and actual == wanted
            elif key == "xy":
                equal = (isinstance(actual, list) and len(actual) == 2 and
                         all(type(a) in (int,float) and math.isfinite(a) and abs(a-b) <= .012
                             for a,b in zip(actual,wanted)))
            else:
                tolerance = 300 if key == "hue" else 2
                equal = (type(actual) is int and abs(actual-wanted) <= tolerance)
            if not equal: mismatches.append(key)
        return not mismatches, ("Mismatched values: " + ", ".join(mismatches) if mismatches else "")

    def restore_state(self, snapshot: dict[str,dict[str,Any]], *, max_attempts: int=4,
                      verify: bool=True, verify_delay: float=.55,
                      verification_reads: int=2) -> HueRestoreReport:
        """Original bounded staged restore with repeated bridge readback."""
        states = _checked_snapshot(snapshot)
        if (type(max_attempts) is not int or not 1 <= max_attempts <= 4 or
                type(verification_reads) is not int or not 1 <= verification_reads <= 4 or
                type(verify) is not bool or type(verify_delay) not in (int,float) or
                not math.isfinite(verify_delay) or not 0 <= verify_delay <= 5):
            raise HueBridgeError("Invalid Hue restore bounds")
        self._check_control(states)
        required_reads = verification_reads if verify else 0
        remaining = set(states)
        restored: set[str] = set()
        last_errors: dict[str,str] = {}
        names = {light_id: f"Hue {light_id}" for light_id in states}
        used_attempts = total_reads = 0
        for attempt in range(1, max_attempts+1):
            used_attempts = attempt
            if attempt > 1:
                self._check_control(remaining)
            apply_errors = {}
            for light_id in sorted(remaining):
                try: self._apply_restore_state(light_id, states[light_id])
                except HueBridgeError: apply_errors[light_id] = "State update unconfirmed"
            if verify:
                confirmations = {light_id:0 for light_id in remaining}
                for read_index in range(required_reads):
                    delay = verify_delay + read_index*.45
                    if delay > 0: self._sleep(delay)
                    total_reads += 1
                    try:
                        raw = self._request("GET", "/lights")
                        if not isinstance(raw, dict): raise HueBridgeError("Invalid Hue readback")
                        for light_id in sorted(remaining):
                            light = raw.get(light_id)
                            light = light if isinstance(light, dict) else {}
                            name = light.get("name")
                            if isinstance(name, str) and len(name) <= 256:
                                names[light_id] = name
                            current = light.get("state")
                            current = current if isinstance(current,dict) else {}
                            base, color = self._restore_payloads(states[light_id])
                            expected = {**base, **color}
                            if "colormode" in states[light_id]:
                                expected["colormode"] = states[light_id]["colormode"]
                            matches, detail = self._state_matches(current, expected)
                            if matches:
                                confirmations[light_id] += 1
                                last_errors.pop(light_id, None)
                            else:
                                confirmations[light_id] = 0
                                last_errors[light_id] = detail or apply_errors.get(light_id, "Not confirmed")
                    except HueBridgeError:
                        for light_id in remaining:
                            confirmations[light_id] = 0
                            last_errors[light_id] = "State readback failed"
                confirmed = {light_id for light_id, count in confirmations.items() if count >= required_reads}
                restored.update(confirmed)
                remaining -= confirmed
            else:
                restored.update(remaining - apply_errors.keys())
                remaining = set(apply_errors)
                last_errors.update(apply_errors)
            if not remaining: break
            if attempt < max_attempts: self._sleep(min(1.2, .25*attempt))
        failed = {light_id: f"{names[light_id]} (ID {light_id}): {last_errors.get(light_id, 'Not confirmed')}"
                  for light_id in sorted(remaining)}
        report = HueRestoreReport(not failed, used_attempts, tuple(sorted(restored)),
                                  failed, bool(verify and not failed), total_reads, True)
        if failed:
            raise HueRestoreError("Hue state not fully restored: " + ", ".join(names[key] for key in sorted(failed)), report)
        return report


def full_brightness_hue_target(snapshot: dict[str,dict[str,Any]]) -> dict[str,dict[str,Any]]:
    """Original explicit target transformation, never automatically applied."""
    return {key: dict(state, on=True, bri=254) for key, state in _checked_snapshot(snapshot).items()}
