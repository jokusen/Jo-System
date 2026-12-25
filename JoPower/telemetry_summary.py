"""Summarize one existing JoPower telemetry JSONL file offline.

The original source-separated summary is retained; source and row integrity
are checked before aggregation. No acquisition, switching or file writes.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Mapping

class PowerDomain(str, Enum):
    JOLAB_POWER = "JOLAB_POWER"
    HOUSE_MAIN = "HOUSE_MAIN"
    AUXILIARY = "AUXILIARY_UNASSIGNED"
    EV_CHARGING = "EV_CHARGING"
    HEMS = "HEMS"
    PV = "PV"


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _sha256_json(value: Any) -> str:
    return _sha256_bytes(_canonical(value).encode("utf-8"))



MAX_BYTES = 16 * 1024 * 1024
MAX_LINE = 128 * 1024
MAX_ROWS = 100_000

def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def _number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        return None
    return float(value)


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


def _stamp(value):
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("invalid timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("missing timezone")
    return parsed.astimezone(timezone.utc)


def _validate(row):
    if not isinstance(row, dict) or row.get("schema") != "jolight.power-telemetry/v1":
        raise ValueError("invalid telemetry schema")
    source = row.get("source")
    if not isinstance(source, dict) or set(source) != {
        "source_id","domain","backend","device_id","channel_id","read_only"
    }:
        raise ValueError("incomplete source descriptor")
    if (any(not isinstance(source[k], str) or not source[k].strip() or len(source[k]) > 256
            for k in ("source_id","domain","backend","device_id","channel_id"))
            or type(source["read_only"]) is not bool
            or source["domain"] not in {d.value for d in PowerDomain}):
        raise ValueError("invalid source descriptor")
    record_id = row.get("record_id")
    if not isinstance(record_id, str) or len(record_id) != 71:
        raise ValueError("missing or invalid record identity")
    body = {k:v for k,v in row.items() if k != "record_id"}
    if record_id != _sha256_json(body):
        raise ValueError("record hash mismatch")
    if (not isinstance(row.get("metrics"), dict) or type(row.get("online")) is not bool
            or not isinstance(row.get("quality"), str) or not row["quality"].strip()
            or len(row["quality"]) > 128):
        raise ValueError("invalid observation fields")
    if _number(row.get("monotonic_s"), 0, 1e15) is None:
        raise ValueError("invalid monotonic timestamp")
    return _stamp(row.get("observed_at_utc"))


def summarize_telemetry_file(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Summarize one source-separated JSONL file without changing sign semantics."""
    source_path = Path(path)
    if not source_path.is_file():
        raise ValueError("regular input file required")
    rows = []
    first = previous = source = None
    total_bytes = 0
    with source_path.open("rb") as handle:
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
                stamp = _validate(row)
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
                first = stamp
            previous = stamp
            # Retain only the fields needed by the original summary.
            rows.append({"online":row["online"], "quality":row["quality"],
                         "metrics":{k:row["metrics"][k] for k in
                                    ("active_power_w","total_active_power_w",
                                     "energy_import_wh","energy_export_wh")
                                    if k in row["metrics"]}})
    if not rows:
        raise ValueError("telemetry file contains no samples")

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
