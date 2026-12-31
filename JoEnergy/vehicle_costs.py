# SPDX-License-Identifier: EUPL-1.2
"""Local, manual car records and measured EV charging costs. No hardware commands."""
from __future__ import annotations

import json
import math
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from JoPower.telemetry_record import validate_record

SCHEMA = "joenergy.vehicles/v1"
MAX_STORE_BYTES = 1024 * 1024
MAX_METER_DAY_BYTES = 32 * 1024 * 1024
MAX_METER_LINE = 128 * 1024
MAX_POINTS = 500_000


def num(value, low=0, high=1_000_000, *, positive=False):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise ValueError("Bitte eine gültige Zahl eingeben.")
    if positive and value == 0:
        raise ValueError("Wert außerhalb des zulässigen Bereichs.")
    return float(value)


def _strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def constant(_):
        raise ValueError("Non-finite JSON constant")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def empty_store():
    return {"schema": SCHEMA, "ev_odometer": [], "clio_fuel": []}


def _validate_entries(entries, kind):
    if not isinstance(entries, list) or len(entries) > 3000:
        raise ValueError("Invalid vehicle entries")
    last_km = -1
    last_time = None
    ids = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid vehicle entry")
        ident = entry.get("id")
        if not isinstance(ident, str) or not ident or ident in ids:
            raise ValueError("Missing or duplicate entry ID")
        ids.add(ident)
        km = num(entry.get("odometer_km"), 0, 2_000_000)
        if km <= last_km:
            raise ValueError("Odometer must strictly increase")
        if kind == "ev":
            moment = iso_utc(entry.get("timestamp_utc"))
        else:
            moment = date.fromisoformat(entry.get("date", ""))
            num(entry.get("liters"), 0, 200, positive=True)
            num(entry.get("price_eur_l"), 0, 10, positive=True)
            if type(entry.get("full_tank")) is not bool:
                raise ValueError("Invalid fuel record")
        if last_time is not None and (moment < last_time or (kind == "ev" and moment == last_time)):
            raise ValueError("Records out of order")
        last_time, last_km = moment, km


def load_store(path: Path):
    # Explicit, completed local copy only. Missing input is not an empty store.
    with path.open("rb") as source:
        raw = source.read(MAX_STORE_BYTES + 1)
    if len(raw) > MAX_STORE_BYTES:
        raise ValueError("Vehicle record file exceeds size limit")
    data = _strict_json(raw)
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError("Invalid vehicle record schema")
    _validate_entries(data.get("ev_odometer"), "ev")
    _validate_entries(data.get("clio_fuel"), "fuel")
    return data


def iso_utc(stamp):
    if not isinstance(stamp, str):
        raise ValueError("Timestamp must be a string")
    dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("UTC time zone missing")
    return dt.astimezone(timezone.utc)


def append_ev(store: dict, payload: dict, now: datetime):
    if now.utcoffset() is None:
        raise ValueError("Odometer timestamp must be timezone aware")
    km = num(payload.get("odometer_km"), 0, 2_000_000)
    entries = store["ev_odometer"]
    if entries and km <= entries[-1]["odometer_km"]:
        raise ValueError("Der neue E-Auto-Kilometerstand muss größer als der letzte sein.")
    if entries and now <= iso_utc(entries[-1]["timestamp_utc"]):
        raise ValueError("Neue Kilometerstände müssen zeitlich aufeinander folgen.")
    entry = {"id": secrets.token_hex(8), "timestamp_utc": now.astimezone(timezone.utc).isoformat(),
             "odometer_km": km}
    entries.append(entry)
    return entry


