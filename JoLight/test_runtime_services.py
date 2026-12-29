from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from .engine import LightingEngine
from .outputs import NullOutput
from .test_services import ServiceHealth
from .test_models import BuildIdentity, TestProfile
from .test_profiles import validate_profile_against_patch




class CameraTestService(Protocol):
    def connect(self): ...
    def status(self): ...
    def capture(self, *, measurement_id: str, session_id: str): ...
    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class TestRuntimeServices:
    engine: LightingEngine
    cameras: CameraTestService
    power_switch: Any | None
    power_channel_id: str | None
    output_backend_name: str
    build_identity: BuildIdentity


def static_preflight(services: TestRuntimeServices, profile: TestProfile) -> tuple[ServiceHealth, ...]:
    patch_errors = validate_profile_against_patch(profile, services.engine.patches)
    commit = services.build_identity.commit_sha.strip().lower()
    build_ready = (len(commit)==40 and all(c in "0123456789abcdef" for c in commit)
                   and bool(commit.strip("0")) and bool(services.build_identity.version)
                   and services.build_identity.dirty is False)
    route_ready = type(services.engine.sender) is NullOutput and services.output_backend_name=="null"
    power_ready = profile.power_backend == "none"
    return (
        ServiceHealth("build", "BUILD_KNOWN" if build_ready else "BUILD_UNKNOWN", build_ready,
                      {"commit_sha": services.build_identity.commit_sha, "version": services.build_identity.version}),
        ServiceHealth("profile", "PROFILE_VALID" if not patch_errors else "PROFILE_INVALID",
                      not patch_errors, {"errors": patch_errors}),
        ServiceHealth("output_route", "OUTPUT_ROUTE_CONFIGURED" if route_ready else "OUTPUT_ROUTE_MISSING",
                      route_ready, {"backend": services.output_backend_name}),
        ServiceHealth("power", "POWER_DISABLED" if power_ready else "POWER_UNSUPPORTED",
                      power_ready, {"backend": profile.power_backend}),
    )



def unverified_real_hardware_gates() -> tuple[ServiceHealth, ...]:
    """Static-only blockers; this function never authorizes or probes hardware.

    Real authority must come from a future reviewed, local, session-bound
    Safety/Hardware Authorization provider. Environment flags, a populated
    simulation profile, and the presence of a power meter are not evidence.
    """
    return (
        ServiceHealth(
            "build_identity", "REAL_BUILD_IDENTITY_UNVERIFIED", False,
            {"verification": "not_performed", "required": "exact deployed source commit and dirty state"},
        ),
        ServiceHealth(
            "local_authorization", "REAL_HARDWARE_AUTH_REQUIRED", False,
            {"verification": "not_performed", "provider": "not_integrated"},
        ),
        ServiceHealth(
            "dmx_bridge", "REAL_DMX_BRIDGE_UNVERIFIED", False,
            {"verification": "not_performed", "required": "bounded DMX output and BLACKOUT"},
        ),
        ServiceHealth(
            "camera_identity", "REAL_CAMERA_IDENTITY_UNVERIFIED", False,
            {"verification": "not_performed", "required": "calibrated live camera identities"},
        ),
        ServiceHealth(
            "power_lifecycle", "REAL_POWER_CONTROL_DISABLED", False,
            {"verification": "not_performed", "required": "reviewed switch + safe-dark + readback"},
        ),
        ServiceHealth(
            "movement_clearance", "REAL_MOVEMENT_CLEARANCE_UNVERIFIED", False,
            {"verification": "not_performed", "required": "local mechanical clearance"},
        ),
    )


def runtime_readiness(services: TestRuntimeServices, profile: TestProfile) -> tuple[ServiceHealth, ...]:
    if type(services.engine.sender) is not NullOutput:
        raise PermissionError("Public lab runtime requires NullOutput")
    status = services.cameras.connect()
    if not isinstance(status, Mapping):
        status = services.cameras.status()
    result: list[ServiceHealth] = []
    for role in profile.cameras.required_roles:
        detail = status.get(role, {}) if isinstance(status, Mapping) else {}
        connected = detail.get("connected") is True if isinstance(detail, Mapping) else False
        result.append(ServiceHealth(
            f"camera:{role}", "CAMERA_READY" if connected else "CAMERA_MISSING",
            connected, dict(detail) if isinstance(detail, Mapping) else {},
        ))
    output_ready = (not profile.output.require_central_output
                    or bool(services.engine.state.output_enabled))
    result.append(ServiceHealth(
        "central_output", "OUTPUT_ARMED" if output_ready else "OUTPUT_DISABLED",
        output_ready, {"required": profile.output.require_central_output},
    ))
    result.append(ServiceHealth(
        "power", "POWER_NOT_REQUIRED" if profile.power_backend == "none" else "POWER_UNSUPPORTED",
        profile.power_backend == "none", {"backend": profile.power_backend},
    ))
    return tuple(result)
