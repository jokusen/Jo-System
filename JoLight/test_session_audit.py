"""Audit a copied JoLight V1 test session; never restore authority or run probes."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Mapping

from .test_models import FixtureResultStatus, TestResultLevel, TestState, TestProfile
from .test_profiles import load_test_profile, _read_json

_TERMINAL = {TestState.COMPLETE, TestState.BLOCKED, TestState.FAILED_SAFE,
             TestState.RECOVERY_REQUIRED, TestState.ABORTED}
# Original TestOrchestrator._aggregate_result warning statuses, plus a
# skipped fixture which cannot establish complete successful coverage.
_WARN = {FixtureResultStatus.WARN, FixtureResultStatus.PATCH_SUSPECT,
         FixtureResultStatus.ISOLATED, FixtureResultStatus.INCONCLUSIVE,
         FixtureResultStatus.SKIPPED}
_COMPLETE_STAGES = (
    "idle", "precheck", "wait_for_session_auth", "wait_for_devices", "camera_check",
    "dmx_check", "patch_verify", "fixture_sanity", "fixture_tests", "group_tests",
    "autonomous_learning", "safe_dark", "report", "complete"
)


def _identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable()


def _strings(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _timestamp(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("invalid test timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("test timestamp needs timezone")
    return parsed


def _stage_status(report):
    if not isinstance(report, Mapping) or not isinstance(report.get("status"), str):
        return "missing_or_invalid"
    value = report["status"].lower()
    if value in {"fail", "failed", "error"}:
        return "fail"
    if value in {"warn", "warning", "degraded"}:
        return "warn"
    if value in {"pass", "passed", "verified", "simulated", "not_run"}:
        return value
    return "unconfirmed"


def inspect_session(profile: TestProfile, session: Mapping, reports: Mapping) -> dict:
    if (not isinstance(session, Mapping) or session.get("schema") != "jolight.test-session/v1"
            or not _identifier(session.get("session_id")) or not isinstance(reports, Mapping)):
        raise ValueError("expected copied V1 test session and reports")
    state = TestState(session.get("state"))
    value = session.get("result")
    reported = None if value is None else TestResultLevel(value)
    issues = []
    if (session.get("profile_id") != profile.profile_id
            or type(session.get("profile_version")) is not int
            or session["profile_version"] != profile.version):
        issues.append("PROFILE_IDENTITY_MISMATCH")
    history = session.get("history")
    if not _strings(history) or not history:
        raise ValueError("invalid state history")
    parsed_history = [TestState(s) for s in history]
    if parsed_history[0] is not TestState.IDLE or parsed_history[-1] is not state:
        issues.append("STATE_HISTORY_MISMATCH")
    if any(s in _TERMINAL for s in parsed_history[:-1]):
        issues.append("TERMINAL_STATE_FOLLOWED_BY_OTHER_STATE")
    if state is TestState.COMPLETE and tuple(history) != _COMPLETE_STAGES:
        issues.append("COMPLETE_HISTORY_INCOMPLETE")
    authorized = session.get("authorized")
    if type(authorized) is not bool:
        issues.append("AUTHORIZATION_STATUS_INVALID")
    elif state in _TERMINAL and authorized:
        issues.append("TERMINAL_AUTHORIZATION_RECORDED")
    try:
        started = _timestamp(session.get("started_at"))
        ended = session.get("ended_at")
        if ended is not None and _timestamp(ended) < started:
            issues.append("TIME_ORDER_INVALID")
        if state in _TERMINAL and ended is None:
            issues.append("TERMINAL_END_TIME_MISSING")
    except (ValueError, OverflowError):
        issues.append("TIME_INVALID")
    errors = session.get("errors")
    if not _strings(errors):
        raise ValueError("invalid error list")
    if errors:
        issues.append("SESSION_ERRORS_RECORDED")
    er = reports.get("errors")
    if not isinstance(er, Mapping) or er.get("errors") != errors:
        issues.append("ERROR_REPORT_DISAGREES")

    patch = session.get("patch_snapshot")
    if not isinstance(patch, list) or len(patch) > 512:
        raise ValueError("invalid patch snapshot")
    expected = set()
    for row in patch:
        if not isinstance(row, Mapping) or not _identifier(row.get("fixture_id")) or row.get("enabled") is not True:
            raise ValueError("invalid selected fixture")
        if row["fixture_id"] in expected:
            raise ValueError("duplicate selected fixture")
        expected.add(row["fixture_id"])
    if not expected:
        issues.append("NO_SELECTED_FIXTURES")
    rows = reports.get("fixtures")
    rows = rows.get("fixtures") if isinstance(rows, Mapping) else None
    counts = Counter()
    seen = set()
    fixture_incomplete = False
    if not isinstance(rows, list) or len(rows) > 512:
        issues.append("FIXTURE_REPORT_MISSING_OR_INVALID")
        rows = []
        fixture_incomplete = True
    for row in rows:
        if not isinstance(row, Mapping) or not _identifier(row.get("fixture_id")):
            fixture_incomplete = True
            continue
        fixture = row["fixture_id"]
        if fixture not in expected or fixture in seen:
            fixture_incomplete = True
            continue
        try:
            status = FixtureResultStatus(row.get("status"))
        except (ValueError, TypeError):
            fixture_incomplete = True
            continue
        seen.add(fixture)
        counts[status] += 1
    if fixture_incomplete:
        issues.append("FIXTURE_RESULT_INVALID_OR_UNPAIRED")
    missing = len(expected - seen)
    if missing:
        issues.append("FIXTURE_RESULTS_INCOMPLETE")
    stage = {key: _stage_status(reports.get(key)) for key in ("groups","learning")}
    incomplete_stage = False
    for key, required in (("groups",profile.tests.groups),("learning",profile.tests.autonomous_learning)):
        if stage[key] == "missing_or_invalid" or (required and stage[key] in {"not_run","unconfirmed"}):
            issues.append(key.upper()+"_RESULT_UNCONFIRMED")
            incomplete_stage = True
        elif not required and stage[key] != "not_run":
            issues.append(key.upper()+"_UNEXPECTED_RESULT")
            incomplete_stage = True
    # Port original recorded-result aggregation, not the live state machine.
    # A recorded failure dominates incomplete coverage; a favorable result
    # requires all expected fixtures and requested stages to be accounted for.
    observed = None
    if counts[FixtureResultStatus.FAIL] or "fail" in stage.values():
        observed = "fail"
    elif expected and not missing and not fixture_incomplete and not incomplete_stage:
        observed = "warn" if any(counts[s] for s in _WARN) or "warn" in stage.values() else "pass"
    if state is not TestState.COMPLETE:
        issues.append("SESSION_NOT_COMPLETE")
    elif observed != value:
        issues.append("RESULT_DISAGREES")
    output = session.get("output")
    scope = session.get("scope_audit")
    backend = output.get("backend") if isinstance(output, Mapping) else None
    if (not isinstance(output, Mapping) or type(output.get("universe")) is not int
            or output["universe"] != profile.output.universe):
        issues.append("OUTPUT_UNIVERSE_MISMATCH")
    real = scope.get("allow_real_output") if isinstance(scope, Mapping) else None
    if backend == "null" and real is False:
        output_kind = "reported_simulation"
    elif backend != "null" and _identifier(backend) and real is True and "simulated" not in stage.values():
        output_kind = "reported_real_request"
    else:
        output_kind = "unconfirmed"
        issues.append("OUTPUT_KIND_UNCONFIRMED")
    return {
        "schema": "jolight-test-session-audit/v1",
        "state": state.value, "reported_result": reported.value if reported else None,
        "observed_level": observed, "fixture_count":len(expected), "missing_fixture_count":missing,
        "fixture_status_counts": {s.value:counts[s] for s in FixtureResultStatus},
        "stage_status":stage, "output_kind":output_kind, "error_count":len(errors),
        "issues":issues, "recorded_results_consistent":not issues,
        "physical_test_verified":False, "execution_authorized":False,
        "cross_file_session_binding_verified":False,
    }


def _local_json(path, limit, required=False):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("expected regular copied report file")
    if not path.exists():
        if required:
            raise ValueError("required report missing")
        return None
    return _read_json(path, limit)


def inspect_folder(profile, folder):
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("expected copied session directory")
    session = _local_json(folder/"session.json", 1024*1024, True)
    reports = {key:_local_json(folder/(key+".json"), 16*1024*1024)
               for key in ("fixtures","groups","learning","errors")}
    return inspect_session(profile, session, reports)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("session_folder", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.profile.is_symlink() or not args.profile.is_file():
            raise ValueError("expected regular test profile")
        result = inspect_folder(load_test_profile(args.profile), args.session_folder)
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0 if result["recorded_results_consistent"] else 1
    except (OSError, ValueError, UnicodeError, RecursionError, TypeError):
        print("Invalid or unavailable copied test session.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
