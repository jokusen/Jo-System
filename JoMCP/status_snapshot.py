"""JoMCP aggregate status schema and offline exporter from trusted private copies.

Adapted from JoTasks tools/jomcp_status_export.py and jomcp_status_refresh.py.
This public entry point never starts a service, opens a live job database by
default, accesses Drive, dispatches tasks or interprets a grant as permission.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import time

SCHEMA = "jomcp-status-v1"
TASK_STATES = ("queued","running","done","failed","paused","cancelled")
DATA_STATES = ("READY","RUNNING","CONTINUE","DONE","RETRY","WAIT_MEDIA",
               "WAIT_APPROVAL","WAIT_PROOF","WAIT_RESOURCES")
SERVICES = ("jotasks","jocontrol","health","jodata_timer")
SERVICE_STATES = {"active","inactive","activating","deactivating","failed",
                  "reloading","maintenance"}
MAX_COUNT = 1_000_000
MAX_BYTES = 4096
MAX_INT = 2**53-1


def require(ok,reason):
    if not ok:
        raise ValueError(reason)


def _pairs(pairs):
    out={}
    for key,value in pairs:
        require(key not in out,"DUPLICATE_FIELD")
        out[key]=value
    return out


def _constant(value):
    raise ValueError("NONFINITE_JSON")


def _integer(value,maximum=MAX_INT):
    return type(value) is int and 0<=value<=maximum


def _decode(raw):
    require(type(raw) is bytes and 0<len(raw)<=MAX_BYTES,"SNAPSHOT_SIZE")
    return json.loads(raw,object_pairs_hook=_pairs,parse_constant=_constant)


def validate(raw,now,*,max_age=30):
    """Native schema plus explicit reference time; not proof of authenticity.

    Existing freshness windows are 30 seconds locally and 600 for display.
    The supplied timestamp is an assertion, not a new measurement.
    """
    require(_integer(now) and type(max_age) is int and max_age in (30,600),
            "REFERENCE_TIME")
    v=_decode(raw)
    require(type(v) is dict and set(v)=={"schema","mode","observed_at","jotasks",
                "jodata","active_or_pending_grants","services","free_mib"},"SNAPSHOT_SCHEMA")
    require(v["schema"]==SCHEMA and v["mode"]=="read_only_snapshot"
            and _integer(v["observed_at"]) and 0<=now-v["observed_at"]<max_age,"SNAPSHOT_AGE")
    for key,states in (("jotasks",TASK_STATES),("jodata",DATA_STATES)):
        counts=v[key]
        require(type(counts) is dict and set(counts)==set(states)
                and all(_integer(n,MAX_COUNT) for n in counts.values())
                and sum(counts.values())<=MAX_COUNT,"SNAPSHOT_COUNTS")
    require(_integer(v["active_or_pending_grants"],MAX_COUNT)
            and _integer(v["free_mib"]),"SNAPSHOT_NUMBER")
    require(type(v["services"]) is dict and set(v["services"])==set(SERVICES)
            and all(type(x) is str and x in SERVICE_STATES for x in v["services"].values()),
            "SNAPSHOT_SERVICES")
    return v


def _identity(path):
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and
            path.resolve(strict=True)==path,"DB_METADATA")
    # immutable SQLite ignores journals. Refuse them instead of inventing
    # a historical zero count from an incomplete WAL copy.
    require(not any(os.path.lexists(str(path)+suffix) for suffix in ("-wal","-shm","-journal")),
            "DB_SIDECAR")
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def _aggregate(db,*,data,deadline):
    """Fixed aggregate queries shared by live and offline read-only callers."""
    states=DATA_STATES if data else TASK_STATES
    query=("SELECT state,count(*) FROM jobs GROUP BY state LIMIT 33" if data
           else "SELECT status,count(*) FROM jobs GROUP BY status LIMIT 33")
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.set_progress_handler(lambda:int(time.monotonic()>=deadline),1000)
    db.execute("BEGIN")
    counts=dict.fromkeys(states,0)
    for state,n in db.execute(query):
        require(type(state) is str and state in counts and
                _integer(n,MAX_COUNT) and n>0,"DB_STATE")
        counts[state]=n
    require(sum(counts.values())<=MAX_COUNT,"DB_COUNT")
    grants=None
    if not data:
        # Unknown or malformed flags must not hide a potentially active grant.
        invalid=db.execute("""SELECT 1 FROM project_development_permissions
            WHERE typeof(active)!='integer' OR active NOT IN (0,1)
               OR typeof(revoke_pending)!='integer' OR revoke_pending NOT IN (0,1)
            LIMIT 1""").fetchone()
        require(invalid is None,"GRANT_STATE")
        grants=db.execute("""SELECT count(*) FROM project_development_permissions
            WHERE active<>0 OR revoke_pending<>0""").fetchone()[0]
        require(_integer(grants,MAX_COUNT),"GRANT_COUNT")
    return counts,grants


def _counts(path,*,data=False):
    """Existing fixed aggregate queries, against a complete quiescent copy."""
    identity=_identity(path)
    deadline=time.monotonic()+2
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True,timeout=.25)) as db:
        counts,grants=_aggregate(db,data=data,deadline=deadline)
    require(_identity(path)==identity and time.monotonic()<deadline,"DB_CHANGED")
    return counts,grants


def collect(tasks_copy,data_copy,*,observed_at,services,free_mib):
    """Caller supplies two consistent, standalone DB copies and captured metadata.

    The native output intentionally contains only aggregated counts and coarse
    service status. The common observation time is supplied by the caller;
    consistency across the sources and their authenticity are not established.
    """
    empty=dict(schema=SCHEMA,mode="read_only_snapshot",observed_at=observed_at,
               jotasks=dict.fromkeys(TASK_STATES,0),jodata=dict.fromkeys(DATA_STATES,0),
               active_or_pending_grants=0,services=services,free_mib=free_mib)
    validate(json.dumps(empty,allow_nan=False).encode(),observed_at)
    tasks,data=Path(tasks_copy).absolute(),Path(data_copy).absolute()
    original_tasks,original_data=_identity(tasks),_identity(data)
    require(original_tasks[:2]!=original_data[:2],"DB_ALIAS")
    task_counts,grants=_counts(tasks)
    data_counts,_=_counts(data,data=True)
    require(_identity(tasks)==original_tasks and _identity(data)==original_data,"DB_CHANGED")
    value=dict(empty,jotasks=task_counts,jodata=data_counts,active_or_pending_grants=grants)
    return validate(json.dumps(value,allow_nan=False).encode(),observed_at)


def _read(path):
    require(not path.is_symlink() and stat.S_ISREG(path.stat().st_mode),"INPUT_FILE")
    with path.open("rb") as stream:
        return stream.read(MAX_BYTES+1)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="command",required=True)
    check=commands.add_parser("validate")
    check.add_argument("snapshot",type=Path)
    check.add_argument("--as-of",type=int,required=True)
    check.add_argument("--max-age",type=int,choices=(30,600),default=30)
    export=commands.add_parser("export")
    export.add_argument("tasks_copy",type=Path)
    export.add_argument("data_copy",type=Path)
    export.add_argument("metadata",type=Path,help="Explicit observed_at, services and free_mib capture")
    args=parser.parse_args()
    try:
        if args.command=="validate":
            value=validate(_read(args.snapshot),args.as_of,max_age=args.max_age)
        else:
            meta=_decode(_read(args.metadata))
            require(type(meta) is dict and set(meta)=={"observed_at","services","free_mib"},
                    "METADATA_FIELDS")
            value=collect(args.tasks_copy,args.data_copy,**meta)
        print(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError,sqlite3.Error):
        # Do not leak private paths or DB schema errors from the CLI.
        parser.exit(2,"STATUS_UNAVAILABLE\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
