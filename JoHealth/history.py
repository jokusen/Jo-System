"""Read-only history from a consistent standalone JoHealth SQLite backup.

Based on the existing dashboard health_history snap/report functions. No
collector, live writer, system commands or new database.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from .snapshot_diagnostics import _number, _counter, _mapping, MAX_SNAPSHOT_AGE

ALLOWED_HOURS=(1,6,24,72,168)
MAX_ROWS=12000
MAX_PAYLOAD=1024*1024


def _object(value):
    return _mapping(value) or {}


def _temp(s,term):
    matches=[v for k,v in _object(s.get("sensors")).items()
             if term in k and k.endswith("_input")]
    return _number(matches[0],-100,250) if len(matches)==1 else None


def _sum_rates(v,group,field):
    items=_object(_object(v.get("rates")).get(group))
    values=[_number(_object(item).get(field),0,1e15) for item in items.values()]
    # Only complete reported groups, never treating a missing entry as zero.
    return sum(values) if values and all(value is not None for value in values) else None


def _sum_events(v,keys):
    kernel=_object(v.get("kernel"))
    vals=[_counter(kernel.get(k)) for k in keys]
    return sum(vals) if all(value is not None for value in vals) else None


def snap(v):
    gpu=_object(v.get("gpu"))
    return {"ts":v.get("ts"),"cpu_pct":_number(v.get("cpu_pct"),0,100),
            "mem_pct":_number(v.get("mem_pct"),0,100),
            "cpu_temp_c":_temp(v,"Package id 0"),"nvme_temp_c":_temp(v,"nvme-pci"),
            "gpu_temp_c":_number(gpu.get("temp_c"),-100,250),
            "gpu_pct":_number(gpu.get("usage_pct"),0,100),
            "gpu_power_w":_number(gpu.get("power_w"),0,1e6),
            "gpu_fan_pct":_number(gpu.get("fan_pct"),0,100),
            "gpu_vram_used_mib":_number(gpu.get("vram_used_mib"),0,1e9),
            "cpu_freq_mhz":_number(_object(_object(v.get("extra")).get("cpu")).get("frequency_mhz"),0,1e7),
            "net_rx_bps":_sum_rates(v,"network","rx_bps"),
            "net_tx_bps":_sum_rates(v,"network","tx_bps"),
            "disk_read_bps":_sum_rates(v,"disk","read_bps"),
            "disk_write_bps":_sum_rates(v,"disk","write_bps"),
            "sata_events":_sum_events(v,("sata_reset","disk_io_error")),
            "pcie_events":_sum_events(v,("pcie_aer",))}


def _unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key]=value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def _point(ts,raw):
    try:
        if not isinstance(raw,str):
            raise ValueError("payload unavailable")
        v=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        if not isinstance(v,dict) or type(v.get("ts")) is not int or v["ts"]!=ts:
            raise ValueError("timestamp mismatch")
    except (ValueError,TypeError,RecursionError):
        return {**snap({"ts":ts}),"quality":"invalid_snapshot"}
    return {**snap(v),"quality":"reported_snapshot"}


def report(hours=24, *, db_path, now):
    """Report only the requested window using a caller-verified backup copy."""
    if type(hours) is not int or hours not in ALLOWED_HOURS:
        raise ValueError("unsupported history window")
    if type(now) is not int or not hours*3600<=now<=253402300799:
        raise ValueError("invalid reference time")
    start=now-hours*3600
    db=Path(db_path).resolve(strict=True)
    if not db.is_file() or any(Path(str(db)+suffix).exists() or Path(str(db)+suffix).is_symlink()
                               for suffix in ("-wal","-shm","-journal")):
        raise ValueError("expected consistent standalone SQLite backup")
    points=[]
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1",uri=True,timeout=1)) as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("PRAGMA trusted_schema=OFF")
        for ts,raw in c.execute("""SELECT ts,CASE WHEN length(CAST(payload AS BLOB)) <= ?
                    THEN payload END FROM samples WHERE ts BETWEEN ? AND ?
                    ORDER BY ts ASC LIMIT ?""",(MAX_PAYLOAD,start,now,MAX_ROWS+1)):
            if len(points)>=MAX_ROWS:
                raise ValueError("history row limit; choose shorter window")
            if type(ts) is not int or not start<=ts<=now or (points and ts<=points[-1]["ts"]):
                raise ValueError("invalid row timestamp")
            points.append(_point(ts,raw))
        # Count recorded alert events in exactly this window. Do not copy
        # private device names, raw details or unbounded alert history.
        alerts={"WARNING":0,"CRITICAL":0}
        for level,count in c.execute("""SELECT level,count(*) FROM alerts
                  WHERE ts BETWEEN ? AND ? AND level IN ('WARNING','CRITICAL')
                  GROUP BY level""",(start,now)):
            alerts[level]=count
    latest=points[-1] if points else None
    age=now-latest["ts"] if latest else None
    invalid=sum(p["quality"]=="invalid_snapshot" for p in points)
    return {"schema":"johealth.history/v1","available":bool(points),
            "hours":hours,"start":start,"end":now,
            "last_sample_ts":latest["ts"] if latest else None,"age_seconds":age,
            "stale":age>MAX_SNAPSHOT_AGE if age is not None else None,
            "latest":latest,"points":points,"invalid_rows":invalid,"alerts":alerts,
            "rates_basis":"complete_reported_group_only",
            "system_health_verified":False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database",type=Path)
    parser.add_argument("--hours",type=int,choices=ALLOWED_HOURS,default=24)
    parser.add_argument("--as-of",type=int,required=True)
    args=parser.parse_args()
    try:
        result=report(args.hours,db_path=args.database,now=args.as_of)
    except (OSError,ValueError,sqlite3.Error):
        print(json.dumps({"available":False,"state":"history_unavailable","system_health_verified":False}))
        return 2
    print(json.dumps(result,allow_nan=False))
    return 0 if result["available"] else 2


if __name__=="__main__":
    raise SystemExit(main())
