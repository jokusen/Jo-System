# SPDX-License-Identifier: EUPL-1.2
"""Original JoEnergy house-meter calibration and civil-day archive reports.

Explicit local copies only. Estimates from measured intervals, not billed
energy. No acquisition, calibration writes, device access or network.
"""
from __future__ import annotations

import argparse
import bisect
from contextlib import contextmanager
from copy import deepcopy
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import stat
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .energy_analytics import (MAX_CUTOVERS, MAX_SAMPLES, _utc, integrate_grid,
                               valid_power)
from .grid_summary import _invalid_constant, _stamp, _unique_pairs
from JoPower.telemetry_record import MAX_BYTES, MAX_LINE, MAX_ROWS, validate_record

MAX_FILES = 32
MAX_CALIBRATION_BYTES = 1024 * 1024
MAX_COUNTER = 10**15
_COUNTER_KEYS = ("energy_import_wh", "energy_export_wh")
_DERIVED_KEYS = {"calibration_valid", "calibration_applied", "calibration_counters_valid"}
_LEGACY_FIELDS = {"schema", "observed_at_utc", "online", "metrics"}


@dataclass(frozen=True)
class Calibration:
    baseline: bool
    times: tuple
    flags: tuple

    def reversed_at(self, stamp):
        index = bisect.bisect_right(self.times, _utc(stamp)) - 1
        return self.flags[index] if index >= 0 else self.baseline


def parse_calibration(data):
    """No implicit baseline; an explicit dated history is mandatory."""
    if (not isinstance(data, dict) or data.get("schema") != "joenergy.calibration/v1"
            or type(data.get("default_house_l2_reverse")) is not bool
            or not isinstance(data.get("events"), list) or len(data["events"]) > MAX_CUTOVERS):
        raise ValueError("invalid calibration timeline")
    times, flags = [], []
    for event in data["events"]:
        if not isinstance(event, dict) or type(event.get("house_l2_reverse")) is not bool:
            raise ValueError("invalid calibration event")
        stamp = _stamp(event.get("effective_from_utc"))
        if times and stamp <= times[-1]:
            raise ValueError("calibration events must be chronological")
        times.append(stamp)
        flags.append(event["house_l2_reverse"])
    return Calibration(data["default_house_l2_reverse"], tuple(times), tuple(flags))


def power_value(metrics, *, backend=None):
    if backend == "shelly_em":
        value = metrics.get("total_active_power_w")
    elif backend == "shelly_switch":
        value = metrics.get("active_power_w")
    else:
        # Legacy source-free copies retain the historical explicit alias.
        value = metrics.get("total_active_power_w", metrics.get("active_power_w"))
    return float(value) if valid_power(value) else None


def _counter(value):
    return type(value) in (int, float) and 0 <= value <= MAX_COUNTER


def corrected_metrics(raw, stamp, calibration, *, backend=None):
    """Correct a selected raw HOUSE_MAIN reading using its historical flag.

    The original raw copy is untouched. Counter and power validity are
    distinct; an unavailable correction never exposes uncorrected totals.
    """
    if not isinstance(raw, dict) or _DERIVED_KEYS.intersection(raw):
        raise ValueError("raw metrics required")
    result = deepcopy(raw)
    if not calibration.reversed_at(stamp):
        return result
    phases = result.get("phases")
    b = phases.get("b") if isinstance(phases, dict) else None
    if not isinstance(b, dict):
        b = None

    watts = b.get("active_power_w") if b is not None else None
    total = power_value(raw, backend=backend)
    corrected = total - 2 * watts if total is not None and valid_power(watts) else None
    result["total_active_power_w"] = corrected if valid_power(corrected) else None
    result["active_power_w"] = None
    result["calibration_applied"] = True
    result["calibration_valid"] = result["total_active_power_w"] is not None
    if b is not None:
        b["active_power_w"] = -watts if valid_power(watts) else None

    imp, exp = (raw.get(key) for key in _COUNTER_KEYS)
    b_imp, b_exp = (b.get(key) if b is not None else None for key in _COUNTER_KEYS)
    eligible = (all(_counter(v) for v in (imp, exp, b_imp, b_exp))
                and b_imp <= imp and b_exp <= exp)
    ci, ce = (imp - b_imp + b_exp, exp - b_exp + b_imp) if eligible else (None, None)
    counters_valid = _counter(ci) and _counter(ce)
    result["calibration_counters_valid"] = counters_valid
    result["energy_import_wh"], result["energy_export_wh"] = (ci, ce) if counters_valid else (None, None)
    if b is not None:
        b["energy_import_wh"], b["energy_export_wh"] = (b_exp, b_imp) if counters_valid else (None, None)
    return result


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def _stable_input(path, max_bytes):
    path = Path(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_size > max_bytes:
        raise ValueError("bounded regular input required")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        if _identity(os.fstat(handle.fileno())) != _identity(before):
            raise ValueError("input changed before read")
        yield handle
        if (_identity(os.fstat(handle.fileno())) != _identity(before)
                or _identity(path.lstat()) != _identity(before)):
            raise ValueError("input changed during read")


def _json(raw):
    return json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)


