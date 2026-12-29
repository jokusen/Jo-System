"""SpotOne first-fixture DMX frame safety contract, forced NullOutput only.

NEVER a real DMX bridge, approval source, fixture connector or E-stop.
Even a green test in this module is not physical acceptance. The constructor
rejects every actual OutputBackend except exact, built-in NullOutput.
"""
from __future__ import annotations

import threading
import weakref

from .lab_hardware_authorization import (
    HardwareAuthorizationDenied, HardwareSafetySnapshot,
    HardwareSessionBinding, LocalSessionAuthorization,
)
from .outputs import NullOutput


class SpotOneBoundaryDenied(PermissionError):
    """Denied simulated fixture intent. There is no physical output."""


_COLOR_VALUES = frozenset((0, 4, 14, 24, 34, 44, 54, 64, 74))
_FRAME_LEN = 512
_SPOTONE_CHANNELS = 11
# Captured known in-memory implementation; a caller cannot replace the
# instance send method with a physical hardware callback.
_NULL_SINK_SEND = NullOutput.send
_REGISTRY_LOCK = threading.RLock()
_ACTIVE_OUTPUTS = weakref.WeakKeyDictionary()


class SimulatedSpotOneBoundary:
    """Atomic owner + authorization + conservative SpotOne channel validator.

    This purposely has no pluggable real-output backend. Connecting physical
    DMX requires an independent hardware design and physical acceptance.
    """

    def __init__(
        self, *, output: NullOutput, authority: LocalSessionAuthorization,
        scope: HardwareSessionBinding,
    ) -> None:
        if type(output) is not NullOutput:
            raise SpotOneBoundaryDenied("NULL_OUTPUT_ONLY")
        if type(authority) is not LocalSessionAuthorization:
            raise SpotOneBoundaryDenied("LOCAL_AUTHORITY_REQUIRED")
        scope.validate()
        if (scope.universe != 1 or scope.dmx_first != 1 or scope.dmx_last != 11
                or len(scope.fixture_ids) != 1
                or not scope.allow_real_output or not scope.allow_pan_tilt
                or scope.allow_power or scope.max_dimmer_percent > 10):
            raise SpotOneBoundaryDenied("SINGLE_SPOTONE_SCOPE_REQUIRED")
        self._output = output
        self._authority = authority
        self._scope = scope
        # ONE shared lock with direct authority revocation / BLACKOUT. No
        # check-then-dispatch window survives another thread's revoke().
        self._lock = authority._lock
        self._owner_token: object | None = None
        self._owner_name: str | None = None
        self._blackout_latched = False
        self._last_position: bytes | None = None
        self._last_frame = bytes(_FRAME_LEN)
        with _REGISTRY_LOCK, self._lock:
            existing = _ACTIVE_OUTPUTS.get(output)
            if (authority._simulation_boundary is not None
                    or existing is not None and existing() is not None):
                raise SpotOneBoundaryDenied("DUPLICATE_SIMULATED_DISPATCHER")
            authority._simulation_boundary = self
            _ACTIVE_OUTPUTS[output] = weakref.ref(self)

    def acquire(self, owner_token: object, *, owner_name: str) -> None:
        with self._lock:
            if self._blackout_latched:
                raise SpotOneBoundaryDenied("BLACKOUT_LATCHED")
            if (owner_name != "fixture_research" or owner_token is None
                    or self._owner_token is not None):
                self._latch("EXCLUSIVE_OUTPUT_OWNER_DENIED")
                raise SpotOneBoundaryDenied("EXCLUSIVE_OUTPUT_OWNER_DENIED")
            self._owner_token = owner_token
            self._owner_name = owner_name

    def _dark_frame(self) -> bytes:
        result = bytearray(_FRAME_LEN)
        if self._last_position is not None:
            result[:4] = self._last_position
        return bytes(result)

    def _on_authority_revoked_locked(self) -> None:
        """Authority callback under THE shared RLock, including direct revoke."""
        if self._blackout_latched:
            return
        self._blackout_latched = True
        self._owner_token = None
        self._owner_name = None
        dark = self._dark_frame()
        try:
            _NULL_SINK_SEND(self._output, dark)
            self._last_frame = dark
        except Exception:
            # Revocation stays latched; no physical output exists here.
            pass

    def _latch(self, reason: str) -> None:
        self._authority.revoke(reason)

    def assert_blackout(self) -> None:
        with self._lock:
            self._authority.notify_blackout_asserted()

    def safe_dark_and_release(self) -> None:
        with self._lock:
            self._latch("RELEASED")

    def submit(
        self, owner_token: object, frame: bytes,
        live: HardwareSafetySnapshot,
    ) -> bytes:
        """Check and simulate a single 512-byte universe-1 SpotOne frame."""
        with self._lock:
            if self._blackout_latched:
                raise SpotOneBoundaryDenied("BLACKOUT_LATCHED")
            try:
                if (owner_token is not self._owner_token
                        or self._owner_name != "fixture_research"):
                    raise SpotOneBoundaryDenied("OUTPUT_OWNER_CHANGED")
                if (type(frame) is not bytes or len(frame) != _FRAME_LEN
                        or any(frame[_SPOTONE_CHANNELS:])):
                    raise SpotOneBoundaryDenied("FRAME_LENGTH_OR_SCOPE_INVALID")
                # Fine Pan/Tilt are treated like coarse channels: any position
                # change, including first use, needs physical clearance.
                if not self._scope.allow_pan_tilt or not live.mechanical_clearance:
                    raise SpotOneBoundaryDenied("PAN_TILT_CLEARANCE_REQUIRED")
                if frame[4] not in _COLOR_VALUES:
                    raise SpotOneBoundaryDenied("UNKNOWN_COLOR_WHEEL_VALUE")
                if frame[5] != 0 or frame[6] != 0:
                    raise SpotOneBoundaryDenied("GOBO_OR_STROBE_FORBIDDEN")
                if frame[7] > self._scope.max_dimmer_percent * 255 // 100:
                    raise SpotOneBoundaryDenied("DIMMER_LIMIT_EXCEEDED")
                if frame[8] != 255:
                    raise SpotOneBoundaryDenied("SLOW_MOVEMENT_SPEED_REQUIRED")
                if frame[9] != 0 or frame[10] != 0:
                    raise SpotOneBoundaryDenied("AUTO_SOUND_RESET_FORBIDDEN")
                self._authority.check("dmx_intent", self._scope, live)
                self._authority.check("pan_tilt", self._scope, live)
                # A same-thread callback can re-enter BLACKOUT even under
                # the shared RLock. Never restore a lit frame afterward.
                if self._blackout_latched or not self._authority._lease:
                    raise SpotOneBoundaryDenied("SAFETY_REVOKED_BEFORE_DISPATCH")
                _NULL_SINK_SEND(self._output, frame)
                self._last_frame = frame
                self._last_position = frame[:4]
                return bytes(frame)
            except Exception as exc:
                self._latch("FRAME_OR_INTERLOCK_REJECTED")
                if isinstance(exc, SpotOneBoundaryDenied):
                    raise
                raise SpotOneBoundaryDenied("FRAME_OR_INTERLOCK_REJECTED") from exc

    @property
    def last_simulated_frame(self) -> bytes:
        with self._lock:
            return bytes(self._last_frame)

    @property
    def blackout_latched(self) -> bool:
        with self._lock:
            return self._blackout_latched

    def __getstate__(self):
        raise TypeError("Simulated boundary session cannot be serialized")

    def __reduce_ex__(self, protocol):
        raise TypeError("Simulated boundary session cannot be serialized")
