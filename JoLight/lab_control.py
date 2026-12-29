from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from .support_bundle import sanitize_for_support
from .test_models import TestProfile
from .test_profiles import resolve_profile_fixtures
from .test_reporting import (TestReportStore, REPORT_SCHEMA as STORE_REPORT_SCHEMA,
                             report_member, read_report_bytes, decode_report_json, safe_identifier)


LAB_CONTRACT_SCHEMA = "jolight.lab-control/v1"
RUN_CONFIG_SCHEMA = "jolight.lab-run-config/v1"
REPORT_SCHEMA = "jolight.lab-report/v1"
COMPARE_SCHEMA = "jolight.lab-compare/v1"

_TERMINAL_STATES = {"complete", "blocked", "failed_safe", "recovery_required", "aborted"}
_VOLATILE_KEYS = {
    "run_id", "session_id", "observation_id", "evidence_id",
    "created_at", "updated_at", "captured_at", "started_at", "ended_at",
    "request_time", "receive_time", "timestamp", "timestamps",
}
_RUN_ID_PATTERN = re.compile(r"\b(?:test|repeat)-[0-9a-f]{32}\b", re.IGNORECASE)
_UUID_PATTERN = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
_PROVENANCE_ID_KEYS = {
    "research_source_ids", "source_ids", "source_reference",
    "sample_id", "observation_ids",
}
_HEX_ID_PATTERN = re.compile(r"\b[0-9a-f]{32}\b", re.IGNORECASE)


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"),allow_nan=False)


def configuration_digest(configuration: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(dict(configuration)).encode("utf-8")).hexdigest()


def normalized_run_configuration(profile: TestProfile, patches: Sequence[Any], *,
                                 dry_run: bool = True) -> dict[str, Any]:
    selected = resolve_profile_fixtures(profile, patches)
    tests = {
        name: bool(getattr(profile.tests, name))
        for name in profile.tests.__dataclass_fields__
    }
    return {
        "schema": LAB_CONTRACT_SCHEMA,
        "mode": "dry-run" if dry_run else "real",
        "profile": {
            "profile_id": profile.profile_id,
            "version": profile.version,
            "fixtures": {
                "include": profile.fixtures.include,
                "exclude_profiles": list(profile.fixtures.exclude_profiles),
            },
            "cameras": {
                "required_roles": list(profile.cameras.required_roles),
                "allow_degraded": bool(profile.cameras.allow_degraded),
            },
            "output": {
                "backend": profile.output.backend,
                "universe": profile.output.universe,
                "require_central_output": bool(profile.output.require_central_output),
            },
            "safety": {
                "safe_dimmer_percent": profile.safety.safe_dimmer_percent,
                "initial_pan_tilt_offset_deg": profile.safety.initial_pan_tilt_offset_deg,
            },
            "power_backend": profile.power_backend,
            "tests": tests,
        },
        "patch_snapshot": [
            {
                "fixture_id": patch.stable_instance_id,
                "name": patch.name,
                "profile": patch.profile,
                "universe": patch.universe,
                "address": patch.address,
                "enabled": bool(patch.enabled),
                "invert_pan": patch.invert_pan,
                "invert_tilt": patch.invert_tilt,
                "home_pan": patch.home_pan,
                "home_tilt": patch.home_tilt,
                "side": patch.side,
                "zone": patch.zone,
                "roles": list(patch.roles),
            }
            for patch in selected
        ],
    }


def build_run_config(profile: TestProfile, patches: Sequence[Any], *, run_id: str,
                     repeat_group_id: str | None, repeat_index: int,
                     repeat_count: int, dry_run: bool = True) -> dict[str, Any]:
    configuration = normalized_run_configuration(profile, patches, dry_run=dry_run)
    return {
        "schema": RUN_CONFIG_SCHEMA,
        "run_id": run_id,
        "configuration_digest": configuration_digest(configuration),
        "configuration": configuration,
        "repeat": {
            "group_id": repeat_group_id,
            "index": int(repeat_index),
            "count": int(repeat_count),
        },
    }


def _decode_member(raw: bytes, name: str) -> Any:
    try:
        return decode_report_json(raw)
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"ARTIFACT_INVALID_JSON:{name}") from exc


def _read_required_json(path: Path, *, label: str | None = None) -> Any:
    if path.is_symlink():
        raise ValueError("ARTIFACT_LINK_NOT_ALLOWED")
    return _decode_member(read_report_bytes(path),label or path.name)


