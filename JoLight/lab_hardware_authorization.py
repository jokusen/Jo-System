"""Hardware-free, in-memory authorization lease contract for local VisionLab tests.

This is NOT a production approval UI or hardware driver. A future trusted,
operator-present local UI must supply a fresh confirmation callback, and a
separately reviewed runtime must perform actual safety/output checks. Never
load grants from files, command-line flags, remote requests or environment.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import math
import threading
import time
from typing import Callable


_SHA40 = re.compile(r"^[0-9a-f]{40}$")
_SHA64 = re.compile(r"^[0-9a-f]{64}$")
_MAX_LOCAL_LEASE_S = 1800.0


class HardwareAuthorizationDenied(PermissionError):
    """Fail-closed denial: no physical I/O is performed here."""


@dataclass(frozen=True, slots=True)
class HardwareSessionBinding:
    session_id: str
    build_sha: str
    configuration_sha256: str
    fixture_ids: tuple[str, ...]
    camera_ids: tuple[tuple[str, str], ...]
    shelly_device_id: str
    universe: int
    dmx_first: int
    dmx_last: int
    max_dimmer_percent: int
    allow_real_output: bool = False
    allow_power: bool = False
    allow_pan_tilt: bool = False

    def validate(self) -> None:
        if any(type(value) is not bool for value in (
            self.allow_real_output, self.allow_power, self.allow_pan_tilt
        )):
            raise HardwareAuthorizationDenied("ACTION_SCOPE_FLAGS_NOT_BOOLEAN")
        if not (self.allow_real_output or self.allow_power):
            raise HardwareAuthorizationDenied("EMPTY_REAL_ACTION_SCOPE")
        if self.allow_pan_tilt and not self.allow_real_output:
            raise HardwareAuthorizationDenied("PAN_TILT_WITHOUT_REAL_OUTPUT")
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise HardwareAuthorizationDenied("SESSION_ID_MISSING")
        if not isinstance(self.build_sha, str) or not _SHA40.fullmatch(self.build_sha):
            raise HardwareAuthorizationDenied("EXACT_BUILD_SHA_REQUIRED")
        if not isinstance(self.configuration_sha256, str) or not _SHA64.fullmatch(self.configuration_sha256):
            raise HardwareAuthorizationDenied("EXACT_CONFIGURATION_SHA_REQUIRED")
        if (type(self.fixture_ids) is not tuple or not self.fixture_ids
                or any(type(x) is not str or not x.strip() for x in self.fixture_ids)
                or len(set(self.fixture_ids)) != len(self.fixture_ids)):
            raise HardwareAuthorizationDenied("FIXTURE_SCOPE_INVALID")
        if (type(self.camera_ids) is not tuple or
                any(type(c) is not tuple or len(c) != 2
                    or any(type(part) is not str or not part.strip() for part in c)
                    for c in self.camera_ids)):
            raise HardwareAuthorizationDenied("CAMERA_IDENTITY_INVALID")
        # This contract supports only this simulated three-camera profile.
        # Future rigs require a separately reviewed, profile-bound role policy.
        required_roles = {"calcam", "kicam_left", "kicam_right"}
        if (len(self.camera_ids) != len(required_roles)
                or {c[0] for c in self.camera_ids} != required_roles
                or len({c[1] for c in self.camera_ids}) != len(self.camera_ids)):
            raise HardwareAuthorizationDenied("CAMERA_ROLES_INCOMPLETE")
        if not isinstance(self.shelly_device_id, str) or not self.shelly_device_id.strip():
            raise HardwareAuthorizationDenied("SHELLY_IDENTITY_REQUIRED")
        if (type(self.universe) is not int or type(self.dmx_first) is not int
                or type(self.dmx_last) is not int or self.universe != 1
                or not (1 <= self.dmx_first <= self.dmx_last <= 512)):
            raise HardwareAuthorizationDenied("SIMULATED_DMX_SCOPE_INVALID")
        if type(self.max_dimmer_percent) is not int or not (
            0 <= self.max_dimmer_percent <= 10
        ):
            raise HardwareAuthorizationDenied("DIMMER_LIMIT_EXCEEDED")


@dataclass(frozen=True, slots=True)
class HardwareSafetySnapshot:
    """Assertions supplied by a future *trusted local* hardware coordinator.

    The assertions alone are not verified sensor readings or permission.
    The real adapter must independently check them at each transition.
    """
    binding: HardwareSessionBinding
    blackout: bool
    blackout_epoch: int
    bridge_verified: bool
    camera_verified: bool
    shelly_identity_verified: bool
    power_precheck_off: bool
    startup_dark_verified: bool
    mechanical_clearance: bool
    output_owner: str


@dataclass(frozen=True, slots=True)
class HardwareApprovalRequest:
    """The exact session *and duration* to show to the physical operator."""
    binding: HardwareSessionBinding
    duration_s: float


@dataclass(frozen=True, slots=True)
class _Lease:
    binding: HardwareSessionBinding
    approved_by: str
    expires_monotonic: float
    blackout_epoch: int


class LocalSessionAuthorization:
    """In-memory scope/timeout/interlock guard; absolutely no hardware I/O.

    approval_source is a *trusted local operator UI* callback returning an
    operator ID after an actual fresh human approval. No source => fail-closed.
    This class does NOT verify the callback's trustworthiness or connect it
    to real equipment. It must not be wired directly to an HTTP/cloud CLI.
    """

    def __init__(
        self,
        approval_source: Callable[[HardwareApprovalRequest], str | None] | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._approval_source = approval_source
        self._clock = clock
        self._last_clock: float | None = None
        self._lease: _Lease | None = None
        self._revocation_generation = 0
        self._lock = threading.RLock()
        self._power_on_consumed = True
        # At most one hardware-free simulated boundary may be attached.
        # Its revocation hook runs under this very same authority lock.
        self._simulation_boundary = None

    def _read_clock(self) -> float:
        try:
            now = self._clock()
            if (type(now) not in (int, float) or not math.isfinite(now)
                    or now < 0 or self._last_clock is not None and now < self._last_clock):
                raise ValueError("invalid or reversed monotonic clock")
        except Exception as exc:
            self.revoke("invalid_clock")
            raise HardwareAuthorizationDenied("MONOTONIC_CLOCK_INVALID") from exc
        self._last_clock = now
        return now

    @property
    def armed(self) -> bool:
        with self._lock:
            lease = self._lease
            if lease is None:
                return False
            generation = self._revocation_generation
            try:
                current = self._read_clock()
            except HardwareAuthorizationDenied:
                return False
            # Even a supplied clock callback may reentrantly revoke().
            if (self._lease is not lease or self._revocation_generation != generation):
                return False
            if current >= lease.expires_monotonic:
                self.revoke("expired")
                return False
            return True

    def revoke(self, reason: str = "operator_or_safety_stop") -> None:
        """Latched revocation; a new *fresh local* confirmation is required."""
        with self._lock:
            self._lease = None
            self._power_on_consumed = True
            self._revocation_generation += 1
            if self._simulation_boundary is not None:
                self._simulation_boundary._on_authority_revoked_locked()

    def notify_blackout_asserted(self) -> None:
        """Independent BLACKOUT path must call on every assertion, even a pulse."""
        self.revoke("blackout_event")

    @staticmethod
    def _check_live(
        scope: HardwareSessionBinding, live: HardwareSafetySnapshot,
        *, action: str,
    ) -> None:
        if scope != live.binding:
            raise HardwareAuthorizationDenied("SESSION_BINDING_CHANGED")
        for field_name in (
            "blackout", "bridge_verified", "camera_verified",
            "shelly_identity_verified", "power_precheck_off",
            "startup_dark_verified", "mechanical_clearance",
        ):
            if type(getattr(live, field_name)) is not bool:
                raise HardwareAuthorizationDenied("INTERLOCK_BOOLEAN_REQUIRED")
        if type(live.blackout_epoch) is not int or live.blackout_epoch < 0:
            raise HardwareAuthorizationDenied("BLACKOUT_EPOCH_INVALID")
        if live.blackout:
            raise HardwareAuthorizationDenied("BLACKOUT_ACTIVE")
        if live.output_owner != "fixture_research" and action in {"dmx_intent", "pan_tilt"}:
            raise HardwareAuthorizationDenied("RESEARCH_OUTPUT_OWNERSHIP_REQUIRED")
        if live.output_owner not in {"fixture_research", "none"}:
            raise HardwareAuthorizationDenied("OUTPUT_OWNERSHIP_CONFLICT")
        if not live.bridge_verified:
            raise HardwareAuthorizationDenied("DMX_BRIDGE_UNVERIFIED")
        if not live.camera_verified:
            raise HardwareAuthorizationDenied("CAMERA_NOT_READY")
        if not live.shelly_identity_verified:
            raise HardwareAuthorizationDenied("SHELLY_IDENTITY_CHANGED")
        if scope.allow_pan_tilt and not live.mechanical_clearance:
            raise HardwareAuthorizationDenied("MOVEMENT_CLEARANCE_LOST")
        if action == "power_on" and (
            not live.power_precheck_off or not live.startup_dark_verified
        ):
            raise HardwareAuthorizationDenied("POWER_PRECHECK_OR_DARK_MISSING")

    def arm(
        self, scope: HardwareSessionBinding, live: HardwareSafetySnapshot,
        *, duration_s: float = 300.0,
    ) -> None:
        # Clear previous grant AND capture generation in the same atomic
        # boundary so a concurrent BLACKOUT cannot slip into the gap.
        with self._lock:
            self.revoke()
            start_generation = self._revocation_generation
        scope.validate()
        if (type(duration_s) not in (int, float)
                or not 0 < duration_s <= _MAX_LOCAL_LEASE_S):
            raise HardwareAuthorizationDenied("LEASE_DURATION_INVALID")
        self._check_live(scope, live, action="power_on" if scope.allow_power else "dmx_intent")
        if self._approval_source is None:
            raise HardwareAuthorizationDenied("LOCAL_OPERATOR_CONFIRMATION_UNAVAILABLE")
        operator = self._approval_source(HardwareApprovalRequest(scope, float(duration_s)))
        # Generation check and publication are ONE atomic operation relative
        # to BLACKOUT/revoke. Never hold this lock across the operator UI.
        with self._lock:
            if self._revocation_generation != start_generation:
                raise HardwareAuthorizationDenied("SAFETY_REVOKED_DURING_APPROVAL")
            if not isinstance(operator, str) or not operator.strip():
                raise HardwareAuthorizationDenied("LOCAL_OPERATOR_DENIED")
            expiry = self._read_clock() + duration_s
            if self._revocation_generation != start_generation:
                raise HardwareAuthorizationDenied("SAFETY_REVOKED_DURING_APPROVAL")
            self._lease = _Lease(scope, operator.strip(), expiry,
                                 live.blackout_epoch)
            self._power_on_consumed = False

    def check(
        self, action: str, scope: HardwareSessionBinding,
        live: HardwareSafetySnapshot,
    ) -> None:
        with self._lock:
            lease = self._lease
            if lease is None:
                raise HardwareAuthorizationDenied("SESSION_NOT_AUTHORIZED")
            generation = self._revocation_generation
            now = self._read_clock()
            # The clock is injectable; a callback can revoke (and latch
            # BLACKOUT) reentrantly while we hold the shared RLock.
            if (self._lease is not lease
                    or self._revocation_generation != generation):
                raise HardwareAuthorizationDenied("SESSION_REVOKED_DURING_CHECK")
            if now >= lease.expires_monotonic:
                self.revoke("expired")
                raise HardwareAuthorizationDenied("SESSION_AUTHORIZATION_EXPIRED")
            if scope != lease.binding:
                self.revoke("identity_changed")
                raise HardwareAuthorizationDenied("AUTHORIZED_SCOPE_CHANGED")
            if (type(live.blackout_epoch) is not int
                    or live.blackout_epoch != lease.blackout_epoch):
                self.revoke("blackout_generation_changed")
                raise HardwareAuthorizationDenied("BLACKOUT_ASSERTED_SINCE_ARM")
            try:
                self._check_live(scope, live, action=action)
            except HardwareAuthorizationDenied:
                self.revoke("interlock")
                raise
            if (self._lease is not lease
                    or self._revocation_generation != generation):
                raise HardwareAuthorizationDenied("SESSION_REVOKED_DURING_CHECK")
            if action == "power_on":
                permitted = scope.allow_power and not self._power_on_consumed
            elif action == "dmx_intent":
                permitted = scope.allow_real_output
            elif action == "pan_tilt":
                permitted = scope.allow_real_output and scope.allow_pan_tilt
            else:
                raise HardwareAuthorizationDenied("UNSUPPORTED_REAL_ACTION")
            if not permitted:
                raise HardwareAuthorizationDenied("ACTION_NOT_IN_SCOPE_OR_CONSUMED")
            if action == "power_on":
                # Consumed BEFORE caller can attempt the physical transition.
                # On failed power-on the operator must explicitly approve again.
                self._power_on_consumed = True

    def audit_summary(self) -> dict[str, object]:
        """Metadata only; NEVER a restorable authorization token."""
        return {
            "authorization_type": "ephemeral_local_session",
            "armed": self.armed,
            "restorable": False,
        }

    def __getstate__(self):
        raise TypeError("Physical hardware authority must not be serialized")

    def __reduce_ex__(self, protocol):
        raise TypeError("Physical hardware authority must not be serialized")
