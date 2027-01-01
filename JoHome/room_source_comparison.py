# SPDX-License-Identifier: EUPL-1.2
"""Bounded read-only comparison of local gateway receipts and cloud polls.

Uses one existing Health archive. No live queries, cutover, calibration claim,
raw sensor value export, extrapolation or physical sample time verification.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import statistics
import sys

from JoHealth.room_history_writer import ROOMS, LOCAL_SCHEMA, SCHEMA
from JoHome.shelly_inventory import MAX_AGE_SECONDS
from JoHome.temperature_history import cloud_room_point, local_room_point, json_object, MAX_ROWS

MAX_WINDOW=86400
MATCH_SECONDS=300
# Stored rows can follow the receipt or cloud poll by up to 600 seconds.
ROW_LOOKAHEAD=max(600,MAX_AGE_SECONDS)
MAX_TIMESTAMP=253402300799
TEMPERATURE="temperature_c"
ENVIRONMENT_FIELDS=(TEMPERATURE,"humidity_percent","battery_percent")


def _bounds(start,end):
    if (type(start) is not int or type(end) is not int or not 0<=start<end<=MAX_TIMESTAMP
            or end-start>MAX_WINDOW):
        raise ValueError("Explicit interval of at most 24 hours required")


def _state(data,schema):
    if data is None:
        return None
    state=data.get("state") if data.get("schema")==schema else None
    accepted={"not_due","unavailable","partial","invalid_poll_time","repeated_poll","invalid_room","incomplete",
              "local_ok_age_unverified" if schema==LOCAL_SCHEMA else "cloud_ok_age_unverified"}
    return state if isinstance(state,str) and state in accepted else "invalid"


def _source_record(data,schema,ts,name):
    if data is None or data.get("schema")!=schema:
        return None,None
    return (local_room_point if schema==LOCAL_SCHEMA else cloud_room_point)(data,name,ts)


def _remember(points,conflicts,stamp,value):
    if stamp in conflicts:return
    if stamp in points and points[stamp]!=value:
        conflicts.add(stamp);del points[stamp]
    else:
        points[stamp]=value


def _coverage(stamps,start,end):
    ordered=sorted(stamps)
    return len({int((t-start)//3600) for t in ordered if t<end}), max(b-a for a,b in zip([start]+ordered, ordered+[end]))


def _matched(local,cloud,metric=TEMPERATURE):
    """Chronological nearest poll within tolerance; use each exactly once."""
    right=sorted(cloud.items()); j=0; differences=[]; distances=[]
    for t,value in sorted(local.items()):
        while j<len(right) and right[j][0]<t-MATCH_SECONDS:j+=1
        if j==len(right):break
        if right[j][0]>t+MATCH_SECONDS:continue
        while j+1<len(right) and abs(right[j+1][0]-t)<abs(right[j][0]-t) and right[j+1][0]<=t+MATCH_SECONDS:j+=1
        distances.append(abs(right[j][0]-t));differences.append(abs(right[j][1]-value));j+=1
    suffix="c" if metric==TEMPERATURE else "percent_points"
    return {"matched_pairs":len(differences),
            "median_abs_difference_"+suffix:round(statistics.median(differences),3) if differences else None,
            "max_abs_difference_"+suffix:round(max(differences),3) if differences else None,
            "max_time_separation_seconds":max(distances) if distances else None}


def _metric_value(data,schema,name,temperature,metric):
    if metric==TEMPERATURE:
        return temperature
    rooms=data.get("rooms")
    row=rooms.get(name) if isinstance(rooms,dict) else None
    if not isinstance(row,dict) or row.get("online") is not True:
        return None
    if schema==SCHEMA and row.get("quality")!="cloud_polled_age_unverified":
        return None
    value=row.get(metric)
    return value if type(value) in (int,float) and 0<=value<=100 else None


def _summarize_many(rows,*,start,end,metrics):
    _bounds(start,end)
    sources={m:{key:{room:{} for room in ROOMS} for key in ("local","cloud")} for m in metrics}
    conflicts={m:{key:{room:set() for room in ROOMS} for key in ("local","cloud")} for m in metrics}
    valid={m:{key:Counter() for key in ("local","cloud")} for m in metrics}
    states={key:Counter() for key in ("local","cloud")};previous=None
    for index,(ts,cdata,ldata) in enumerate(rows):
        if (index>=MAX_ROWS or type(ts) not in (int,float) or not start-60<=ts<=end+ROW_LOOKAHEAD
                or not math.isfinite(ts) or (previous is not None and ts<=previous)):
            raise ValueError("Archive row range/order/limit")
        previous=ts
        for key,data,schema in (("cloud",cdata,SCHEMA),("local",ldata,LOCAL_SCHEMA)):
            if data is not None and not isinstance(data,dict):data={}
            state=_state(data,schema)
            if start<=ts<end and state is not None:
                states[key][state]+=1
            if state is None or state=="not_due":continue
            for name in ROOMS:
                stamp,temperature=_source_record(data,schema,ts,name)
                if stamp is None or not start<=stamp<end:continue
                for metric in metrics:
                    value=_metric_value(data,schema,name,temperature,metric)
                    if value is None:continue
                    valid[metric][key][name]+=1
                    _remember(sources[metric][key][name],conflicts[metric][key][name],stamp,value)
    reports={}
    for metric in metrics:
        result={"schema":"johome.room-source-comparison/v1" if metric==TEMPERATURE else "johome.room-percent-comparison/v1",
                "start":start,"end":end,"retrospective_receipt_attribution":True,
                "matching_method":"one_to_one_nearest_chronological","max_match_seconds":MATCH_SECONDS,
                "local_states":dict(states["local"]),"cloud_states":dict(states["cloud"]),
                "local_attempts":sum(v for k,v in states["local"].items() if k!="not_due"),
                "cloud_attempts":sum(v for k,v in states["cloud"].items() if k!="not_due"),
                "rooms":{},"physical_sample_time_verified":False,"cutover_authorized":False,"control_enabled":False}
        if metric!=TEMPERATURE:result["metric"]=metric
        for room in ROOMS:
            local,cloud=sources[metric]["local"][room],sources[metric]["cloud"][room]
            local_hours,local_gap=_coverage(local,start,end);cloud_hours,cloud_gap=_coverage(cloud,start,end)
            result["rooms"][room]=dict(local_valid_observations=valid[metric]["local"][room],local_distinct_receipts=len(local),
                local_conflicting_receipts=len(conflicts[metric]["local"][room]),local_hours_with_receipt=local_hours,
                local_max_gap_seconds=local_gap,cloud_valid_polls=valid[metric]["cloud"][room],cloud_distinct_polls=len(cloud),
                cloud_conflicting_polls=len(conflicts[metric]["cloud"][room]),cloud_hours_with_poll=cloud_hours,
                cloud_max_gap_seconds=cloud_gap,**_matched(local,cloud,metric))
        reports[metric]=result
    return reports


def summarize(rows,*,start,end):
    """Preserve the original temperature comparison and output contract."""
    return _summarize_many(rows,start=start,end=end,metrics=(TEMPERATURE,))[TEMPERATURE]


def summarize_environment(rows,*,start,end):
    """Compare stored temperature, humidity and battery in one bounded row pass.

    Each metric has independent validity, duplicate/conflict counts and nearest
    matching; percentage differences are percentage points, not relative percent.
    Local reception time and cloud poll time are not physical sample times.
    """
    reports=_summarize_many(rows,start=start,end=end,metrics=ENVIRONMENT_FIELDS)
    return {"schema":"johome.room-environment-comparison/v1","start":start,"end":end,"metrics":reports,
            "physical_sample_time_verified":False,"cutover_authorized":False,"control_enabled":False}


def read_copy(db,*,start,end,environment=False):
    """Use a consistent standalone SQLite backup; not a running writer."""
    _bounds(start,end)
    if type(environment) is not bool:raise ValueError("Explicit environment selection required")
    db=Path(db).resolve(strict=True)
    if not db.is_file() or any(Path(str(db)+suffix).exists() or Path(str(db)+suffix).is_symlink() for suffix in ('-wal','-shm','-journal')):
        raise ValueError("Expected standalone archive without sidecars")
    try:
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro&immutable=1',uri=True,timeout=1)) as c:
            c.execute('PRAGMA query_only=ON');c.execute('PRAGMA trusted_schema=OFF')
            rows=c.execute("""
             SELECT ts,
               CASE WHEN json_valid(payload) THEN json_extract(payload,'$.room_climate') END,
               CASE WHEN json_valid(payload) THEN json_type(payload,'$.room_climate_local') END,
               CASE WHEN json_valid(payload) THEN json_extract(payload,'$.room_climate_local') END
             FROM samples WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT ?
            """,(start-60,end+ROW_LOOKAHEAD,MAX_ROWS+1))
            def decoded():
                for ts,primary,shadow_type,shadow in rows:
                    p=json_object(primary)
                    cloud=p if p.get('schema')==SCHEMA else None
                    local=json_object(shadow) if shadow_type is not None else p if p.get('schema')==LOCAL_SCHEMA else None
                    yield ts,cloud,local
            return (summarize_environment if environment else summarize)(decoded(),start=start,end=end)
    except (sqlite3.Error,OSError,TypeError,OverflowError,RecursionError) as exc:
        raise RuntimeError("Archive comparison unavailable") from exc


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('database',type=Path);p.add_argument('--start',type=int,required=True);p.add_argument('--end',type=int,required=True)
    p.add_argument("--environment",action="store_true",help="Include humidity and battery aggregate comparisons")
    a=p.parse_args(argv)
    try:print(json.dumps(read_copy(a.database,start=a.start,end=a.end,environment=a.environment),allow_nan=False))
    except (ValueError,RuntimeError,OSError) as exc:
        print('Room source comparison unavailable: '+type(exc).__name__,file=sys.stderr);return 2
    return 0

if __name__=='__main__':raise SystemExit(main())