def _stable_provenance_string(value: str, key_hint: str | None) -> str:
    if key_hint not in _PROVENANCE_ID_KEYS:
        return value
    stable = _RUN_ID_PATTERN.sub("<run-id>", value)
    stable = _UUID_PATTERN.sub("<uuid>", stable)
    return _HEX_ID_PATTERN.sub("<id>", stable)


def _stable_semantics(value: Any, *, key_hint: str | None = None) -> Any:
    if isinstance(value, Mapping):
        result = {}
        for raw_key, raw_value in value.items():
            key = str(raw_key)
            lowered = key.lower()
            if (
                lowered in _VOLATILE_KEYS
                or lowered.endswith("_run_id")
                or lowered.endswith("_session_id")
                or lowered.endswith("_observation_id")
                or lowered.endswith("_timestamp")
                or lowered.endswith("_at")
            ):
                continue
            result[key] = _stable_semantics(raw_value, key_hint=lowered)
        return result
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_stable_semantics(item, key_hint=key_hint) for item in value]
    if isinstance(value, str):
        return _stable_provenance_string(value, key_hint)
    return value


def _semantic_digest(payload: Any) -> str:
    stable = _stable_semantics(payload)
    return hashlib.sha256(_canonical_json(stable).encode("utf-8")).hexdigest()


def _session_folder(store: TestReportStore, run_id: str) -> Path:
    return store._session_dir(run_id)


def _validated_manifest(folder: Path, manifest: Mapping[str, Any],
                        *, required: Sequence[str]) -> dict[str, bytes]:
    files=manifest.get("files")
    if not isinstance(files,Mapping):
        raise ValueError("ARTIFACT_INVALID_SHAPE:manifest.json")
    for name in required:
        if name not in files:
            raise ValueError(f"ARTIFACT_NOT_MANIFESTED:{name}")
    if len(files)>2048:
        raise ValueError("ARTIFACT_COUNT_LIMIT")
    snapshot={}
    total=0
    for name,expected in files.items():
        if not isinstance(name,str) or name=="manifest.json":
            raise ValueError("ARTIFACT_NAME_INVALID")
        if not isinstance(expected,str) or not re.fullmatch(r"[a-f0-9]{64}",expected):
            raise ValueError(f"ARTIFACT_NOT_MANIFESTED:{name}")
        path=report_member(folder,name)
        raw=read_report_bytes(path)
        total+=len(raw)
        if total>256*1024*1024:
            raise ValueError("ARTIFACT_TOTAL_LIMIT")
        if hashlib.sha256(raw).hexdigest()!=expected:
            raise ValueError(f"ARTIFACT_DIGEST_MISMATCH:{name}")
        snapshot[name]=raw
    return snapshot


def _validated_finalized_session(
        store: TestReportStore, run_id: str) -> tuple[dict[str, Any], Path, dict[str, Any],dict[str,bytes]]:
    folder=_session_folder(store,run_id)
    initial=_read_required_json(report_member(folder,"session.json"),label="session.json")
    if not isinstance(initial,Mapping):
        raise ValueError("ARTIFACT_INVALID_SHAPE:session.json")
    if initial.get("state") not in _TERMINAL_STATES:
        raise ValueError("REPORT_NOT_FINALIZED")
    raw_manifest=read_report_bytes(report_member(folder,"manifest.json"))
    manifest=_decode_member(raw_manifest,"manifest.json")
    if (not isinstance(manifest,Mapping) or manifest.get("schema")!=STORE_REPORT_SCHEMA
            or manifest.get("session_id")!=run_id or not isinstance(manifest.get("files"),Mapping)):
        raise ValueError("ARTIFACT_INVALID_SHAPE:manifest.json")
    members=_validated_manifest(folder,manifest,required=("session.json","run-config.json"))
    session=_decode_member(members["session.json"],"session.json")
    if (not isinstance(session,Mapping) or session.get("session_id")!=run_id
            or session.get("state") not in _TERMINAL_STATES):
        raise ValueError("REPORT_NOT_FINALIZED")
    members["manifest.json"]=raw_manifest
    return dict(session),folder,dict(manifest),members


def _verified_run_config(members: Mapping[str,bytes], run_id: str) -> dict[str, Any]:
    payload=_decode_member(members["run-config.json"],"run-config.json")
    if (not isinstance(payload,Mapping) or payload.get("schema")!=RUN_CONFIG_SCHEMA
            or payload.get("run_id")!=run_id or not isinstance(payload.get("configuration"),Mapping)):
        raise ValueError("ARTIFACT_INVALID_SHAPE:run-config.json")
    if payload.get("configuration_digest")!=configuration_digest(payload["configuration"]):
        raise ValueError("RUN_CONFIGURATION_DIGEST_MISMATCH")
    return dict(payload)


