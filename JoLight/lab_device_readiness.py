"""Original read-only lab power and camera evidence checks.

The actual Shelly GET adapter is shared with JoPower; no duplicate HTTP
implementation, output command, device discovery or authorization.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import threading
import time
from typing import Callable, Sequence

from JoPower.shelly_switch import HttpShellyRpcTransport


class ReadinessDenied(RuntimeError):
    """Unsafe, incomplete, malformed or unverifiable observation."""


@dataclass(frozen=True, slots=True)
class ShellyOffEvidence:
    device_id: str = field(repr=False)
    output_off: bool
    active_power_w: float
    observed_monotonic_s: float
    physical_isolation_verified: bool = field(default=False, init=False)


class ReadOnlyShellyObserver:
    """One explicit local off-state check. Reported state is not isolation.

    Reuses the existing JoPower fixed-GET transport with switching disabled.
    An absolute return deadline retires this observer on timeout. A blocked
    HTTP read already in flight may finish; no retry or state change occurs.
    """

    def __init__(
        self, address: str, expected_device_id: str, *, switch_id: int = 0,
        monotonic: Callable[[], float] = time.monotonic,
        request_timeout_s: float = 2.0,
    ) -> None:
        if (type(request_timeout_s) not in (int, float)
                or not math.isfinite(request_timeout_s)
                or not 0 < request_timeout_s <= 8.0):
            raise ReadinessDenied("SHELLY_RPC_DEADLINE_INVALID")
        try:
            self._transport = HttpShellyRpcTransport(
                "http://" + address, device_id=expected_device_id, switch_ids=(switch_id,),
                allow_switching=False, timeout_s=min(float(request_timeout_s), 2.0),
            )
        except (ValueError, TypeError) as exc:
            raise ReadinessDenied("SHELLY_EXPLICIT_SCOPE_INVALID") from exc
        self._switch_id = switch_id
        self._expected_id = expected_device_id
        self._monotonic = monotonic
        self._request_timeout_s = float(request_timeout_s)
        self._timed_out = False
        self._request_lock = threading.Lock()

    def confirm_off(self) -> ShellyOffEvidence:
        with self._request_lock:
            if self._timed_out:
                raise ReadinessDenied("SHELLY_RPC_PREVIOUS_TIMEOUT")
            completed = threading.Event()
            results: list[ShellyOffEvidence] = []
            errors: list[Exception] = []
            def worker() -> None:
                try:
                    state = self._transport.call("Switch.GetStatus", {"id": self._switch_id})
                    if type(state.get("id")) is not int or state["id"] != self._switch_id:
                        raise ReadinessDenied("SHELLY_SWITCH_ID_MISMATCH")
                    if state.get("output") is not False:
                        raise ReadinessDenied("SHELLY_SWITCH_NOT_CONFIRMED_OFF")
                    watts = state.get("apower")
                    if type(watts) not in (float, int) or not math.isfinite(watts) or not 0 <= watts <= 1:
                        raise ReadinessDenied("SHELLY_NONZERO_OR_INVALID_POWER")
                    observed = self._monotonic()
                    if type(observed) not in (float, int) or not math.isfinite(observed):
                        raise ReadinessDenied("SHELLY_CLOCK_INVALID")
                    results.append(ShellyOffEvidence(self._expected_id, True, float(watts), float(observed)))
                except Exception as exc:
                    errors.append(exc)
                finally:
                    completed.set()
            thread = threading.Thread(target=worker, daemon=True, name="LabPower-read-only")
            thread.start()
            if not completed.wait(self._request_timeout_s):
                self._timed_out = True
                raise ReadinessDenied("SHELLY_RPC_ABSOLUTE_DEADLINE_EXCEEDED")
            if errors or not results:
                raise ReadinessDenied("SHELLY_OFF_NOT_VERIFIED") from (errors[0] if errors else None)
            return results[0]


@dataclass(frozen=True, slots=True)
class CameraEvidence:
    role: str
    device_id: str
    frame_monotonic: float
    capture_generation: int
    connected: bool
    calibrated: bool


_REQUIRED_ROLES = frozenset(("calcam", "kicam_left", "kicam_right"))


def verify_camera_evidence(
    cameras: Sequence[CameraEvidence], *, now_monotonic: float,
    max_age_s: float = 2.0,
) -> dict[str, str]:
    """Validate supplied recent frames; does not fetch, parse or trust cameras.

    The trusted camera coordinator must supply actual observation provenance
    and ensure timestamp values share the same monotonic clock domain.
    """
    if (type(now_monotonic) not in (float, int) or not math.isfinite(now_monotonic)
            or type(max_age_s) not in (float, int) or not 0 < max_age_s <= 5):
        raise ReadinessDenied("CAMERA_CLOCK_OR_WINDOW_INVALID")
    if type(cameras) not in (tuple, list) or len(cameras) != len(_REQUIRED_ROLES):
        raise ReadinessDenied("CAMERAS_MISSING")
    result: dict[str, str] = {}
    for item in cameras:
        if not isinstance(item, CameraEvidence):
            raise ReadinessDenied("CAMERA_EVIDENCE_SCHEMA_INVALID")
        if (type(item.role) is not str or item.role not in _REQUIRED_ROLES
                or item.role in result or type(item.device_id) is not str
                or not item.device_id.strip()
                or item.device_id != item.device_id.strip()):
            raise ReadinessDenied("CAMERA_IDENTITY_MISMATCH")
        if type(item.connected) is not bool or not item.connected:
            raise ReadinessDenied("CAMERA_DISCONNECTED")
        if type(item.calibrated) is not bool or not item.calibrated:
            raise ReadinessDenied("CAMERA_NOT_CALIBRATED")
        if type(item.capture_generation) is not int or item.capture_generation < 1:
            raise ReadinessDenied("CAMERA_CAPTURE_GENERATION_MISSING")
        ts = item.frame_monotonic
        if type(ts) not in (float, int) or not math.isfinite(ts):
            raise ReadinessDenied("CAMERA_TIMESTAMP_INVALID")
        if not 0 <= now_monotonic - ts <= max_age_s:
            raise ReadinessDenied("CAMERA_FRAME_STALE_OR_FUTURE")
        if item.device_id in result.values():
            raise ReadinessDenied("DUPLICATE_CAMERA_HARDWARE_ID")
        result[item.role] = item.device_id
    if set(result) != _REQUIRED_ROLES:
        raise ReadinessDenied("CAMERA_ROLES_INCOMPLETE")
    return result


@dataclass(frozen=True, slots=True)
class AtticFixtureRange:
    profile: str
    start: int
    channels: int


_EXPECTED_ATTIC = (
    AtticFixtureRange("spotone_11", 1, 11),
    AtticFixtureRange("washq_14", 12, 14),
    AtticFixtureRange("crownfx_22", 26, 22),
    AtticFixtureRange("superfly_5", 48, 5),
)


def verify_attic_dmx_ranges(selected: Sequence[AtticFixtureRange]) -> tuple[int, int]:
    """Check the expected *configured* DMX range; never send DMX.

    This is only patch consistency. Real bridge ownership, actual output
    universe, strobe/auto/reset suppression and channel-value validation
    require an independent test under a reviewed local coordinator.
    """
    if type(selected) not in (tuple, list):
        raise ReadinessDenied("ATTIC_DMX_SELECTION_INVALID")
    if any(type(item) is not AtticFixtureRange or
           type(item.start) is not int or type(item.channels) is not int or
           type(item.profile) is not str for item in selected):
        raise ReadinessDenied("ATTIC_DMX_RANGE_SCHEMA_INVALID")
    if tuple(sorted(selected, key=lambda item: item.start)) != _EXPECTED_ATTIC:
        raise ReadinessDenied("ATTIC_DMX_PATCH_MISMATCH_OR_HAZER_INCLUDED")
    return (1, 52)