def load_calibration(path):
    with _stable_input(path, MAX_CALIBRATION_BYTES) as source:
        raw = source.read(MAX_CALIBRATION_BYTES + 1)
        if len(raw) > MAX_CALIBRATION_BYTES:
            raise ValueError("calibration too large")
        return parse_calibration(_json(raw))


@dataclass(frozen=True, slots=True)
class MeterObservation:
    stamp: datetime
    watts: float | None
    online: bool
    calibration_valid: bool
    phase_watts: tuple
    import_wh: float | None
    export_wh: float | None


_ROLES = {
    "house": ("HOUSE_MAIN", {"shelly_em"}),
    "ev": ("EV_CHARGING", {"shelly_em", "shelly_switch"}),
    "lab": ("JOLAB_POWER", {"shelly_em", "shelly_switch"}),
}


def read_samples(paths, calibration, *, source_id=None, legacy_house_copy=False):
    """Read one explicitly identified raw, read-only HOUSE_MAIN Shelly EM."""
    return _read_archive(paths, calibration, role="house", source_id=source_id,
                         legacy_house_copy=legacy_house_copy, details=False)


def read_meter_observations(paths, calibration, *, role, source_id=None, legacy_house_copy=False):
    """Read a single dedicated meter with only the fields needed for reports.

    Calibration applies exclusively to the selected house meter. Any other
    role has no inferred calibration or legacy role assignment.
    """
    return _read_archive(paths, calibration, role=role, source_id=source_id,
                         legacy_house_copy=legacy_house_copy, details=True)


def _read_archive(paths, calibration, *, role, source_id, legacy_house_copy, details):
    if (role not in _ROLES or (role=="house" and not isinstance(calibration, Calibration))
            or (role!="house" and (calibration is not None or legacy_house_copy))):
        raise ValueError("invalid meter role or calibration")
    domain, backends = _ROLES[role]
    if (type(legacy_house_copy) is not bool or
            (legacy_house_copy and source_id is not None) or
            (not legacy_house_copy and (not isinstance(source_id, str)
                                        or not source_id.strip() or len(source_id) > 256))):
        raise ValueError("choose a single explicit household source")
    samples, cutovers = [], set(calibration.times if calibration is not None else ())
    previous = descriptor = old_config = None
    path_count = 0
    for path in paths:
        path_count += 1
        if path_count > MAX_FILES:
            raise ValueError("too many archive files")
        count = size = 0
        with _stable_input(path, MAX_BYTES) as source:
            while line := source.readline(MAX_LINE + 1):
                count += 1
                size += len(line)
                if count > MAX_ROWS or len(line) > MAX_LINE or size > MAX_BYTES:
                    raise ValueError("archive limit exceeded")
                if not line.strip():
                    continue
                row = _json(line)
                if legacy_house_copy:
                    if (not isinstance(row, dict) or not _LEGACY_FIELDS <= row.keys()
                            or not row.keys() <= _LEGACY_FIELDS | {"quality"}
                            or row["schema"] != "jolight.power-telemetry/v1"
                            or type(row["online"]) is not bool or not isinstance(row["metrics"], dict)):
                        raise ValueError("invalid legacy household record")
                    stamp = _stamp(row["observed_at_utc"])
                    quality = row.get("quality", "raw")
                    if not isinstance(quality, str) or not quality.strip() or len(quality) > 128:
                        raise ValueError("invalid legacy quality")
                else:
                    stamp = validate_record(row)
                    actual = row["source"]
                    if (actual["source_id"] != source_id or actual["domain"] != domain
                            or actual["backend"] not in backends or actual["read_only"] is not True
                            or (descriptor is not None and descriptor != actual)):
                        raise ValueError("source role or descriptor mismatch")
                    descriptor = actual
                    quality = row["quality"]
                    config = row.get("config_fingerprint", "")
                    if not isinstance(config, str) or len(config) > 4096:
                        raise ValueError("invalid configuration fingerprint")
                    if previous is not None and config != old_config:
                        cutovers.add(stamp)
                        if len(cutovers) > MAX_CUTOVERS:
                            raise ValueError("too many configuration changes")
                    old_config = config
                if previous is not None and stamp <= previous:
                    raise ValueError("archive timestamps must be chronological")
                previous = stamp
                raw = row["metrics"]
                if _DERIVED_KEYS.intersection(raw):
                    raise ValueError("already corrected archive metrics")
                usable = row["online"] is True and quality == "raw"
                backend = descriptor["backend"] if descriptor is not None else None
                metrics = (corrected_metrics(raw, stamp, calibration, backend=backend)
                           if calibration is not None else raw) if usable else {}
                power = power_value(metrics, backend=backend)
                if len(samples) >= MAX_SAMPLES:
                    raise ValueError("too many archive samples")
                if not details:
                    samples.append((stamp, power))
                else:
                    phases = metrics.get("phases")
                    phase_watts = []
                    for phase in ("a","b","c"):
                        item = phases.get(phase) if isinstance(phases, dict) else None
                        value = item.get("active_power_w") if isinstance(item, dict) else None
                        phase_watts.append(float(value) if valid_power(value) else None)
                    counters = [float(metrics[key]) if _counter(metrics.get(key)) else None
                                for key in _COUNTER_KEYS]
                    samples.append(MeterObservation(stamp, power, row["online"],
                        metrics.get("calibration_valid", True) is True,
                        tuple(phase_watts), *counters))
    if not path_count:
        raise ValueError("choose local archive files")
    return samples, tuple(sorted(cutovers))


