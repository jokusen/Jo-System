# SPDX-License-Identifier: EUPL-1.2
"""Build a historical JoEnergy Display copy from explicitly selected local archives.

Original dashboard source status, five-minute history and day totals without
a web server, authentication, acquisition, or a live/device action.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from .. import energy_quality
from ..energy_analytics import MAX_CUTOVERS, MAX_SAMPLES, _utc, valid_power
from ..grid_calendar import (MAX_FILES, MeterObservation, _json, _stable_input, calendar_report,
                              load_calibration, read_meter_observations)
from ..grid_summary import _stamp
from ..pv_ac import (MAX_INPUT_BYTES, MAX_LINE, MAX_RECORDS, day_pv_report)

ROLES=("house","ev","lab")
ZONE="Europe/Berlin"
MAX_OUTPUT=2*1024*1024
FRESH_SECONDS=60


def _pairs(rows):
    return [(row.stamp,row.watts) for row in rows]


def _selected(meters, now):
    if not isinstance(meters,dict) or not set(meters)<=set(ROLES):
        raise ValueError("invalid source roles")
    result={}; total=0
    for role in ROLES:
        rows, changes = meters.get(role, ([], ()))
        clean=[]; previous=None
        for row in rows:
            total+=1
            if total>MAX_SAMPLES or not isinstance(row,MeterObservation):
                raise ValueError("invalid observation or limit")
            stamp=_utc(row.stamp)
            if previous is not None and stamp<=previous:
                raise ValueError("invalid observation ordering")
            previous=stamp
            if previous<=now:
                clean.append(row)
        cutovers=[]
        for i, stamp in enumerate(changes):
            stamp=_utc(stamp)
            if i>=MAX_CUTOVERS or (cutovers and stamp<=cutovers[-1]):
                raise ValueError("invalid cutovers")
            cutovers.append(stamp)
        result[role]=(clean,tuple(t for t in cutovers if t<=now))
    return result


def current_reading(rows, now):
    if not rows:
        return {"available":False,"online":False,"fresh":False,"power_w":None}
    row=rows[-1]
    age=(now-row.stamp).total_seconds()
    return {"available":True,"online":row.online,"fresh":0<=age<=FRESH_SECONDS,
            "age_seconds":age,"observed_at":row.stamp.isoformat(),"power_w":row.watts,
            "calibration_valid":row.calibration_valid,
            "phases":{name:{"power_w":value} for name,value in zip(("a","b","c"),row.phase_watts)}}


def _day_counters(rows, changes, now):
    """Original first/last counter approach, refusing observed ambiguity.

    Never convert a missing sample or a counter reset into a valid zero.
    """
    local=now.astimezone(ZoneInfo(ZONE))
    start=local.replace(hour=0,minute=0,second=0,microsecond=0,fold=0).astimezone(timezone.utc)
    selected=[r for r in rows if start<=r.stamp<=now]
    result={"sample_count":len(selected),"import_kwh":None,"export_kwh":None,
            "from":None,"to":None,"billing_grade":False,"method":"observed_counter_difference"}
    windows=[]
    for field,counter in (("import_kwh","import_wh"),("export_kwh","export_wh")):
        direction=field.removesuffix("_kwh")
        result[direction+"_from"]=result[direction+"_to"]=None
        def good(row):
            return row.online is True and getattr(row,counter) is not None
        indices=[i for i,r in enumerate(selected) if good(r)]
        if len(indices)<2:continue
        series=selected[indices[0]:indices[-1]+1]
        first,last=series[0],series[-1]
        if (not all(good(r) for r in series) or any(first.stamp<t<=last.stamp for t in changes)):
            continue
        values=[getattr(r,counter) for r in series]
        if all(a<=b for a,b in zip(values,values[1:])):
            result[field]=round((values[-1]-values[0])/1000,3)
            window=(first.stamp.isoformat(),last.stamp.isoformat())
            result[direction+"_from"],result[direction+"_to"]=window
            windows.append(window)
    if windows and all(w==windows[0] for w in windows):
        result["from"],result["to"]=windows[0]
    return result


def _history(meters, now, gap):
    """Mean of samples in original UTC five-minute buckets, explicit gaps."""
    start=now-timedelta(hours=24)
    first=math.ceil(start.timestamp()/300)*300
    last=math.floor(now.timestamp()/300)*300
    chart={t:{"time":datetime.fromtimestamp(t,timezone.utc).isoformat()} for t in range(first,last+1,300)}
    for role,(rows,changes) in meters.items():
        sums={};tainted=set();previous=None
        def taint(a,b):
            lo=max(first,math.floor(a/300)*300)
            hi=min(last,math.floor(b/300)*300)
            tainted.update(range(lo,hi+1,300))
        for change in changes:
            if start<=change<=now:taint(change.timestamp(),change.timestamp())
        for row in rows:
            if row.stamp<start:continue
            t=row.stamp.timestamp();bucket=math.floor(t/300)*300
            if previous is not None and t-previous>gap:taint(previous,t)
            previous=t
            if not valid_power(row.watts):taint(t,t);continue
            if bucket in chart:
                total,count=sums.get(bucket,(0.,0))
                sums[bucket]=(total+row.watts,count+1)
        for t, item in chart.items():
            total,count=sums.get(t,(0.,0))
            item[role+"_w"]=round(total/count,1) if count and t not in tainted else None
    return list(chart.values()) if any(v[k+"_w"] is not None for v in chart.values() for k in ROLES) else []


def _heating(report, now):
    if report is None:return {"meter":{"active_power_w":None}}
    if (not isinstance(report,dict) or report.get("source")!="historical_receive_only_capture"
            or _stamp(report.get("as_of"))!=now or not isinstance(report.get("meter"),dict)):
        raise ValueError("heating report at the same historical reference required")
    raw=report["meter"].get("active_power_w")
    value=None
    if isinstance(raw,dict) and raw.get("units")=="W" and valid_power(raw.get("value")):
        observed=_stamp(raw.get("observed_at"))
        if observed>now:raise ValueError("future heating observation")
        age=(now-observed).total_seconds()
        # The passive decoder explicitly has no confirmed register meaning.
        value={"value":raw["value"],"confirmed":False,"fresh":raw.get("fresh") is True and age<=60,
               "observed_at":observed.isoformat(),"age_seconds":age}
    return {"meter":{"active_power_w":value}}


def build_copy(meters, as_of, *, pv_rows=None, heating_report=None, tariff=None, pv_rated_w=None, gap=60,
               pv_gap=60):
    """Return only the fields of the historical local display contract."""
    now=_utc(as_of)
    if pv_rated_w is not None and (type(pv_rated_w) not in (int,float) or not 0<pv_rated_w<=100000):
        raise ValueError("invalid explicit PV rating")
    if type(pv_gap) not in (int,float) or not 1<=pv_gap<=60:
        raise ValueError("invalid PV gap")
    meters=_selected(meters,now)
    house,changes=meters["house"]
    grid=calendar_report(_pairs(house),now,zone=ZONE,period="day",cutovers=changes,tariff=tariff,gap=gap)
    readings={role:current_reading(rows,now) for role,(rows,_) in meters.items()}
    quality=energy_quality.evaluate(readings)
    for role, reading in readings.items():
        if reading["available"] and reading["online"] and reading["power_w"] is None:
            quality["issues"].append({"source":role,"code":"invalid_power","message":"Keine gültige Rohleistung"})
    quality["warning_count"]=len(quality["issues"]);quality["ok"]=not quality["issues"]
    solar=day_pv_report(pv_rows or (),now.isoformat(),ZONE,max_gap_seconds=pv_gap,respect_sample_period=True)
    pv=solar["last_sample"] or {"online":False,"fresh":False,"ac_power_w":None}
    pv=dict(pv,available=solar["last_sample"] is not None)
    if not pv["fresh"]:pv["ac_power_w"]=None
    return {"schema":"joenergy.display-copy/v1","as_of":now.isoformat(),"pv_rated_w":pv_rated_w,
            "status":{"readings":readings,"quality":quality,"solar":pv,"tariff_eur_per_kwh":tariff,
                      "read_only":True},
            "solar":{k:solar[k] for k in ("generation_kwh","coverage_percent","complete","billing_grade")},
            "history":{"today":{"house":grid["days"][0],
                **{role:_day_counters(*meters[role],now) for role in ("ev","lab")}},
                "history":_history(meters,now,gap)},
            "heating":_heating(heating_report,now),"provenance_verified":False,
            "live_verified":False,"control_enabled":False}


def _pv_records(paths, source_id, unlabelled):
    if not paths or len(paths)>MAX_FILES or (unlabelled and source_id is not None) or (
            not unlabelled and (not isinstance(source_id,str) or not source_id.strip() or len(source_id)>256)):
        raise ValueError("explicit PV source required")
    rows=[]; size=lines=0
    for path in paths:
        with _stable_input(path,MAX_INPUT_BYTES) as src:
            while raw:=src.readline(MAX_LINE+1):
                size+=len(raw);lines+=1
                if size>MAX_INPUT_BYTES or lines>MAX_RECORDS or len(raw)>MAX_LINE:
                    raise ValueError("PV input limit")
                if not raw.strip():continue
                row=_json(raw)
                if (not isinstance(row,dict) or (unlabelled and "source_id" in row)
                        or (not unlabelled and row.get("source_id")!=source_id)):
                    raise ValueError("PV source mismatch")
                rows.append(row)
    return rows


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    for role in ROLES:
        parser.add_argument("--"+role,nargs="+",type=Path)
        parser.add_argument("--"+role+"-id")
    parser.add_argument("--legacy-house-copy",action="store_true")
    parser.add_argument("--calibration",type=Path)
    parser.add_argument("--pv",nargs="+",type=Path)
    parser.add_argument("--pv-source-id")
    parser.add_argument("--pv-unlabelled-copy",action="store_true")
    parser.add_argument("--pv-rated-w",type=float)
    parser.add_argument("--pv-gap",type=float,default=60)
    parser.add_argument("--heating-report",type=Path)
    parser.add_argument("--as-of",required=True)
    parser.add_argument("--tariff",type=float)
    parser.add_argument("--max-gap",type=float,default=60)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        if not any((args.house,args.ev,args.lab,args.pv,args.heating_report)):
            raise ValueError("choose a source copy")
        meters={};total=0
        for role in ROLES:
            paths=getattr(args,role);source_id=getattr(args,role+"_id")
            legacy=role=="house" and args.legacy_house_copy
            if paths:
                if role=="house" and args.calibration is None:raise ValueError("house calibration required")
                calibration=load_calibration(args.calibration) if role=="house" else None
                meters[role]=read_meter_observations(paths,calibration,role=role,source_id=source_id,legacy_house_copy=legacy)
                total+=len(meters[role][0])
                if total>MAX_SAMPLES:raise ValueError("meter sample limit")
            elif source_id is not None or legacy or (role=="house" and args.calibration is not None):
                raise ValueError("source options without archive")
        if not args.pv and (args.pv_source_id is not None or args.pv_unlabelled_copy):
            raise ValueError("PV options without archive")
        pv=_pv_records(args.pv,args.pv_source_id,args.pv_unlabelled_copy) if args.pv else None
        heat=None
        if args.heating_report:
            with _stable_input(args.heating_report,MAX_OUTPUT) as source:
                heat=_json(source.read(MAX_OUTPUT+1))
        report=build_copy(meters,_stamp(args.as_of),pv_rows=pv,heating_report=heat,tariff=args.tariff,
                          pv_rated_w=args.pv_rated_w,gap=args.max_gap,pv_gap=args.pv_gap)
        report["source_selection"]={
            role: ("explicit_unverified_legacy_house_copy" if role=="house" and args.legacy_house_copy
                   else "hash_checked_descriptor" if meters.get(role,((),()))[0] else "not_verified_or_not_selected")
            for role in ROLES}
        report["source_selection"]["pv"]=("explicit_unlabelled_copy" if args.pv_unlabelled_copy
            else "explicit_source_label" if args.pv else "not_selected")
        blob=json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2).encode("utf-8")
        if len(blob)>MAX_OUTPUT:raise ValueError("display copy too big")
        flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_BINARY",0)
        with os.fdopen(os.open(args.output,flags,0o600),"wb") as target:target.write(blob)
    except (OSError,ValueError,TypeError,OverflowError,RecursionError,KeyError):
        print("Display copy cannot be evaluated or written.",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":raise SystemExit(main())
