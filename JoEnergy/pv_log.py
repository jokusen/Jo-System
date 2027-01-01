"""Summarize an existing JoEnergy PV JSONL export without connecting to a device."""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
from typing import Iterable

from .pv_ac import PV_SCHEMA, MEASUREMENT, pv_value, _unique_pairs, _invalid_constant
from .pv_journal import _stamp as journal_stamp, JournalDenied


def summarize(lines: Iterable[str]) -> dict:
    report = {
        "records": 0, "valid": 0, "missing": 0, "zero_w": 0,
        "peak_w": None, "last_valid_w": None, "last_valid_utc": None,
    }
    previous = None
    source = None
    for n, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
            if not isinstance(row, dict):
                raise ValueError("JSON-Objekt erwartet")
            raw = row["observed_at_utc"]
            if not isinstance(raw, str) or "T" not in raw:
                raise ValueError("ISO-Zeitstempel erwartet")
            stamp = datetime.fromisoformat(raw.removesuffix("Z") + "+00:00" if raw.endswith("Z") else raw)
            if stamp.tzinfo is None:
                raise ValueError("Zeitzone fehlt")
            stamp = stamp.astimezone(timezone.utc)
            if previous is not None and stamp <= previous:
                raise ValueError("Zeitstempel muss aufsteigend und eindeutig sein")
            power = row["ac_power_w"]
            identity = row.get("source_id")
            if "source_id" in row and (not isinstance(identity,str) or not identity.strip() or len(identity)>256):
                raise ValueError("ungültige PV-Quelle")
            if previous is not None and identity != source:
                raise ValueError("unterschiedliche PV-Quellen")
            if "read_only" in row:
                # The actual persistent capture journal has stricter fields,
                # cadence and power bounds than older generic exports.
                if len(raw)>64:
                    raise ValueError("ungültiger Journal-Zeitstempel")
                journal_stamp(dict(row, observed_at_utc=raw[:-1]+"+00:00" if raw.endswith("Z") else raw))
            if "schema" in row and (row["schema"]!=PV_SCHEMA or type(row.get("online")) is not bool):
                raise ValueError("ungültiges PV-Schema")
            if "measurement" in row and row["measurement"]!=MEASUREMENT:
                raise ValueError("keine PV-Erzeugungsmessung")
            if "sample_period_seconds" in row and (type(row["sample_period_seconds"]) is not int
                                                    or not 1<=row["sample_period_seconds"]<=900):
                raise ValueError("ungültige PV-Abtastperiode")
            if "online" in row:
                if type(row["online"]) is not bool or row["online"] != (power is not None):
                    raise ValueError("widersprüchlicher Online-Status und Leistungswert")
                if power is not None and pv_value(row) is None:
                    raise ValueError("ungültige PV-Erzeugungsleistung")
            if power is not None and (
                type(power) not in (int, float) or not math.isfinite(power) or power < 0
            ):
                raise ValueError("ac_power_w muss null oder eine endliche, nicht negative Zahl sein")
        except (ValueError, KeyError, OverflowError, TypeError, RecursionError, JournalDenied) as exc:
            raise ValueError(f"Zeile {n}: {exc}") from exc
        previous = stamp
        source = identity
        report["records"] += 1
        if power is None:
            report["missing"] += 1
            continue
        report["valid"] += 1
        report["zero_w"] += int(power == 0)
        if report["peak_w"] is None or power > report["peak_w"]:
            report["peak_w"] = power
        report["last_valid_w"] = power
        report["last_valid_utc"] = stamp.isoformat().replace("+00:00", "Z")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Gespeichertes PV-Protokoll nur lokal auswerten.")
    parser.add_argument("protokoll", type=Path)
    args = parser.parse_args()
    try:
        with args.protokoll.open(encoding="utf-8-sig") as file:
            report = summarize(file)
    except (OSError, ValueError) as exc:
        print(f"Auswertung abgebrochen: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
