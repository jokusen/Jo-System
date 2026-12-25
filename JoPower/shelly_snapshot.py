"""Normalize copied local Shelly RPC results without contacting devices.

Field mappings from the existing JoPower ShellySwitchMeterSource and
ShellyEMSource. Source device association and timestamps are supplied by
the caller; no measurement time or device identity is inferred.
"""
from __future__ import annotations

from .telemetry_record import PowerTelemetryRecord, PowerSourceDescriptor, _number, _stamp


def _check(source, status, backend, prefix):
    if (not isinstance(source, PowerSourceDescriptor) or not source.read_only
            or source.backend != backend or not isinstance(status, dict)
            or "error" in status):
        raise ValueError("invalid source or RPC result")
    component = status.get("id")
    if type(component) is not int or component < 0 or source.channel_id != f"{prefix}:{component}":
        raise ValueError("component identity mismatch")
    return component


def _errors(obj, key):
    value = obj.get(key, [])
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("invalid error flags")
    return bool(value)


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _metric(obj, key, low=0, high=1e9):
    return _number(obj.get(key), low, high)


def switch_record(source, status, *, observed_at_utc, monotonic_s):
    """Build one JoPower record from a copied Switch.GetStatus result."""
    component = _check(source, status, "shelly_switch", "switch")
    error = _errors(status,"errors")
    metrics = {
        "voltage_v": _metric(status,"voltage"),
        "current_a": _metric(status,"current"),
        "active_power_w": _metric(status,"apower",-1e9),
        "frequency_hz": _metric(status,"freq"),
        "energy_import_wh": _metric(_mapping(status.get("aenergy")),"total",0,1e15),
        "energy_export_wh": _metric(_mapping(status.get("ret_aenergy")),"total",0,1e15),
        "temperature_c": _metric(_mapping(status.get("temperature")),"tC",-273.15,1000),
    }
    if error:
        metrics = dict.fromkeys(metrics)
    output = status.get("output")
    return PowerTelemetryRecord(
        source=source, observed_at_utc=observed_at_utc, monotonic_s=monotonic_s,
        metrics=metrics, online=True,
        quality="reported_error" if error else "raw" if any(v is not None for v in metrics.values()) else "no_metrics",
        extra={"switch_id":component, "output":output if type(output) is bool else None,
               "physical_sample_time_verified":False, "capture_only":True},
    )


def em_record(source, status, energy, *, observed_at_utc, energy_observed_at_utc, monotonic_s):
    """Build a JoPower record from same-source EM/EMData result objects.

    Separate observation timestamps describe the two captures, not physical
    sampling times. Only three-phase EM is supported, not EM1.
    """
    component = _check(source,status,"shelly_em","em")
    _check(source,energy,"shelly_em","em")
    if _stamp(energy_observed_at_utc) < _stamp(observed_at_utc):
        raise ValueError("energy capture predates status capture")
    status_errors = [_errors(status,key) for key in ("errors","a_errors","b_errors","c_errors","n_errors")]
    status_error = any(status_errors)
    energy_error = _errors(energy,"errors")
    phases = {}
    for phase in ("a","b","c"):
        phases[phase] = {
            "voltage_v": _metric(status,f"{phase}_voltage"),
            "current_a": _metric(status,f"{phase}_current"),
            "active_power_w": _metric(status,f"{phase}_act_power",-1e9),
            "apparent_power_va": _metric(status,f"{phase}_aprt_power"),
            "power_factor": _metric(status,f"{phase}_pf",-1,1),
            "frequency_hz": _metric(status,f"{phase}_freq"),
            "energy_import_wh": _metric(energy,f"{phase}_total_act_energy",0,1e15),
            "energy_export_wh": _metric(energy,f"{phase}_total_act_ret_energy",0,1e15),
        }
    metrics = {
        "total_current_a": _metric(status,"total_current"),
        "total_active_power_w": _metric(status,"total_act_power",-1e9),
        "total_apparent_power_va": _metric(status,"total_aprt_power"),
        "energy_import_wh": _metric(energy,"total_act",0,1e15),
        "energy_export_wh": _metric(energy,"total_act_ret",0,1e15),
    }
    # Keep reported faults from becoming valid energy/power samples.
    if status_error:
        metrics = dict.fromkeys(metrics)
        phases = {name:dict.fromkeys(values) for name,values in phases.items()}
    elif energy_error:
        for record in [metrics,*phases.values()]:
            record["energy_import_wh"] = record["energy_export_wh"] = None
    usable = any(v is not None for v in metrics.values()) or any(
        v is not None for phase in phases.values() for v in phase.values())
    metrics["phases"] = phases
    return PowerTelemetryRecord(
        source=source, observed_at_utc=observed_at_utc, monotonic_s=monotonic_s,
        metrics=metrics, online=True,
        quality="reported_error" if status_error or energy_error else "raw" if usable else "no_metrics",
        extra={"em_id":component,"energy_observed_at_utc":energy_observed_at_utc,
               "physical_sample_time_verified":False,"capture_only":True},
    )


def parse_snapshot(data):
    """Parse a single explicit private snapshot, with no default device."""
    common = {"source","status","observed_at_utc","monotonic_s"}
    if not isinstance(data,dict) or not isinstance(data.get("source"),dict):
        raise ValueError("invalid snapshot")
    source_data = data["source"]
    if set(source_data) != {"source_id","domain","backend","device_id","channel_id","read_only"}:
        raise ValueError("incomplete source descriptor")
    source = PowerSourceDescriptor(**source_data)
    timing = {"observed_at_utc":data.get("observed_at_utc"),"monotonic_s":data.get("monotonic_s")}
    if source.backend == "shelly_switch" and set(data) == common:
        return switch_record(source,data["status"],**timing)
    if source.backend == "shelly_em" and set(data) == common | {"energy","energy_observed_at_utc"}:
        return em_record(source,data["status"],data["energy"],
                         energy_observed_at_utc=data["energy_observed_at_utc"],**timing)
    raise ValueError("unexpected snapshot fields or backend")


def main():
    import argparse
    import json
    from pathlib import Path
    import stat
    import sys
    from .telemetry_summary import _unique_pairs, _invalid_constant

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    args = parser.parse_args()
    try:
        if args.snapshot.is_symlink() or not stat.S_ISREG(args.snapshot.stat().st_mode):
            raise ValueError("invalid file")
        with args.snapshot.open("rb") as stream:
            raw = stream.read(256*1024+1)
        if len(raw)>256*1024:
            raise ValueError("snapshot size")
        result = parse_snapshot(json.loads(raw,object_pairs_hook=_unique_pairs,
                                           parse_constant=_invalid_constant))
        print(json.dumps(result.to_dict(),allow_nan=False,ensure_ascii=False))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        print("Invalid or unavailable Shelly snapshot.",file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
