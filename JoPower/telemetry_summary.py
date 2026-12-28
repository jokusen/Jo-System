"""Summarize one existing JoPower telemetry JSONL file offline.

The original source-separated summary is retained; source and row integrity
are checked before aggregation. No acquisition, switching or file writes.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import sys
import stat
from typing import Any, Mapping

from .telemetry_record import (
    PowerDomain, MAX_BYTES, MAX_LINE, MAX_ROWS, _number, validate_record,
)

def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def _metric_number(record: Mapping[str, Any], *names: str) -> float | None:
    metrics = record["metrics"]
    for name in names:
        # A supplied but unusable primary metric must not fall through
        # to a different measurement under the alias.
        if name in metrics:
            limit = 1e9 if name in ("active_power_w", "total_active_power_w") else 1e15
            low = -limit if name in ("active_power_w", "total_active_power_w") else 0
            return _number(metrics[name], low, limit)
    return None


def _read_telemetry_file(path):
    """Shared bounded, hash-checked reader for source-separated telemetry."""
    source_path = Path(path)
    def identity(info):
        return (info.st_dev,info.st_ino,info.st_mode,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    before=source_path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("regular input file required")
    rows = []
    previous = source = None
    total_bytes = 0
    with source_path.open("rb") as handle:
        if identity(os.fstat(handle.fileno()))!=identity(before):
            raise ValueError("telemetry changed before read")
        line_no = 0
        while raw := handle.readline(MAX_LINE + 1):
            line_no += 1
            total_bytes += len(raw)
            if total_bytes > MAX_BYTES or len(raw)>MAX_LINE or line_no>MAX_ROWS:
                raise ValueError(f"input limit exceeded at line {line_no}")
            if not raw.strip():
                continue
            try:
                row = json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
                stamp = validate_record(row)
                if previous is not None and stamp <= previous:
                    raise ValueError("timestamp not strictly increasing")
                if source is not None and row["source"] != source:
                    raise ValueError("telemetry file mixes source descriptors")
            except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError) as exc:
                # The category and line number help locate the defect without
                # embedding arbitrary record content or private paths.
                raise ValueError(f"invalid telemetry or provenance at line {line_no}") from exc
            if source is None:
                source = row["source"]
            previous = stamp
            # Retain only the fields needed by the original summary.
            rows.append({"stamp":stamp, "software_fingerprint":row.get("software_fingerprint"),
                         "config_fingerprint":row.get("config_fingerprint"),
                         "online":row["online"], "quality":row["quality"],
                         "metrics":{k:row["metrics"][k] for k in
                                    ("active_power_w","total_active_power_w",
                                     "energy_import_wh","energy_export_wh")
                                    if k in row["metrics"]}})
        if identity(os.fstat(handle.fileno()))!=identity(before) or identity(source_path.lstat())!=identity(before):
            raise ValueError("telemetry changed during read")
    if not rows:
        raise ValueError("telemetry file contains no samples")

    return source, rows


def summarize_telemetry_file(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Summarize one source-separated JSONL file without changing sign semantics."""
    return _summarize_rows(*_read_telemetry_file(path))


def _summarize_rows(source, rows):
    if not rows:
        raise ValueError("telemetry file contains no samples")
    first,previous=rows[0]["stamp"],rows[-1]["stamp"]
    online = [row for row in rows if row["online"] is True]
    power = []
    for row in online:
        value = _metric_number(row, "active_power_w", "total_active_power_w")
        if value is not None:
            power.append(value)

    def energy_delta(name: str) -> float | None:
        values = []
        for row in online:
            value = _metric_number(row, name)
            if value is not None:
                values.append(value)
        if len(values) < 2 or any(b < a for a,b in zip(values, values[1:])):
            return None
        return values[-1] - values[0]

    power_summary = None
    if power:
        power_summary = {"min":min(power),"mean":math.fsum(power)/len(power),"max":max(power)}

    return {
        "schema":"jolight.power-telemetry-summary/v1",
        "source":{"domain":source["domain"]},
        "record_hashes_match":True,
        "provenance_verified":False,
        "samples":len(rows),
        "online_samples":len(online),
        "online_fraction":len(online)/len(rows),
        "first_observed_at_utc":first.isoformat(),
        "last_observed_at_utc":previous.isoformat(),
        "power_samples":len(power),
        "active_power_w":power_summary,
        "energy_import_delta_wh":energy_delta("energy_import_wh"),
        "energy_export_delta_wh":energy_delta("energy_export_wh"),
        "quality_counts":dict(sorted(Counter(row["quality"] for row in rows).items())),
        "control_enabled":False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    try:
        report = summarize_telemetry_file(args.snapshot)
        print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    except ValueError as exc:
        # All ValueErrors from the bounded reader have fixed, non-private text.
        print(str(exc), file=sys.stderr)
        return 2
    except OSError:
        print("Telemetry file unavailable.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
