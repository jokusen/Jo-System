"""Normalize a copied Thermondo smart /v2/point response, without network I/O.

The field mapping is from the existing JoPower ThermondoSmartLocalSource.
Provider-reported time is not a verified physical sample time; capture time
comes from the caller, never the current clock. Wh values are interval values.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import stat
import sys

from .telemetry_record import PowerTelemetryRecord, PowerSourceDescriptor, PowerDomain, HEMS_MAX_POINT_AGE_S, _number, _stamp
from .telemetry_summary import _unique_pairs, _invalid_constant

_FIELDS = {
    "cW":"consumption_w",
    "pW":"production_w",
    "bcW":"battery_charge_w",
    "bdW":"battery_discharge_w",
    "cWh":"consumption_interval_wh",
    "pWh":"production_interval_wh",
    "bcWh":"battery_charge_interval_wh",
    "bdWh":"battery_discharge_interval_wh",
    "scWh":"self_consumption_interval_wh",
    "cPvWh":"direct_pv_consumption_interval_wh",
    "iWh":"grid_import_interval_wh",
    "eWh":"grid_export_interval_wh",
}


def point_record(source, point, *, observed_at_utc, monotonic_s):
    """Build a site-level HEMS record from one explicitly supplied point."""
    if (not isinstance(source, PowerSourceDescriptor)
            or not source.read_only or source.backend != "thermondo_local"
            or source.domain != PowerDomain.HEMS or source.channel_id != "site"
            or not isinstance(point, dict) or "error" in point
            or type(point.get("v")) is not int or point["v"] != 2):
        raise ValueError("invalid HEMS source or point")
    capture = _stamp(observed_at_utc)
    reported = _stamp(point.get("t"))
    age = (capture-reported).total_seconds()
    if age < 0:
        raise ValueError("provider timestamp after capture")
    # Keep directions separate; invalid or absent values are never zero.
    metrics = {target: _number(point.get(key), 0, 1e15 if key.endswith("Wh") else 1e9)
               for key, target in _FIELDS.items()}
    invalid = any(key in point and point[key] is not None and metrics[target] is None
                  for key, target in _FIELDS.items())
    quality = ("stale_provider_timestamp" if age > HEMS_MAX_POINT_AGE_S else
               "invalid_metrics" if invalid else
               "raw" if any(v is not None for v in metrics.values()) else "no_metrics")
    return PowerTelemetryRecord(
        source=source, observed_at_utc=observed_at_utc, monotonic_s=monotonic_s,
        metrics=metrics, online=True, quality=quality,
        extra={"api_version":2,
               "provider_reported_at_utc":reported.isoformat().replace("+00:00","Z"),
               "reported_age_seconds":age,
               "provider_freshness_limit_s":HEMS_MAX_POINT_AGE_S,
               "physical_sample_time_verified":False,
               "device_identity_verified":False,
               "capture_only":True,
               "energy_semantics":"interval_wh_not_counter"},
    )


def parse_snapshot(data):
    if (not isinstance(data, dict) or set(data) != {"source","point","observed_at_utc","monotonic_s"}
            or not isinstance(data["source"], dict)
            or set(data["source"]) != {"source_id","domain","backend","device_id","channel_id","read_only"}):
        raise ValueError("invalid snapshot")
    return point_record(PowerSourceDescriptor(**data["source"]), data["point"],
                        observed_at_utc=data["observed_at_utc"], monotonic_s=data["monotonic_s"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    try:
        if args.snapshot.is_symlink() or not stat.S_ISREG(args.snapshot.stat().st_mode):
            raise ValueError("invalid file")
        with args.snapshot.open("rb") as stream:
            raw = stream.read(256*1024+1)
        if len(raw) > 256*1024:
            raise ValueError("snapshot size")
        result = parse_snapshot(json.loads(raw, object_pairs_hook=_unique_pairs,
                                           parse_constant=_invalid_constant))
        print(json.dumps(result.to_dict(), allow_nan=False, ensure_ascii=False))
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        print("Invalid or unavailable Thermondo snapshot.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