def append_fuel(store: dict, payload: dict):
    try:
        date_value = date.fromisoformat(payload.get("date", ""))
    except (ValueError, TypeError):
        raise ValueError("Datum muss im Format JJJJ-MM-TT sein.") from None
    if date_value > datetime.now(timezone.utc).date() + timedelta(days=1):
        raise ValueError("Tankdatum darf nicht in der Zukunft liegen.")
    km = num(payload.get("odometer_km"), 0, 2_000_000)
    liters = num(payload.get("liters"), 0, 200, positive=True)
    price = num(payload.get("price_eur_l"), 0, 10, positive=True)
    full = payload.get("full_tank")
    if type(full) is not bool:
        raise ValueError("Bitte Volltank oder Teilbetankung auswählen.")
    entries = store["clio_fuel"]
    if entries and (km <= entries[-1]["odometer_km"] or date_value < date.fromisoformat(entries[-1]["date"])):
        raise ValueError("Kilometerstand und Datum müssen nach dem letzten Eintrag liegen.")
    entry = {"id": secrets.token_hex(8), "date": date_value.isoformat(), "odometer_km": km,
             "liters": liters, "price_eur_l": price, "full_tank": full}
    entries.append(entry)
    return entry


def remove_entry(store: dict, kind: str, ident: str):
    if kind not in ("ev", "clio") or type(ident) is not str:
        raise ValueError("Ungültiger Löschauftrag.")
    key = "ev_odometer" if kind == "ev" else "clio_fuel"
    old = len(store[key])
    store[key] = [e for e in store[key] if e.get("id") != ident]
    if len(store[key]) == old:
        raise ValueError("Eintrag nicht gefunden.")


def _meter_readings(root: Path, start: datetime, end: datetime):
    day = (start - timedelta(seconds=90)).date()
    last = end.date()
    modern_mode = None
    descriptor = None
    while day <= last:
        path = root / (day.isoformat() + ".jsonl")
        try:
            f = path.open("rb")
        except FileNotFoundError:
            day += timedelta(days=1)
            continue
        with f:
            bytes_read = 0
            while line := f.readline(MAX_METER_LINE + 1):
                bytes_read += len(line)
                if len(line) > MAX_METER_LINE or bytes_read > MAX_METER_DAY_BYTES:
                    raise ValueError("Meter input exceeds size limit")
                row = _strict_json(line)
                if not isinstance(row, dict) or row.get("schema") != "jolight.power-telemetry/v1":
                    raise ValueError("Unexpected meter schema")
                stamp = iso_utc(row.get("observed_at_utc"))
                if stamp.date() != day:
                    raise ValueError("Meter row does not match UTC day")
                if not start - timedelta(seconds=90) <= stamp <= end:
                    continue
                # Preserve the explicit legacy copy format, but never downgrade
                # a partially described or damaged modern observation to legacy.
                modern = "source" in row or "record_id" in row
                if modern_mode is not None and modern != modern_mode:
                    raise ValueError("Mixed meter formats")
                modern_mode = modern
                if modern:
                    validate_record(row)
                    source = row["source"]
                    if (source["domain"] != "EV_CHARGING"
                            or source["backend"] not in ("shelly_em", "shelly_switch")
                            or source["read_only"] is not True
                            or (descriptor is not None and source != descriptor)):
                        raise ValueError("Meter source mismatch")
                    descriptor = source
                metrics = row.get("metrics")
                wh = metrics.get("energy_import_wh") if isinstance(metrics, dict) else None
                # A legacy row without quality keeps the historical meaning.
                # Explicit error/derived/stale values must not become costs.
                if (type(wh) not in (int, float) or not 0 <= wh <= 1e12
                        or row.get("online") is not True or row.get("quality", "raw") != "raw"):
                    yield stamp, None
                else:
                    yield stamp, float(wh)
        day += timedelta(days=1)


