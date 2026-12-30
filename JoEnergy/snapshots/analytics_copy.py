# SPDX-License-Identifier: EUPL-1.2
"""Original monthly, weekly and 24-hour load dashboard reports from local copies.

Reads a selected historical household-net-power archive through the existing
calibrated reader. No server, acquisition, device controls or price defaults.
"""
from __future__ import annotations

import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import sys

from ..energy_analytics import MAX_CUTOVERS, MAX_SAMPLES, _utc
from ..grid_calendar import calendar_report, load_calibration, read_samples
from ..grid_summary import _stamp
from ..load_insights import analyze_load

MAX_OUTPUT=2*1024*1024


def build_copy(samples, as_of, *, zone, tariff=None, cutovers=(), gap=60):
    """Reuse the public evaluators, bound to one source and historical time."""
    now=_utc(as_of)
    rows=[]
    previous=None
    for i,(stamp,watts) in enumerate(samples):
        stamp=_utc(stamp)
        if i>=MAX_SAMPLES or (previous is not None and stamp<=previous):
            raise ValueError("invalid sample order or limit")
        previous=stamp
        if stamp<=now:rows.append((stamp,watts))
    changes=[]
    previous=None
    for i,stamp in enumerate(cutovers):
        stamp=_utc(stamp)
        if i>=MAX_CUTOVERS or (previous is not None and stamp<=previous):
            raise ValueError("invalid cutover order or limit")
        previous=stamp
        if stamp<=now:changes.append(stamp)
    month=calendar_report(rows,now,zone=zone,period="month",cutovers=changes,tariff=tariff,gap=gap)
    week=calendar_report(rows,now,zone=zone,period="week",cutovers=changes,tariff=tariff,gap=gap)
    load=analyze_load(rows,now-timedelta(hours=24),now,max_gap_seconds=gap,cutovers=changes)
    return {"schema":"joenergy.analytics-copy/v1","as_of":now.isoformat(),
            "timezone":zone,"source_selection":"explicit_local_samples",
            "month":month,"week":week,"load":load,"max_gap_seconds":gap,
            "provenance_verified":False,"live_verified":False,"control_enabled":False}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",nargs="+",type=Path)
    selection=parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--source-id")
    selection.add_argument("--legacy-house-copy",action="store_true")
    parser.add_argument("--calibration",required=True,type=Path)
    parser.add_argument("--as-of",required=True)
    parser.add_argument("--timezone",required=True)
    parser.add_argument("--tariff",type=float)
    parser.add_argument("--max-gap",type=float,default=60)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args(argv)
    try:
        now=_stamp(args.as_of)
        rows,changes=read_samples(args.archive,load_calibration(args.calibration),
                                  source_id=args.source_id,legacy_house_copy=args.legacy_house_copy)
        result=build_copy(rows,now,zone=args.timezone,tariff=args.tariff,cutovers=changes,gap=args.max_gap)
        result["source_selection"]=("explicit_unverified_legacy_house_copy" if args.legacy_house_copy
                                    else "hash_checked_house_main" if rows else "empty_selected_house_archive")
        blob=json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2).encode("utf-8")
        if len(blob)>MAX_OUTPUT:raise ValueError("analytics copy too large")
        flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_BINARY",0)
        with os.fdopen(os.open(args.output,flags,0o600),"wb") as target:target.write(blob)
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
        print("Analytics copy cannot be evaluated or written.",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":raise SystemExit(main())
