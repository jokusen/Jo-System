from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class TestState(str, Enum):
    IDLE = "idle"
    PRECHECK = "precheck"
    WAIT_FOR_SESSION_AUTH = "wait_for_session_auth"
    WAIT_FOR_DEVICES = "wait_for_devices"
    CAMERA_CHECK = "camera_check"
    DMX_CHECK = "dmx_check"
    POWER_UP = "power_up"
    PATCH_VERIFY = "patch_verify"
    FIXTURE_SANITY = "fixture_sanity"
    FIXTURE_TESTS = "fixture_tests"
    GROUP_TESTS = "group_tests"
    AUTONOMOUS_LEARNING = "autonomous_learning"
    SAFE_DARK = "safe_dark"
    REPORT = "report"
    POWER_DOWN = "power_down"
    COMPLETE = "complete"
    BLOCKED = "blocked"
    FAILED_SAFE = "failed_safe"
    RECOVERY_REQUIRED = "recovery_required"
    ABORTED = "aborted"


class FixtureResultStatus(str, Enum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    PATCH_SUSPECT = "patch_suspect"
    ISOLATED = "isolated"
    SKIPPED = "skipped"
    VERIFIED = "verified"
    INCONCLUSIVE = "inconclusive"


class TestResultLevel(str, Enum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    SAFETY_ABORT = "safety_abort"



@dataclass(frozen=True, slots=True)
class FixtureSelection:
    include: str = "all"
    exclude_profiles: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CameraRequirements:
    required_roles: tuple[str, ...]
    allow_degraded: bool = False


@dataclass(frozen=True, slots=True)
class OutputRequirements:
    backend: str
    universe: int
    require_central_output: bool = True


@dataclass(frozen=True, slots=True)
class SafetyRequirements:
    safe_dimmer_percent: int
    initial_pan_tilt_offset_deg: int


@dataclass(frozen=True, slots=True)
class TestSelection:
    identity: bool = True
    dimmer: bool = True
    colors: bool = True
    movement: bool = True
    effects: bool = True
    groups: bool = True
    autonomous_learning: bool = True


@dataclass(frozen=True, slots=True)
class TestProfile:
    schema: str
    profile_id: str
    version: int
    fixtures: FixtureSelection
    cameras: CameraRequirements
    output: OutputRequirements
    safety: SafetyRequirements
    power_backend: str
    tests: TestSelection



@dataclass(frozen=True, slots=True)
class TestAuthorizationScope:
    session_id: str
    fixture_ids: tuple[str, ...] = ()
    allow_real_output: bool = False
    allow_pan_tilt: bool = False
    allow_power: bool = False

    def __post_init__(self):
        if (type(self.session_id) is not str or not self.session_id
                or type(self.fixture_ids) is not tuple
                or any(type(value) is not str or not value for value in self.fixture_ids)
                or len(self.fixture_ids)!=len(set(self.fixture_ids))
                or any(type(getattr(self,name)) is not bool for name in
                       ("allow_real_output","allow_pan_tilt","allow_power"))):
            raise ValueError("explicit session and boolean scope required")


@dataclass(frozen=True, slots=True)
class BuildIdentity:
    version: str
    commit_sha: str
    dirty: bool = False


@dataclass(frozen=True, slots=True)
class TestSessionSnapshot:
    session_id: str
    state: TestState
    result: TestResultLevel | None
    fixture_results: tuple[object, ...] = ()
    errors: tuple[str, ...] = ()
    history: tuple[TestState, ...] = (TestState.IDLE,)
    authorized: bool = False
