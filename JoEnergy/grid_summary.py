"""Read corrected, phase-netted power samples from a local JSON copy."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import stat
import sys
from .energy_analytics import integrate_grid, parse_utc, MAX_SAMPLES, MAX_CUTOVERS
from .load_insights import analyze_load

MAX_INPUT = 32 * 1024 * 1024


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def _stamp(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 35:
        raise ValueError("invalid timestamp")
    return parse_utc(value)


def summarize(data):
    if not isinstance(data, dict) or set(data) not in (
            {"start","end","samples","cutovers"},
            {"start","end","samples","cutovers","max_gap_seconds"}):
        raise ValueError("invalid input schema")
    start, end = _stamp(data["start"]), _stamp(data["end"])
    raw = data["samples"]
    if not isinstance(raw, list) or len(raw)>MAX_SAMPLES:
        raise ValueError("invalid samples")
    rows=[]
    for row in raw:
        if not isinstance(row, dict) or set(row)!={"ts","power_w"}:
            raise ValueError("invalid sample")
        rows.append((_stamp(row["ts"]),row["power_w"]))
    raw_cutovers=data["cutovers"]
    if not isinstance(raw_cutovers,list) or len(raw_cutovers)>MAX_CUTOVERS:
        raise ValueError("invalid cutovers")
    cutovers=[_stamp(x) for x in raw_cutovers]
    gap=data.get("max_gap_seconds",60)
    return {"energy":integrate_grid(rows,start,end,max_gap_seconds=gap,cutovers=cutovers),
            "load":analyze_load(rows,start,end,max_gap_seconds=gap,cutovers=cutovers),
            "max_gap_seconds":gap,"controls_affected":False}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    args=parser.parse_args(argv)
    try:
        if args.snapshot.is_symlink() or not stat.S_ISREG(args.snapshot.stat().st_mode):
            raise ValueError("regular input required")
        with args.snapshot.open("rb") as source:
            raw=source.read(MAX_INPUT+1)
        if len(raw)>MAX_INPUT:
            raise ValueError("input too large")
        result=summarize(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                                    parse_constant=_invalid_constant))
        output=json.dumps(result,allow_nan=False,indent=2)
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        print("Grid summary input cannot be evaluated.",file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