def report_session(store: TestReportStore, run_id: str) -> dict[str, Any]:
    session, folder, manifest, members = _validated_finalized_session(store, run_id)
    run_config = _verified_run_config(members,run_id)

    artifacts = [{"path": name,"size":len(raw),"sha256":hashlib.sha256(raw).hexdigest()}
                 for name,raw in sorted(members.items())]

    devices = []
    for item in session.get("cameras", ()):
        if not isinstance(item, Mapping):
            continue
        details = item.get("details") if isinstance(item.get("details"), Mapping) else {}
        devices.append({
            "role": item.get("role"),
            "state": item.get("state"),
            "ready": bool(item.get("ready")),
            "device_id": details.get("device_id"),
        })

    return {
        "schema": REPORT_SCHEMA,
        "run_id": run_id,
        "profile_id": session.get("profile_id"),
        "profile_version": session.get("profile_version"),
        "started_at": session.get("started_at"),
        "ended_at": session.get("ended_at"),
        "state": session.get("state"),
        "result": session.get("result"),
        "errors": list(session.get("errors", ())),
        "build": session.get("build") or {},
        "devices": devices,
        "artifact_root": str(folder),
        "artifacts": artifacts,
        "manifest": manifest,
        "run_config": dict(run_config),
    }


def _fixture_rows(members: Mapping[str,bytes]) -> list[dict[str, Any]]:
    payload = _decode_member(members["fixtures.json"],"fixtures.json")
    if not isinstance(payload, Mapping):
        raise ValueError("ARTIFACT_INVALID_SHAPE:fixtures.json")
    rows = payload.get("fixtures", ())
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes, bytearray)):
        raise ValueError("ARTIFACT_INVALID_SHAPE:fixtures.json")
    return [dict(row) for row in rows if isinstance(row, Mapping)]


def _observation_semantics(rows: Sequence[Mapping[str, Any]], *, reference: bool) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    semantic_keys = (
        "result_state", "health_state", "recovered", "error", "errors",
        "status", "quality_state", "reason_codes",
    )
    for row in rows:
        fixture_id = str(row.get("fixture_id") or "")
        observations = row.get("observations", ())
        if not isinstance(observations, Sequence) or isinstance(observations, (str, bytes)):
            continue
        for observation in observations:
            if not isinstance(observation, Mapping):
                continue
            measurement_id = str(observation.get("measurement_id") or "")
            if ("reference" in measurement_id.lower()) != reference:
                continue
            item = {
                "fixture_id": fixture_id,
                "measurement_id": measurement_id,
                "camera_role": observation.get("camera_role"),
                "source_type": observation.get("source_type"),
                "camera_device_id": observation.get("camera_device_id"),
            }
            for key in semantic_keys:
                if key in observation:
                    item[key] = _stable_semantics(observation.get(key))
            selected.append(item)
    return sorted(
        selected,
        key=lambda item: (
            str(item.get("fixture_id") or ""),
            str(item.get("measurement_id") or ""),
            str(item.get("camera_role") or ""),
            str(item.get("source_type") or ""),
            str(item.get("camera_device_id") or ""),
        ),
    )


def _learning_snapshot(members: Mapping[str,bytes], *, enabled: bool) -> dict[str, Any]:
    if not enabled:
        return {"enabled": False, "present": False}
    payload = _decode_member(members["learning.json"],"learning.json")
    if not isinstance(payload, Mapping):
        raise ValueError("ARTIFACT_INVALID_SHAPE:learning.json")
    rows = payload.get("fixtures", ())
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes, bytearray)):
        raise ValueError("ARTIFACT_INVALID_SHAPE:learning.json")
    result = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        result.append({
            key: _stable_semantics(row.get(key))
            for key in (
                "fixture_id", "profile", "state", "status",
                "planned_probes", "executed_probes", "simulation_output",
            )
            if key in row
        })
    summary = {
        key: _stable_semantics(payload.get(key))
        for key in ("status", "runner", "state", "result", "errors")
        if key in payload
    }
    summary["enabled"] = True
    summary["present"] = True
    summary["fixtures"] = sorted(result, key=lambda item: str(item.get("fixture_id") or ""))
    return summary


def _group_snapshot(members: Mapping[str,bytes], *, enabled: bool) -> dict[str, Any]:
    if not enabled:
        return {"enabled": False, "present": False}
    payload = _decode_member(members["groups.json"],"groups.json")
    if not isinstance(payload, Mapping):
        raise ValueError("ARTIFACT_INVALID_SHAPE:groups.json")
    return {"enabled": True, "present": True, "result": _stable_semantics(payload)}


