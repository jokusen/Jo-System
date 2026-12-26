"""Offline adaptation of JoPower's electrical repeatability summary ingest.

This validates copied summary data, not physical measurements. It never writes
fixture knowledge, activates a source, or controls a device.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import statistics
import sys

from .telemetry_record import PowerDomain, PowerSourceDescriptor, _sha256_bytes, _sha256_json

POWER_REPEATABILITY_ALGORITHM = "jolight.jopower.repeatability/v1"
MAX_SUMMARY_BYTES = 1024 * 1024
MAX_METADATA_BYTES = 64 * 1024
MAX_RUNS = 256
MAX_FIXTURES = 256
# Existing reports can round watts to two decimal places. This tolerance is
# only for claimed statistics; the actual span rule is evaluated independently.
REPORTED_W_TOLERANCE = 0.0051


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("nonfinite JSON value")


def _parse(raw, maximum):
    if not isinstance(raw, bytes) or len(raw) > maximum:
        raise ValueError("input too large or invalid")
    return json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)


def _label(value):
    if (not isinstance(value, str) or not value or value != value.strip()
            or len(value) > 160 or not value.isprintable()):
        raise ValueError("invalid label")
    return value


def _number(value, low=-1e6, high=1e6):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise ValueError("invalid number")
    return float(value)


def _check_reported(point, key, actual, low, high):
    claimed = _number(point.get(key), low, high)
    if not math.isclose(claimed, actual, abs_tol=REPORTED_W_TOLERANCE, rel_tol=0):
        raise ValueError("reported repeatability statistic differs from recomputed value")


def _point(point, run_count):
    if not isinstance(point, dict) or point.get("confirmed_repeatability") is not True:
        raise ValueError("repeatability not confirmed in summary")
    level = point.get("level_pct")
    if type(level) is not int or not 0 <= level <= 100:
        raise ValueError("invalid measurement level")
    values = point.get("values_w")
    if not isinstance(values, list) or len(values) != run_count:
        raise ValueError("one value per declared run required")
    values = [_number(v) for v in values]
    mean = statistics.fmean(values)
    span = max(values) - min(values)
    limit = max(.35, .1 * mean)
    _check_reported(point, "mean_w", mean, -1e6, 1e6)
    _check_reported(point, "span_w", span, 0, 2e6)
    _check_reported(point, "confirmation_span_limit_w", limit, 0, 1e6)
    if span > limit + 1e-9:
        raise ValueError("recomputed repeatability not confirmed")
    # Optional historical standard-deviation/CV conventions can differ.
    # Do not use the reported optional statistics to establish repeatability.
    std = statistics.pstdev(values)
    cv = None if mean <= 0 else 100 * std / mean
    if cv is not None and not math.isfinite(cv):
        cv = None
    return {"level_pct": level, "values_w": values, "mean_w": mean, "span_w": span,
            "std_w_population": std, "cv_pct_population": cv,
            "confirmation_span_limit_w": limit, "repeatability_recomputed": True}


def report_repeatability(summary_bytes: bytes, metadata: dict) -> dict:
    """Return a local preview using one declared source and explicit fixture mapping."""
    summary = _parse(summary_bytes, MAX_SUMMARY_BYTES)
    if not isinstance(summary, dict) or summary.get("schema") != "jopower-repeatability/v1":
        raise ValueError("unsupported repeatability summary schema")
    if not isinstance(metadata, dict) or set(metadata) != {"source", "fixture_profiles"}:
        raise ValueError("invalid source/fixture metadata")
    raw_source = metadata["source"]
    if not isinstance(raw_source, dict) or set(raw_source) != {
        "source_id", "domain", "backend", "device_id", "channel_id", "read_only"
    }:
        raise ValueError("invalid source descriptor")
    source = PowerSourceDescriptor(**raw_source)
    if source.domain != PowerDomain.JOLAB_POWER or source.read_only is not True:
        raise ValueError("explicit read-only lab measurement source required")
    runs = summary.get("runs")
    if not isinstance(runs, list) or not 3 <= len(runs) <= MAX_RUNS:
        raise ValueError("repeatability requires at least three declared runs")
    runs = [_label(run) for run in runs]
    if len(set(runs)) != len(runs):
        raise ValueError("duplicate run identifier")

    fixtures = summary.get("fixtures")
    mapping = metadata["fixture_profiles"]
    if (not isinstance(fixtures, dict) or len(fixtures) > MAX_FIXTURES
            or not isinstance(mapping, dict) or not 1 <= len(mapping) <= MAX_FIXTURES):
        raise ValueError("invalid repeatability fixtures or mapping")
    summary_digest = _sha256_bytes(summary_bytes)
    algorithm_fp = _sha256_bytes(POWER_REPEATABILITY_ALGORITHM.encode("utf-8"))
    topology = summary.get("measurement_topology",
                           "shared meter; fixture values are adjacent-dark incremental deltas")
    if not isinstance(topology, str) or not topology.strip() or len(topology) > 512:
        raise ValueError("invalid declared measurement topology")
    candidates = {}
    for fixture_name, profile_id in mapping.items():
        fixture_name, profile_id = _label(fixture_name), _label(profile_id)
        points = fixtures.get(fixture_name)
        if not isinstance(points, list) or not 1 <= len(points) <= 101:
            raise ValueError("repeatability summary missing selected fixture or points")
        normalized = [_point(point, len(runs)) for point in points]
        if len({point["level_pct"] for point in normalized}) != len(normalized):
            raise ValueError("duplicate measurement level")
        normalized_points = sorted((p for p in normalized if p["level_pct"] > 0),
                                   key=lambda p: p["level_pct"])
        if not normalized_points:
            raise ValueError("repeatability has no non-zero levels")
        observed_result = {
            "fixture_name": fixture_name,
            "declared_profile_id": profile_id,
            "source_fingerprint": source.fingerprint,
            "summary_sha256": summary_digest,
            "source_algorithm_fingerprint": algorithm_fp,
            "curve_scope": "incremental_shared_meter",
            "points": normalized_points,
            "run_count": len(runs),
        }
        candidates[fixture_name] = observed_result | {
            "candidate_id": _sha256_json(observed_result),
            "baseline_level_present": any(p["level_pct"] == 0 for p in normalized),
            "eligible_for_review_only": True,
        }
    return {
        "schema": "jopower-repeatability-preview/v1",
        "summary_sha256": summary_digest,
        "source": source.to_dict(),
        "source_algorithm_fingerprint": algorithm_fp,
        "curve_scope": "incremental_shared_meter",
        "declared_measurement_topology": topology,
        "repeatability_rule": "span <= max(0.35 W, 10% of mean)",
        "run_count": len(runs),
        "fixtures": candidates,
        "physical_confirmation_verified": False,
        "run_provenance_verified": False,
        "profile_identity_verified": False,
        "true_inrush_measured": False,
        "knowledge_written": False,
    }


def _read(path, maximum):
    with path.open("rb") as handle:
        return handle.read(maximum + 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    parser.add_argument("metadata", type=Path)
    args = parser.parse_args(argv)
    try:
        summary = _read(args.summary, MAX_SUMMARY_BYTES)
        metadata = _parse(_read(args.metadata, MAX_METADATA_BYTES), MAX_METADATA_BYTES)
        report = report_repeatability(summary, metadata)
        print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    except (OSError, ValueError, UnicodeError, RecursionError, TypeError):
        print("Invalid or unavailable repeatability preview input.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