def ev_energy(root: Path, start: datetime, end: datetime):
    none = {"charged_kwh": None, "reason": "missing_meter_boundary", "quality": "unknown"}
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("Meter interval requires timezone-aware timestamps")
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    if end <= start or end - start > timedelta(days=366):
        return dict(none, reason="invalid_interval")
    points = []
    try:
        for point in _meter_readings(root, start, end):
            points.append(point)
            if len(points) > MAX_POINTS:
                raise ValueError("Meter point limit exceeded")
    except (OSError, ValueError, TypeError, UnicodeError, OverflowError, RecursionError):
        return dict(none, reason="invalid_meter_input")
    if not points:
        return none
    before = [r for r in points if r[0] <= start and 0 <= (start - r[0]).total_seconds() <= 90]
    after = [r for r in points if r[0] <= end and 0 <= (end - r[0]).total_seconds() <= 90]
    if not before or not after:
        return none
    if any(n[0] <= p[0] for p, n in zip(points, points[1:])):
        return dict(none, reason="timestamp_order")
    a = max(before, key=lambda r: r[0])
    b = max(after, key=lambda r: r[0])
    if a[0] == b[0]:
        return none
    relevant = [r for r in points if a[0] <= r[0] <= b[0]]
    if any(r[1] is None for r in relevant):
        return dict(none, reason="invalid_meter_sample")
    if any(n[1] < p[1] - 0.5 for p, n in zip(relevant, relevant[1:])):
        return dict(none, reason="counter_reset")
    difference = b[1] - a[1]
    if difference < 0:
        return dict(none, reason="counter_reset")
    gap = max(((n[0] - p[0]).total_seconds() for p, n in zip(relevant, relevant[1:])), default=0)
    return {"charged_kwh": round(difference / 1000, 3),
            "reason": None, "quality": "complete" if gap <= 90 else "has_gaps",
            "max_sample_gap_seconds": round(gap),
            "meter_start": a[0].isoformat(), "meter_end": b[0].isoformat()}


def odometer_reminder(entries, now: datetime, tz: ZoneInfo) -> dict:
    """Remind once per local calendar month; no per-charge odometer required.

    This reports a dashboard state only. No network pushes, scheduled task or
    mutation of the car's odometer records.
    """
    if now.utcoffset() is None:
        raise ValueError("Reminder requires an aware timestamp.")
    local_now = now.astimezone(tz)
    current_month = local_now.strftime("%Y-%m")
    base = {
        "due": True, "status": "first_entry",
        "current_month": current_month, "last_recorded_at": None,
        "months_since_last": None,
    }
    if not entries:
        return base
    latest = max(iso_utc(entry["timestamp_utc"]) for entry in entries)
    local_last = latest.astimezone(tz)
    if (latest - now.astimezone(timezone.utc)).total_seconds() > 120 or (local_last.year, local_last.month) > (local_now.year, local_now.month):
        return {**base, "status": "clock_error",
                "last_recorded_at": latest.isoformat()}
    months = ((local_now.year - local_last.year) * 12
              + local_now.month - local_last.month)
    return {
        **base,
        "due": months != 0,
        "status": "complete" if months == 0 else "due",
        "last_recorded_at": latest.isoformat(),
        "months_since_last": months,
    }