def _knowledge_publication(members: Mapping[str,bytes]) -> list[dict[str, str]]:
    return [{"path":name,"semantic_sha256":_semantic_digest(_decode_member(raw,name))}
            for name,raw in sorted(members.items()) if name.startswith("learning-artifacts/")]


def _numeric_metrics(rows: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    values: dict[str, float] = {}
    for row in rows:
        fixture_id = str(row.get("fixture_id") or "unknown")
        confidence = row.get("confidence")
        if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
            number = float(confidence)
            if math.isfinite(number):
                values[f"fixture:{fixture_id}:confidence"] = number
        observations = row.get("observations", ())
        if not isinstance(observations, Sequence) or isinstance(observations, (str, bytes)):
            continue
        for observation in observations:
            if not isinstance(observation, Mapping):
                continue
            measurement = str(observation.get("measurement_id") or "unknown")
            role = str(observation.get("camera_role") or observation.get("source_type") or "unknown")
            features = observation.get("features")
            if not isinstance(features, Mapping):
                continue
            for name, raw in features.items():
                if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                    continue
                number = float(raw)
                if math.isfinite(number):
                    values[f"observation:{fixture_id}:{measurement}:{role}:{name}"] = number
    return values


def _normalized_build_identity(session: Mapping[str, Any]) -> dict[str, Any]:
    """Bind semantic comparisons to the exact implementation that produced each run."""
    raw=session.get("build")
    build=raw if isinstance(raw,Mapping) else {}
    raw_version=build.get("version")
    raw_commit=build.get("commit_sha")
    raw_dirty=build.get("dirty")
    version=raw_version.strip() if isinstance(raw_version,str) and raw_version.strip() else None
    commit_sha=(raw_commit.strip().lower() if isinstance(raw_commit,str)
                and re.fullmatch(r"[0-9a-fA-F]{40}",raw_commit.strip())
                and bool(raw_commit.strip().strip("0")) else None)
    dirty=raw_dirty if isinstance(raw_dirty,bool) else None
    if session.get("state")=="complete" and (version is None or commit_sha is None or dirty is not False):
        raise ValueError("BUILD_IDENTITY_UNVERIFIABLE")
    return {"version":version,"commit_sha":commit_sha,"dirty":dirty}


def repeatability_snapshot(store: TestReportStore, run_id: str) -> dict[str, Any]:
    session, folder, manifest, members = _validated_finalized_session(store, run_id)
    run_config = _verified_run_config(members,run_id)

    configuration = run_config.get("configuration")
    if not isinstance(configuration, Mapping):
        raise ValueError("ARTIFACT_INVALID_SHAPE:run-config.json")
    recorded_digest = str(run_config.get("configuration_digest") or "")
    if not recorded_digest or configuration_digest(configuration) != recorded_digest:
        raise ValueError("RUN_CONFIGURATION_DIGEST_MISMATCH")

    profile_cfg = configuration.get("profile")
    tests = profile_cfg.get("tests", {}) if isinstance(profile_cfg, Mapping) else {}
    groups_enabled = bool(tests.get("groups", False)) if isinstance(tests, Mapping) else False
    learning_enabled = bool(tests.get("autonomous_learning", False)) if isinstance(tests, Mapping) else False
    files = manifest.get("files", {})
    fixtures_present = "fixtures.json" in files
    groups_present = "groups.json" in files
    learning_present = "learning.json" in files

    if session.get("state") == "complete":
        required = ["fixtures.json"]
        if groups_enabled:
            required.append("groups.json")
        if learning_enabled:
            required.append("learning.json")
        for name in required:
            if name not in members:
                raise ValueError(f"ARTIFACT_NOT_MANIFESTED:{name}")

    rows = _fixture_rows(members) if fixtures_present else []
    fixture_status = []
    for row in rows:
        fixture_status.append({
            "fixture_id": row.get("fixture_id"),
            "status": row.get("status"),
            "patch_status": row.get("patch_status"),
            "probe_count": row.get("probe_count"),
            "retry_count": row.get("retry_count"),
            "errors": list(row.get("errors", ())),
            "contributor_roles": list(row.get("contributor_roles", ())),
        })
    fixture_status.sort(key=lambda item: str(item.get("fixture_id") or ""))
    numeric = _numeric_metrics(rows)
    categorical = {
        "configuration_digest": recorded_digest,
        "build": _normalized_build_identity(session),
        "state": session.get("state"),
        "result": session.get("result"),
        "errors": list(session.get("errors", ())),
        "history": list(session.get("history", ())),
        "artifact_presence": {
            "fixtures": fixtures_present,
            "groups": groups_present,
            "learning": learning_present,
        },
        "fixtures": fixture_status,
        "reference_selection": _observation_semantics(rows,reference=True),
        "sample_observations": _observation_semantics(rows,reference=False),
        "groups": (
            _group_snapshot(members, enabled=True)
            if groups_present else {"enabled": groups_enabled, "present": False}
        ),
        "learning": (
            _learning_snapshot(members, enabled=True)
            if learning_present else {"enabled": learning_enabled, "present": False}
        ),
        "knowledge_publication": _knowledge_publication(members),
        "numeric_presence": sorted(numeric),
    }
    return {
        "run_id": run_id,
        "categorical": categorical,
        "numeric": numeric,
    }


_MISSING = "<missing>"


def _diff_values(path: str, baseline: Any, current: Any, *, baseline_run_id: str,
                 run_id: str, result: list[dict[str, Any]]) -> None:
    if isinstance(baseline, Mapping) and isinstance(current, Mapping):
        for key in sorted(set(baseline) | set(current)):
            child = f"{path}.{key}" if path else str(key)
            if key not in baseline or key not in current:
                result.append({"field":child,"baseline_run_id":baseline_run_id,"run_id":run_id,
                               "baseline":baseline.get(key,_MISSING),"value":current.get(key,_MISSING),
                               "baseline_present":key in baseline,"value_present":key in current})
            else:
                _diff_values(child,baseline[key],current[key],
                             baseline_run_id=baseline_run_id,run_id=run_id,result=result)
        return
    if isinstance(baseline, list) and isinstance(current, list):
        if len(baseline) != len(current):
            result.append({
                "field": f"{path}.length", "baseline_run_id": baseline_run_id,
                "run_id": run_id, "baseline": len(baseline), "value": len(current),
            })
        for index, (left, right) in enumerate(zip(baseline, current)):
            _diff_values(
                f"{path}[{index}]", left, right,
                baseline_run_id=baseline_run_id, run_id=run_id, result=result,
            )
        return
    if baseline != current:
        result.append({
            "field": path, "baseline_run_id": baseline_run_id, "run_id": run_id,
            "baseline": baseline, "value": current,
        })


def compare_sessions(store: TestReportStore, run_ids: Sequence[str]) -> dict[str, Any]:
    ids = [str(value) for value in run_ids]
    if len(ids) < 2 or len(ids)!=len(set(ids)):
        raise ValueError("compare requires at least two distinct run IDs")
    snapshots = [repeatability_snapshot(store, run_id) for run_id in ids]
    baseline = snapshots[0]
    differences: list[dict[str, Any]] = []
    for current in snapshots[1:]:
        _diff_values(
            "", baseline["categorical"], current["categorical"],
            baseline_run_id=baseline["run_id"], run_id=current["run_id"],
            result=differences,
        )

    numeric_spread: dict[str, Any] = {}
    numeric_keys = sorted({
        key for snapshot in snapshots for key in snapshot["numeric"]
    })
    for key in numeric_keys:
        by_run = {
            snapshot["run_id"]: snapshot["numeric"][key]
            for snapshot in snapshots if key in snapshot["numeric"]
        }
        numbers = list(by_run.values())
        missing_runs = [run_id for run_id in ids if run_id not in by_run]
        numeric_spread[key] = {
            "values": by_run,
            "missing_runs": missing_runs,
            "min": min(numbers) if numbers else None,
            "max": max(numbers) if numbers else None,
            "spread": (max(numbers) - min(numbers)) if numbers else None,
            "semantic_failure": bool(missing_runs),
        }

    return {
        "schema": COMPARE_SCHEMA,
        "comparison_id": f"compare-{uuid.uuid4().hex}",
        "baseline_run_id": baseline["run_id"],
        "run_ids": ids,
        "consistent": not differences,
        "differences": differences,
        "numeric_spread": numeric_spread,
    }


def write_comparison_artifact(root: Path | str, payload: Mapping[str, Any]) -> Path:
    comparison_id = str(payload.get("comparison_id") or f"compare-{uuid.uuid4().hex}")
    safe_identifier(comparison_id)
    root=Path(root)
    folder = root / "_comparisons"
    if root.is_symlink() or folder.is_symlink():
        raise ValueError("invalid comparison folder")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{comparison_id}.json"
    clean = sanitize_for_support(dict(payload))
    text = json.dumps(clean, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=".jolight-compare-", dir=folder, text=True)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp_path, path)
    finally:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
    return path
