"""Read-only preview of the existing JoLight test profile format, never authorization."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .setup_model import SetupDocument, _unique_pairs, _reject_constant
from .test_models import (
    CameraRequirements, FixtureSelection, OutputRequirements,
    SafetyRequirements, TestProfile, TestSelection,
)

SCHEMA = "jolight.test-profile/v1"
_CAMERA_ROLES = {"calcam", "kicam_left", "kicam_right"}


def _require_dict(value, name, keys, required=()):
    if not isinstance(value, dict) or set(value) - set(keys) or not set(required) <= set(value):
        raise ValueError(f"{name} must be an object with known fields")
    return value


def _text(value, name):
    if (not isinstance(value, str) or not value or value.strip() != value
            or len(value) > 160 or not value.isprintable()):
        raise ValueError(f"{name} must be nonempty text")
    return value


def _boolean(value, name):
    if type(value) is not bool:
        raise ValueError(f"{name} must be boolean")
    return value


def _integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer in the supported range")
    return value


def _strings(value, name):
    if not isinstance(value, list) or len(value) > 32:
        raise ValueError(f"{name} must be a bounded list")
    values = tuple(_text(v, name) for v in value)
    if len(set(values)) != len(values):
        raise ValueError(f"{name} contains duplicates")
    return values


def parse_test_profile(raw: dict) -> TestProfile:
    keys = ("schema", "profile_id", "version", "fixtures", "cameras", "output", "safety", "power", "tests")
    _require_dict(raw, "test profile", keys, keys[:-1])
    if raw["schema"] != SCHEMA:
        raise ValueError("unsupported schema")
    profile_id = _text(raw["profile_id"], "profile_id")
    version = _integer(raw["version"], "version", 1, 1)
    fixtures_raw = _require_dict(raw["fixtures"], "fixtures", ("include", "exclude_profiles"))
    include = fixtures_raw.get("include", "all")
    if include != "all":
        raise ValueError("fixtures.include must be 'all' in v1")
    excluded = _strings(fixtures_raw.get("exclude_profiles", []), "exclude_profiles")

    cameras_raw = _require_dict(raw["cameras"], "cameras",
                                ("required_roles", "allow_degraded"), ("required_roles",))
    roles = _strings(cameras_raw["required_roles"], "required_roles")
    if not roles or any(role not in _CAMERA_ROLES for role in roles):
        raise ValueError("cameras.required_roles contains an unsupported role")

    output_raw = _require_dict(raw["output"], "output",
                               ("backend", "universe", "require_central_output"), ("backend",))
    output_backend = output_raw["backend"]
    if output_backend != "configured":
        raise ValueError("output.backend must be 'configured' in v1")
    universe = _integer(output_raw.get("universe", 1), "output.universe", 1, 1)

    safety_raw = _require_dict(raw["safety"], "safety",
                               ("safe_dimmer_percent", "initial_pan_tilt_offset_deg"), ("safe_dimmer_percent",))
    safe_dimmer = _integer(safety_raw["safe_dimmer_percent"], "safe_dimmer_percent", 0, 10)
    pan_tilt_offset = _integer(safety_raw.get("initial_pan_tilt_offset_deg", 0),
                               "initial_pan_tilt_offset_deg", -360, 360)

    power_raw = _require_dict(raw["power"], "power", ("backend",), ("backend",))
    power_backend = power_raw["backend"]
    if power_backend != "none":
        raise ValueError("power backend must be 'none' in v1")
    tests_raw = _require_dict(raw.get("tests", {}), "tests", TestSelection.__dataclass_fields__)
    selection = TestSelection(**{
        field: _boolean(tests_raw.get(field, True), field)
        for field in TestSelection.__dataclass_fields__
    })
    return TestProfile(
        schema=SCHEMA, profile_id=profile_id, version=version,
        fixtures=FixtureSelection(include, excluded),
        cameras=CameraRequirements(roles, _boolean(cameras_raw.get("allow_degraded", False), "allow_degraded")),
        output=OutputRequirements(output_backend, universe,
                                  _boolean(output_raw.get("require_central_output", True), "require_central_output")),
        safety=SafetyRequirements(safe_dimmer, pan_tilt_offset),
        power_backend=power_backend, tests=selection,
    )


def _read_json(path, limit):
    # Explicit trusted local JSON only. No configuration discovery.
    with Path(path).open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("input too large")
    return json.loads(data, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)


def load_test_profile(path: str | Path) -> TestProfile:
    return parse_test_profile(_read_json(path, 64 * 1024))


def preview(profile: TestProfile, document: SetupDocument) -> dict:
    """Describe requested checks; all hardware verification is outside this module."""
    report = document.report()
    excluded_profiles = set(profile.fixtures.exclude_profiles)
    if excluded_profiles - {p["key"] for p in report["profiles"]}:
        raise ValueError("unknown excluded bundled profile")
    # Original resolve_profile_fixtures: enabled fixtures except excluded profiles.
    # SetupDocument already validates the entire detached patch, including overlaps.
    selected = []
    excluded = []
    for row in report["fixtures"]:
        if not row["enabled"]:
            excluded.append({"name": row["name"], "reason": "disabled"})
        elif row["profile"] in excluded_profiles:
            excluded.append({"name": row["name"], "reason": "excluded_profile"})
        else:
            selected.append(row)
    tests = [field for field in TestSelection.__dataclass_fields__
             if getattr(profile.tests, field)]
    issues = []
    if not selected:
        issues.append("PATCH_SELECTION_EMPTY")
    if not tests:
        issues.append("TEST_SELECTION_EMPTY")
    if any(row["kind"] == "haze" for row in selected):
        issues.append("HAZER_REQUIRES_MANUAL_REVIEW")
    if not profile.output.require_central_output:
        issues.append("CENTRAL_OUTPUT_NOT_REQUESTED")
    if profile.cameras.allow_degraded:
        issues.append("DEGRADED_CAMERA_MODE_REQUESTED")
    return {
        "schema": "jolight-test-profile-preview/v1",
        "profile_id": profile.profile_id, "version": profile.version,
        "requested_fixture_names": [row["name"] for row in selected],
        "excluded": excluded,
        "requested_tests": tests,
        "required_camera_roles": list(profile.cameras.required_roles),
        "allow_degraded_requested": profile.cameras.allow_degraded,
        "output_backend_declared": profile.output.backend,
        "universe": profile.output.universe,
        "central_output_required": profile.output.require_central_output,
        "declared_dimmer_percent": profile.safety.safe_dimmer_percent,
        "declared_pan_tilt_offset_deg": profile.safety.initial_pan_tilt_offset_deg,
        "power_backend_declared": profile.power_backend,
        "missing_selected_poses": [row["name"] for row in selected if row["pose"] is None],
        "issues": issues,
        "inspection_only": True, "execution_authorized": False, "physical_setup_verified": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("setup", type=Path)
    args = parser.parse_args(argv)
    try:
        profile = load_test_profile(args.profile)
        raw = _read_json(args.setup, 1024 * 1024)
        if (not isinstance(raw, dict) or set(raw) - {"patch", "room", "suggest_profile"}
                or not {"patch", "room"} <= set(raw)):
            raise ValueError("expected setup snapshot with patch and room")
        document = SetupDocument(raw["patch"], raw["room"])
        print(json.dumps(preview(profile, document), indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    except (OSError, ValueError, UnicodeError, RecursionError):
        print("Invalid or unavailable test-profile preview input.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

def resolve_profile_fixtures(profile: TestProfile, patches):
    """Select enabled fixtures in the already parsed profile, without hardware."""
    excluded=set(profile.fixtures.exclude_profiles)
    return tuple(p for p in patches if p.enabled and p.profile not in excluded)

def validate_profile_against_patch(profile: TestProfile, patches) -> tuple[str, ...]:
    """Original selected-fixture checks using the current shared profile library."""
    from .fixtures import PROFILES, validate_patch
    patches=tuple(patches)
    selected=resolve_profile_fixtures(profile,patches)
    errors=[]
    if not selected:
        errors.append("PATCH_SELECTION_EMPTY")
    try:
        validate_patch(patches)
    except ValueError:
        errors.append("PATCH_INVALID")
    if len({p.stable_instance_id for p in selected})!=len(selected) or len({p.name for p in selected})!=len(selected):
        errors.append("PATCH_DUPLICATE_FIXTURE")
    for patch in selected:
        if patch.universe!=profile.output.universe:
            errors.append("PATCH_UNIVERSE_MISMATCH")
        profile_def=PROFILES.get(patch.profile)
        if profile_def is not None and ({"haze","fan"} & set(profile_def.capabilities)
                or any(str(ch.kind).lower() in {"haze","fan"} for ch in getattr(profile_def,"mapping",()))):
            errors.append("HAZER_REQUIRES_MANUAL_REVIEW")
    return tuple(dict.fromkeys(errors))