def ev_report(entries, root: Path, tariff: float, *, now=None, tz=None):
    tariff = num(tariff, 0, 100)
    _validate_entries(entries, "ev")
    now = datetime.now(timezone.utc) if now is None else now
    tz = ZoneInfo("UTC") if tz is None else tz
    result = {"entries": entries, "intervals": [], "distance_km": None,
              "charged_kwh": None, "kwh_per_100km": None, "cost_eur": None,
              "eur_per_km": None, "eur_per_100km": None, "tariff_eur_kwh": tariff,
              "note": "Zählerdifferenz nahe den Kilometerständen; konstanter Arbeitspreis, keine Verbrauchs- oder Abrechnungsbestätigung.",
              "odometer_reminder": odometer_reminder(entries, now, tz)}
    total_dist = 0
    total_kwh = 0
    valid = 0
    for a, b in zip(entries, entries[1:]):
        dist = b["odometer_km"] - a["odometer_km"]
        energy = ev_energy(root, iso_utc(a["timestamp_utc"]), iso_utc(b["timestamp_utc"]))
        interval = {"start": a["timestamp_utc"], "end": b["timestamp_utc"],
                    "distance_km": dist, **energy}
        result["intervals"].append(interval)
        if energy["charged_kwh"] is not None and dist > 0:
            total_dist += dist
            total_kwh += energy["charged_kwh"]
            valid += 1
    result.update({
        "rated_intervals": valid,
        "unrated_intervals": len(result["intervals"]) - valid,
        "gapped_intervals": sum(i["quality"] == "has_gaps" for i in result["intervals"]),
        "all_recorded_intervals_rated": bool(valid) and valid == len(result["intervals"]),
    })
    if valid:
        result.update({"distance_km": round(total_dist, 1),
                       "charged_kwh": round(total_kwh, 3),
                       "kwh_per_100km": round(total_kwh / total_dist * 100, 2),
                       "cost_eur": round(total_kwh * tariff, 2),
                       "eur_per_km": round(total_kwh * tariff / total_dist, 4),
                       "eur_per_100km": round(total_kwh * tariff / total_dist * 100, 2)})
    return result


def clio_report(entries):
    _validate_entries(entries, "fuel")
    result = {"entries": entries, "distance_km": None, "liters_used": None,
              "liters_per_100km": None, "cost_eur": None,
              "eur_per_km": None, "eur_per_100km": None,
              "full_tank_periods": 0,
              "note": "Volltankmethode: Teilbetankungen innerhalb von Volltank-Intervallen werden mitgerechnet."}
    start = None
    km = 0
    liters = 0
    spent = 0
    for index, entry in enumerate(entries):
        if not entry["full_tank"]:
            continue
        if start is not None and entry["odometer_km"] > entries[start]["odometer_km"]:
            group = entries[start+1:index+1]
            distance = entry["odometer_km"] - entries[start]["odometer_km"]
            km += distance
            liters += sum(e["liters"] for e in group)
            spent += sum(e["liters"] * e["price_eur_l"] for e in group)
            result["full_tank_periods"] += 1
        start = index
    if km > 0:
        result.update({"distance_km": round(km, 1),
                       "liters_used": round(liters, 2),
                       "liters_per_100km": round(liters / km * 100, 2),
                       "cost_eur": round(spent, 2),
                       "eur_per_km": round(spent / km, 4),
                       "eur_per_100km": round(spent / km * 100, 2)})
    return result


def report(path: Path, root: Path, tariff: float, *, now=None, tz=None, view_copy=False):
    db = load_store(path)
    if type(view_copy) is not bool:
        raise ValueError("Invalid view option")
    if view_copy:
        from .snapshots.vehicle_view_copy import validate_historical_entries, wrap_evaluated
        validate_historical_entries(db["ev_odometer"],db["clio_fuel"],now=now,tz=tz)
    result = {"ev": ev_report(db["ev_odometer"], root, tariff, now=now, tz=tz),
              "clio": clio_report(db["clio_fuel"]),
              "read_only_meter": True, "manual_records_local": True}
    return wrap_evaluated(result,now=now,tz=tz) if view_copy else result

def main(argv=None):
    """Report only; never modify the caller's files."""
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path)
    parser.add_argument("meter_directory", type=Path)
    parser.add_argument("--tariff", type=float, required=True)
    parser.add_argument("--timezone", required=True, help="Local IANA time zone for monthly reminder")
    parser.add_argument("--as-of", help="Explicit timezone-aware report time")
    parser.add_argument("--view-copy",action="store_true",help="historical viewer copy, requires explicit --as-of")
    args = parser.parse_args(argv)
    try:
        result = report(args.records, args.meter_directory, args.tariff,
                        now=iso_utc(args.as_of) if args.as_of else None,
                        tz=ZoneInfo(args.timezone),view_copy=args.view_copy)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        parser.exit(2, f"Report unavailable: {type(exc).__name__}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
