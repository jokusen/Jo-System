"""One explicitly requested local JoMCP capture from the two existing owner DBs.

Adapted from JoTasks tools/jomcp_status_export.py. Never starts jobs or
services, changes application data, accesses a provider or publishes status.
SQLite read-only transactions may participate in normal WAL coordination.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import time

from .status_snapshot import SCHEMA, SERVICE_STATES, _aggregate, require, validate

UNITS={"jotasks":"jotasks.service","jocontrol":"jotasks-control.service",
       "health":"jostage-health.service","jodata_timer":"jodata-dauerbetrieb.timer"}


def _identity(path):
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid()
            and info.st_nlink==1 and not info.st_mode&0o022
            and path.resolve(strict=True)==path,"DB_METADATA")
    for suffix in ("-wal","-shm","-journal"):
        try:
            side=Path(str(path)+suffix).lstat()
        except FileNotFoundError:
            continue
        require(stat.S_ISREG(side.st_mode) and side.st_uid==os.getuid()
                and side.st_nlink==1 and not side.st_mode&0o022,"DB_SIDECAR")
    return info.st_dev,info.st_ino


def _live_counts(path,*,data=False):
    """Read committed state in an ordinary read-only transaction, including WAL."""
    path=Path(path).absolute()
    identity=_identity(path)
    deadline=time.monotonic()+2
    # Unlike offline immutable readers, SQLite must see the current WAL.
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.25)) as db:
        counts,grants=_aggregate(db,data=data,deadline=deadline)
    require(_identity(path)==identity and time.monotonic()<deadline,"DB_CHANGED")
    return counts,grants


def parse_service(unit,stdout):
    require(unit in UNITS.values() and type(stdout) is str and len(stdout)<=1024,
            "SERVICE_QUERY")
    pairs=[line.split("=",1) for line in stdout.splitlines()]
    require(len(pairs)==3 and all(len(p)==2 for p in pairs),"SERVICE_FIELDS")
    values=dict(pairs)
    require(set(values)=={"Id","LoadState","ActiveState"} and values["Id"]==unit
            and values["LoadState"]=="loaded" and values["ActiveState"] in SERVICE_STATES,
            "SERVICE_BINDING")
    return values["ActiveState"]


def _service(unit):
    require(unit in UNITS.values(),"SERVICE_BINDING")
    result=subprocess.run(["/usr/bin/systemctl","--user","show",unit,
        "-pId","-pLoadState","-pActiveState","--no-pager"],
        capture_output=True,text=True,timeout=2,check=False)
    require(result.returncode==0,"SERVICE_QUERY")
    return parse_service(unit,result.stdout)


def collect_snapshot(tasks_path,data_path):
    """One bounded sequence of observations; not an atomic multi-source snapshot."""
    require(os.name=="posix" and os.getuid()!=0,"UNPRIVILEGED_ONLY")
    started=time.monotonic()
    stamp=int(time.time())
    tasks,data=Path(tasks_path).absolute(),Path(data_path).absolute()
    original_tasks,original_data=_identity(tasks),_identity(data)
    require(original_tasks!=original_data,"DB_ALIAS")
    task_counts,grants=_live_counts(tasks)
    data_counts,_=_live_counts(data,data=True)
    services={key:_service(unit) for key,unit in UNITS.items()}
    free=shutil.disk_usage("/").free//(1024**2)
    require(_identity(tasks)==original_tasks and _identity(data)==original_data,"DB_CHANGED")
    now=int(time.time())
    require(time.monotonic()-started<10 and 0<=now-stamp<10,"STALE_COLLECTION")
    value=dict(schema=SCHEMA,mode="read_only_snapshot",observed_at=stamp,
               jotasks=task_counts,jodata=data_counts,active_or_pending_grants=grants,
               services=services,free_mib=free)
    return validate(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode(),now)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks_db",type=Path)
    parser.add_argument("data_db",type=Path)
    args=parser.parse_args()
    try:
        value=collect_snapshot(args.tasks_db,args.data_db)
        print(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError,
            sqlite3.Error,subprocess.SubprocessError):
        parser.exit(2,"STATUS_UNAVAILABLE\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
