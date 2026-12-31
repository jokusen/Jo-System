"""Allowlisted JoMCP status snapshot. No queue mutations or provider calls."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import time

SCHEMA="jomcp-status-v1"
TASK_STATES=("queued","running","done","failed","paused","cancelled")
DATA_STATES=("READY","RUNNING","CONTINUE","DONE","RETRY","WAIT_MEDIA",
             "WAIT_APPROVAL","WAIT_PROOF","WAIT_RESOURCES")
SERVICES={"jotasks":"jotasks.service","jocontrol":"jotasks-control.service",
          "health":"jostage-health.service","jodata_timer":"jodata-dauerbetrieb.timer"}
SERVICE_STATES={"active","inactive","activating","deactivating","failed",
                "reloading","maintenance"}
MAX_COUNT=1000000
MAX_BYTES=4096


def require(ok,reason):
    if not ok:raise ValueError(reason)


def _identity(path):
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid()
            and info.st_nlink==1 and not info.st_mode&0o022
            and path.resolve(strict=True)==path,"DB_METADATA")
    return info.st_dev,info.st_ino


def _counts(path,*,data=False):
    """Fixed aggregate query in a read-only transaction. Private test seam."""
    path=Path(path)
    identity=_identity(path)
    deadline=time.monotonic()+2
    states=DATA_STATES if data else TASK_STATES
    query=("SELECT state,count(*) FROM jobs GROUP BY state LIMIT 33" if data
           else "SELECT status,count(*) FROM jobs GROUP BY status LIMIT 33")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.25)) as db:
        db.execute("PRAGMA query_only=ON")
        db.set_progress_handler(lambda:int(time.monotonic()>=deadline),1000)
        db.execute("BEGIN")
        counts=dict.fromkeys(states,0)
        for state,n in db.execute(query):
            require(type(state) is str and state in counts
                    and type(n) is int and 0<n<=MAX_COUNT,"DB_STATE")
            counts[state]=n
        require(sum(counts.values())<=MAX_COUNT,"DB_COUNT")
        grants=None
        if not data:
            grants=db.execute("""SELECT count(*) FROM project_development_permissions
                 WHERE active<>0 OR revoke_pending<>0""").fetchone()[0]
            require(type(grants) is int and 0<=grants<=MAX_COUNT,"GRANT_COUNT")
    require(_identity(path)==identity and time.monotonic()<deadline,"DB_CHANGED")
    return counts,grants


def _service(unit):
    result=subprocess.run(["/usr/bin/systemctl","--user","show",unit,
        "-pId","-pLoadState","-pActiveState","--no-pager"],
        capture_output=True,text=True,timeout=2,check=False)
    require(result.returncode==0 and len(result.stdout)<=1024,"SERVICE_QUERY")
    pairs=[line.split("=",1) for line in result.stdout.splitlines()]
    require(len(pairs)==3 and all(len(p)==2 for p in pairs),"SERVICE_FIELDS")
    v=dict(pairs)
    require(set(v)=={"Id","LoadState","ActiveState"} and v["Id"]==unit
            and v["LoadState"]=="loaded" and v["ActiveState"] in SERVICE_STATES,
            "SERVICE_BINDING")
    return v["ActiveState"]


def collect_snapshot():
    """Only these existing owner/JoData DBs and units; no user input."""
    require(os.getuid()!=0,"UNPRIVILEGED_ONLY")
    started=time.monotonic()
    stamp=int(time.time())
    home=Path.home()
    tasks,grants=_counts(home/".local/share/jotasks-reference/jobs.sqlite3")
    data,_=_counts(home/"JoData/berichte/aufgaben.sqlite3",data=True)
    services={key:_service(unit) for key,unit in SERVICES.items()}
    free=shutil.disk_usage("/").free//(1024**2)
    require(time.monotonic()-started<10 and 0<=int(time.time())-stamp<10
            and 0<=free<=2**53-1,"STALE_COLLECTION")
    return dict(schema=SCHEMA,mode="read_only_snapshot",observed_at=stamp,
                jotasks=tasks,jodata=data,active_or_pending_grants=grants,
                services=services,free_mib=free)


def main():
    if len(sys.argv)!=1:return 2
    try:
        raw=json.dumps(collect_snapshot(),sort_keys=True,separators=(",",":"),
                       allow_nan=False)
        require(len(raw)<=MAX_BYTES,"SNAPSHOT_SIZE")
    except (OSError,ValueError,TypeError,sqlite3.Error,subprocess.SubprocessError):
        print("STATUS_UNAVAILABLE",file=sys.stderr)
        return 2
    print(raw)
    return 0


if __name__=="__main__":
    sys.exit(main())
