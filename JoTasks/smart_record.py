"""Read an already exported SMART attribute record without touching any device."""
import argparse
from dataclasses import dataclass, asdict
from datetime import datetime
import json
import math
from pathlib import Path
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TAIL_LIMIT=8192
MAX_SMART_AGE_SECONDS=3700

@dataclass(frozen=True)
class Health:
    role: str  # explicit ATA/NVMe record format, not a verified device identity
    recorded: int
    unremarkable: bool

def parse_health(role, raw, now, *, timezone):
    if (role not in ("ata","nvme") or type(raw) is not bytes or not raw
            or len(raw)>TAIL_LIMIT or not raw.endswith(b"\n") or raw.count(b"\n")!=1
            or type(now) not in (int,float) or not 0<=now<=2**53-1
            or not math.isfinite(now) or not isinstance(timezone, ZoneInfo)):
        raise ValueError("SMART_RECORD")
    stamp,*fields=raw.decode("ascii").strip().removesuffix(";").split(";")
    if len(stamp)!=19:
        raise ValueError("SMART_CLOCK")
    parsed=datetime.strptime(stamp,"%Y-%m-%d %H:%M:%S")
    # Reject ambiguous/nonexistent local times, rather than guess a DST fold.
    options={int(parsed.replace(tzinfo=timezone,fold=fold).timestamp()) for fold in (0,1)}
    if len(options)!=1:
        raise ValueError("SMART_CLOCK_AMBIGUOUS")
    recorded=options.pop()
    if datetime.fromtimestamp(recorded,timezone).replace(tzinfo=None)!=parsed or not 0<=now-recorded<=MAX_SMART_AGE_SECONDS:
        raise ValueError("SMART_STALE")
    fields=[f.strip() for f in fields]
    ata=role=="ata"
    width=3 if ata else 2
    if len(fields)%width or len(fields)>512 or any(not f for f in fields):
        raise ValueError("SMART_FIELDS")
    keys=fields[::width]
    if not keys or len(set(keys))!=len(keys):
        raise ValueError("SMART_DUPLICATE")
    values=dict(zip(keys,fields[width-1::width]))
    required=("5","197","198","199") if ata else ("critical-warning","media-errors")
    healthy=all(values.get(k)=="0" for k in required)
    if not ata:
        spare=values.get("available-spare","")
        threshold=values.get("available-spare-threshold","")
        if not (spare.isascii() and spare.isdecimal() and len(spare)<=3
                and threshold.isascii() and threshold.isdecimal() and len(threshold)<=3):
            healthy=False
        else:healthy=healthy and 0<=int(threshold)<=int(spare)<=100
    return Health(role,recorded,healthy)


def main(argv=None):
    parser=argparse.ArgumentParser(description="Evaluate a copied single SMART attribute-log record")
    parser.add_argument("record",type=Path)
    parser.add_argument("--format",choices=("ata","nvme"),required=True)
    parser.add_argument("--timezone",required=True,help="IANA timezone of the recording host")
    parser.add_argument("--as-of",type=float,help="optional historical evaluation epoch seconds")
    args=parser.parse_args(argv)
    now=time.time() if args.as_of is None else args.as_of
    rc=0
    try:
        if not args.record.is_file():
            raise ValueError("SMART_RECORD")
        with args.record.open("rb") as stream:
            raw=stream.read(TAIL_LIMIT+1)
        result=asdict(parse_health(args.format,raw,now,timezone=ZoneInfo(args.timezone)))
    except (ValueError,OSError,OverflowError,ZoneInfoNotFoundError):
        result=dict(role=args.format,recorded=None,unremarkable=None)
        rc=2
    result["evaluated_at"]=now if math.isfinite(now) and 0<=now<=2**53-1 else None
    result["historical_evaluation"]=args.as_of is not None
    print(json.dumps(result,sort_keys=True))
    return rc


if __name__=="__main__":
    raise SystemExit(main())
