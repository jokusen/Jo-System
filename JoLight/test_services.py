"""JoLight test service preflight from explicitly copied status, never live control."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys
from typing import Any, Mapping

from .setup_model import SetupDocument
from .test_profiles import load_test_profile, preview, _read_json
from .test_models import TestProfile


@dataclass(frozen=True, slots=True)
class ServiceHealth:
    name: str
    state: str
    ready: bool
    details: Mapping[str, Any]


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 160 and value.isprintable()


def static_preflight(profile: TestProfile, document: SetupDocument,
                     status: Mapping[str, Any]) -> tuple[ServiceHealth, ...]:
    """Original build/profile/route/power checks without a service connection."""
    build = status.get("build")
    if not isinstance(build, Mapping):
        build = {}
    commit = build.get("commit_sha")
    known = (_text(build.get("version")) and isinstance(commit, str)
             and re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", commit) is not None
             and bool(commit.strip("0")))
    dirty = build.get("dirty")
    build_state = ("BUILD_UNKNOWN" if not known else
                   "BUILD_DIRTY" if dirty is True else
                   "BUILD_KNOWN" if dirty is False else "BUILD_STATUS_UNKNOWN")
    info = preview(profile, document)
    issues = info["issues"]
    errors = [v for v in issues if v not in {
        "CENTRAL_OUTPUT_NOT_REQUESTED", "DEGRADED_CAMERA_MODE_REQUESTED"}]
    route = _text(status.get("output_backend_name"))
    power_disabled = profile.power_backend == "none"
    return (
        ServiceHealth("build", build_state, build_state == "BUILD_KNOWN", {}),
        ServiceHealth("profile", "PROFILE_INVALID" if errors else "PROFILE_VALID",
                      not errors, {"issues": issues}),
        ServiceHealth("output_route", "OUTPUT_ROUTE_CONFIGURED" if route else "OUTPUT_ROUTE_MISSING",
                      route, {}),
        ServiceHealth("power", "POWER_DISABLED" if power_disabled else "POWER_UNSUPPORTED",
                      power_disabled, {}),
    )


def runtime_readiness(profile: TestProfile,
                      status: Mapping[str, Any]) -> tuple[ServiceHealth, ...]:
    """Only evaluate recorded connection/central-output fields.

    Missing, false and malformed fields have different meanings. Never
    connect cameras or infer live execution authority from this snapshot.
    """
    cameras = status.get("camera_status")
    rows = []
    for role in profile.cameras.required_roles:
        if "camera_status" not in status or (isinstance(cameras, Mapping) and role not in cameras):
            state = "CAMERA_STATUS_UNKNOWN"
        elif not isinstance(cameras, Mapping):
            state = "CAMERA_STATUS_INVALID"
        else:
            detail = cameras[role]
            if not isinstance(detail, Mapping):
                state = "CAMERA_STATUS_INVALID"
            elif "connected" not in detail:
                state = "CAMERA_STATUS_UNKNOWN"
            elif type(detail["connected"]) is not bool:
                state = "CAMERA_STATUS_INVALID"
            else:
                state = "CAMERA_READY" if detail["connected"] else "CAMERA_MISSING"
        rows.append(ServiceHealth(f"camera:{role}", state, state == "CAMERA_READY", {}))
    if not profile.output.require_central_output:
        output = "OUTPUT_NOT_REQUIRED"
    elif "output_enabled" not in status:
        output = "OUTPUT_STATUS_UNKNOWN"
    elif type(status["output_enabled"]) is not bool:
        output = "OUTPUT_STATUS_INVALID"
    else:
        output = "OUTPUT_ARMED" if status["output_enabled"] else "OUTPUT_DISABLED"
    rows.append(ServiceHealth("central_output", output,
                              output in {"OUTPUT_ARMED", "OUTPUT_NOT_REQUIRED"},
                              {"required": profile.output.require_central_output}))
    return tuple(rows)


def inspect_services(profile: TestProfile, document: SetupDocument,
                     status: Mapping[str, Any]) -> dict:
    if (not isinstance(status, Mapping) or set(status) - {
            "build", "output_backend_name", "camera_status", "output_enabled"}):
        raise ValueError("expected copied service fields")
    checks = static_preflight(profile, document, status) + runtime_readiness(profile, status)
    return {
        "schema": "jolight-test-service-snapshot/v1",
        "checks": [asdict(x) for x in checks],
        "snapshot_checks_ok": all(x.ready for x in checks),
        "inspection_only": True, "execution_authorized": False,
        "physical_setup_verified": False, "snapshot_freshness_verified": False,
    }


def _regular(path: Path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected an explicit regular local JSON file")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("setup", type=Path)
    parser.add_argument("status", type=Path)
    args = parser.parse_args(argv)
    try:
        for path in (args.profile, args.setup, args.status):
            _regular(path)
        profile = load_test_profile(args.profile)
        raw = _read_json(args.setup, 1024 * 1024)
        if (not isinstance(raw, dict) or set(raw) - {"patch", "room", "suggest_profile"}
                or not {"patch", "room"} <= set(raw)):
            raise ValueError("expected setup snapshot with patch and room")
        document = SetupDocument(raw["patch"], raw["room"])
        status = _read_json(args.status, 64 * 1024)
        report = inspect_services(profile, document, status)
        print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
        return 0 if report["snapshot_checks_ok"] else 1
    except (OSError, ValueError, UnicodeError, RecursionError):
        print("Invalid or unavailable copied service input.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
