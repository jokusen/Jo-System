"""JoEnergy normalized PV AC generation, on existing local JSONL copies only."""
from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .energy_analytics import integrate_pv

PV_SCHEMA = "joenergy.pv-ac/v1"
MEASUREMENT = "ac_generation"


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def pv_value(record: dict) -> float | None:
    """AC generated watts: 0 means measured zero, invalid means unavailable."""
    power = record.get("ac_power_w")
    if record.get("online") is not True or type(power) not in (float, int):
        return None
    try:
        good = math.isfinite(power) and 0 <= power <= 100000
    except OverflowError:
        good = False
    return float(power) if good else None



MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_LINE = 128 * 1024
MAX_RECORDS = 100_000


def day_pv_report(records, as_of, tz, *, max_gap_seconds=60, respect_sample_period=False):
    """Integrate AC output over the elapsed local day, not the grid meter."""
    now = parse_time(as_of)
    if (now is None or type(max_gap_seconds) not in (int,float) or not 1<=max_gap_seconds<=1200
            or type(respect_sample_period) is not bool or (respect_sample_period and max_gap_seconds>60)):
        raise ValueError("invalid report time or gap threshold")
    tz = ZoneInfo(tz)
    local = now.astimezone(tz)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0, fold=0).astimezone(timezone.utc)
    rows = []
    changes = []
    previous_mode = None
    previous = None
    last = None
    later = 0
    source = None
    for i, record in enumerate(records):
        if i >= MAX_RECORDS or not isinstance(record,dict) or record.get("schema")!=PV_SCHEMA:
            raise ValueError("invalid PV schema or row count")
        stamp = parse_time(record.get("observed_at_utc"))
        if stamp is None or (previous is not None and stamp<=previous):
            raise ValueError("invalid or non-increasing observation time")
        if type(record.get("online")) is not bool or "ac_power_w" not in record:
            raise ValueError("missing observation field")
        if "measurement" in record and record["measurement"]!=MEASUREMENT:
            raise ValueError("not inverter AC generation")
        # Never combine declared different sources. An unlabelled stream
        # still needs independently established source identity.
        identity = record.get("source_id")
        if "source_id" in record and (not isinstance(identity,str) or not identity.strip() or len(identity)>256):
            raise ValueError("invalid PV source")
        if i and identity!=source:
            raise ValueError("mixed PV sources")
        source = identity
        previous = stamp
        if stamp>now:
            later+=1
            continue
        watts = pv_value(record)
        periodic = False
        if respect_sample_period and "sample_period_seconds" in record:
            seconds = record["sample_period_seconds"]
            if type(seconds) is not int or not 1<=seconds<=900:
                raise ValueError("invalid PV sample period")
            periodic = seconds==900
        last = stamp,watts,record["online"],periodic
        if start<=stamp:
            if respect_sample_period and rows:
                delta=(stamp-rows[-1][0]).total_seconds()
                if delta>max_gap_seconds and not (periodic and previous_mode):
                    changes.append(stamp)
                    if len(changes)>4096:raise ValueError("too many PV period gaps")
            rows.append((stamp,watts))
            previous_mode=periodic
    if now==start:
        result = dict(import_kwh=None,coverage_percent=0.0,covered_minutes=0.0,
                      elapsed_minutes=0.0,sample_count=sum(w is not None for _,w in rows),
                      gap_count=0,invalid_sample_count=sum(w is None for _,w in rows),
                      complete=False)
    else:
        result = integrate_pv(rows,start,now,max_gap_seconds=930 if respect_sample_period else max_gap_seconds,cutovers=changes)
    status = None
    if last:
        stamp, watts, online, periodic = last
        age = (now-stamp).total_seconds()
        status = {"observed_at":stamp.isoformat(),"age_seconds":age,
                  "ac_power_w":watts if not periodic else None,"online":online,
                  "fresh":not periodic and age<=60 and online and watts is not None}
        if respect_sample_period:
            status["last_sample_ac_power_w"]=watts if periodic and 0<=age<=930 else None
            status["periodic"]=periodic
    return {
        "date":local.date().isoformat(),"as_of":now.isoformat(),
        "start":start.isoformat(),"timezone":str(tz),
        "generation_kwh":result["import_kwh"],
        "coverage_percent":result["coverage_percent"],
        "covered_minutes":result["covered_minutes"],
        "elapsed_minutes":result["elapsed_minutes"],
        "sample_count":result["sample_count"],
        "gap_count":result["gap_count"],
        "invalid_sample_count":result["invalid_sample_count"],
        "complete":result["complete"],
        "max_gap_seconds":max_gap_seconds,
        "last_sample":status,"later_records_excluded":later,
        "billing_grade":False,"measurement":MEASUREMENT,
        "live_verified":False,"control_enabled":False,
    }


def _unique_pairs(pairs):
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key]=value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def _records(paths):
    total = lines = 0
    for path in paths:
        if not path.is_file():
            raise ValueError("regular input file required")
        with path.open("rb") as stream:
            while raw := stream.readline(MAX_LINE+1):
                total+=len(raw); lines+=1
                if total>MAX_INPUT_BYTES or len(raw)>MAX_LINE or lines>MAX_RECORDS:
                    raise ValueError("input limit exceeded")
                if raw.strip():
                    # A corrupt record is not silently removed from the time series.
                    yield json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs",type=Path,nargs="+")
    parser.add_argument("--as-of",required=True)
    parser.add_argument("--timezone",required=True)
    parser.add_argument("--max-gap-seconds",type=float,default=60)
    args = parser.parse_args()
    try:
        if len(args.logs)>8:
            raise ValueError("too many input files")
        report = day_pv_report(_records(args.logs),args.as_of,args.timezone,
                               max_gap_seconds=args.max_gap_seconds)
        print(json.dumps(report,ensure_ascii=False,allow_nan=False))
    except (OSError,ValueError,TypeError,UnicodeError,OverflowError,RecursionError,ZoneInfoNotFoundError):
        print("Invalid or unavailable PV log or report parameters.",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