def _midnight(day, zone):
    return datetime.combine(day, datetime.min.time(), tzinfo=zone).astimezone(timezone.utc)


def _cost(kwh, tariff):
    return round(kwh * tariff, 2) if kwh is not None and tariff is not None else None


def calendar_report(samples, as_of, *, zone, period, cutovers=(), tariff=None, gap=60):
    """Day, rolling seven civil days, or current month through explicit as_of.

    No interpolation outside a civil day's samples; an exact boundary sample
    can end one day and start the next without counting an interval twice.
    """
    now = _utc(as_of)
    if not isinstance(zone, str) or not 1 <= len(zone) <= 128:
        raise ValueError("explicit IANA timezone required")
    try:
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("invalid IANA timezone") from exc
    if (period not in ("day", "week", "month") or
            type(gap) not in (int, float) or not 1 <= gap <= 300 or
            (tariff is not None and (type(tariff) not in (int, float) or not 0 <= tariff <= 1000))):
        raise ValueError("invalid report options")
    rows, times, changes = [], [], []
    for index, (stamp, watts) in enumerate(samples):
        stamp = _utc(stamp)
        if index >= MAX_SAMPLES or (times and stamp <= times[-1]):
            raise ValueError("invalid sample ordering or limit")
        times.append(stamp)
        rows.append((stamp, watts))
    for index, stamp in enumerate(cutovers):
        stamp = _utc(stamp)
        if index >= MAX_CUTOVERS or (changes and stamp <= changes[-1]):
            raise ValueError("invalid cutover ordering or limit")
        changes.append(stamp)

    today = now.astimezone(tz).date()
    day = (today if period == "day" else today-timedelta(days=6)
           if period == "week" else today.replace(day=1))
    days = []
    while day <= today:
        start, end = _midnight(day, tz), min(_midnight(day+timedelta(days=1), tz), now)
        if end <= start:
            result = {"sample_count":0,"from":None,"to":None,"import_kwh":None,"export_kwh":None,
                      "net_kwh":None,"covered_minutes":0.0,"elapsed_minutes":0.0,"coverage_percent":0.0,
                      "gap_count":0,"invalid_sample_count":0,"out_of_order_count":0,
                      "complete":False,"billing_grade":False,"method":"sampled_phase_netted_power"}
            status = "not_started"
        else:
            lo, hi = bisect.bisect_left(times, start), bisect.bisect_right(times, end)
            result = integrate_grid(rows[lo:hi], start, end, max_gap_seconds=gap, cutovers=changes)
            status = ("no_intervals" if result["import_kwh"] is None
                      else "mostly_complete" if result["complete"] else "partial")
        result.update(date=day.isoformat(), status=status,
                      tariff_cost_eur=_cost(result["import_kwh"], tariff),
                      end_utc=end.isoformat(), start_utc=start.isoformat())
        days.append(result)
        day += timedelta(days=1)
    measured = [d for d in days if d["import_kwh"] is not None]
    eligible = [d for d in days if d["status"] != "not_started"]
    elapsed = round(sum(d["elapsed_minutes"] for d in days), 1)
    covered = round(sum(d["covered_minutes"] for d in days), 1)
    imported = round(sum(d["import_kwh"] for d in measured), 3) if measured else None
    exported = round(sum(d["export_kwh"] for d in measured), 3) if measured else None
    return {"schema":"joenergy.grid-calendar/v1","period":period,"as_of":now.isoformat(),
            "timezone":zone,"tariff_eur_per_kwh":tariff,
            "import_kwh":imported,"export_kwh":exported,
            "net_kwh":round(imported-exported,3) if measured else None,
            "estimated_import_cost_eur":_cost(imported,tariff),
            "covered_minutes":covered,"elapsed_minutes":elapsed,
            "coverage_percent":(days[0]["coverage_percent"] if len(days)==1 else
                                round(min(100.0,100*covered/elapsed),1) if elapsed else 0.0),
            "gap_count":sum(d["gap_count"] for d in days),
            "invalid_sample_count":sum(d["invalid_sample_count"] for d in days),
            "out_of_order_count":sum(d["out_of_order_count"] for d in days),
            "days_with_data":len(measured),"days":days,
            "complete":bool(eligible) and all(d["complete"] for d in eligible),
            "billing_grade":False,"method":"sampled_phase_netted_power",
            "controls_affected":False}


def calendar_csv(report):
    """Excel-friendly German CSV; only report aggregates, no source metadata."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Datum","Netzbezug erfasst (kWh)","Einspeisung erfasst (kWh)",
        "Bezugskosten geschaetzt (EUR)","Abdeckung (%)","Erfasste Minuten",
        "Messluecken","Ungueltige Messwerte","Zeitfehler","Datenstatus"])
    def dec(n): return "" if n is None else str(n).replace(".", ",")
    labels = {"not_started":"Nicht begonnen","no_intervals":"Keine Messintervalle",
              "mostly_complete":"Weitgehend vollstaendig","partial":"Teilaufzeichnung"}
    for day in report["days"]:
        writer.writerow([day["date"],dec(day["import_kwh"]),dec(day["export_kwh"]),
            dec(day["tariff_cost_eur"]),dec(day["coverage_percent"]),dec(day["covered_minutes"]),
            day["gap_count"],day["invalid_sample_count"],day["out_of_order_count"],labels[day["status"]]])
    writer.writerow(["SUMME (nur gemessen)",dec(report["import_kwh"]),dec(report["export_kwh"]),
        dec(report["estimated_import_cost_eur"]),dec(report["coverage_percent"]),dec(report["covered_minutes"]),
        report["gap_count"],report["invalid_sample_count"],report["out_of_order_count"],"Keine Hochrechnung"])
    if report["tariff_eur_per_kwh"] is not None:
        writer.writerow(["Tarif",dec(report["tariff_eur_per_kwh"])+" EUR/kWh","","","","","","","","Nicht abrechnungsgenau"])
    return ("\ufeff"+buffer.getvalue()).encode("utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="+", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source-id")
    source.add_argument("--legacy-house-copy", action="store_true")
    parser.add_argument("--calibration", required=True, type=Path)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--timezone", required=True)
    parser.add_argument("--period", required=True, choices=["day","week","month"])
    parser.add_argument("--tariff",type=float,help="Explicit EUR/kWh; optional")
    parser.add_argument("--max-gap",type=float,default=60)
    parser.add_argument("--csv",type=Path)
    args = parser.parse_args(argv)
    try:
        samples, changes = read_samples(args.archive, load_calibration(args.calibration),
            source_id=args.source_id, legacy_house_copy=args.legacy_house_copy)
        result = calendar_report(samples, _stamp(args.as_of), zone=args.timezone,
            period=args.period, cutovers=changes, tariff=args.tariff, gap=args.max_gap)
        result["record_hashes_match"] = None if not samples else not args.legacy_house_copy
        result["provenance_verified"] = False
        result["source_selection"] = "explicit_unverified_legacy_house_copy" if args.legacy_house_copy else "hash_checked_house_main"
        payload = json.dumps(result, allow_nan=False, ensure_ascii=False, indent=2)
        if args.csv:
            blob = calendar_csv(result)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            with os.fdopen(os.open(args.csv,flags,0o600),"wb") as target:
                target.write(blob)
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        print("Grid archive report cannot be evaluated or written.",file=sys.stderr)
        return 2
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
