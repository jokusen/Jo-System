"""Read-only cross-project resource planning. No queue writes or execution authority."""
from contextlib import closing
from datetime import datetime
import math
import re
from pathlib import Path
import sqlite3
import time

from control import DB as OWNER_DB

SCHEMA = "jo-resource-coordination-v1"
LIMIT = 256
DATA_DB = Path.home() / "JoData/berichte/aufgaben.sqlite3"
TASK_DB = OWNER_DB.absolute()
READY = {"READY", "CONTINUE", "DONE", "RETRY"}
WAITING = {"WAIT_RESOURCES", "WAIT_MEDIA", "WAIT_PROOF", "WAIT_APPROVAL"}
DATA_STATES = READY | WAITING | {"RUNNING"}
TASK_STATES = {"queued", "running", "done", "failed", "cancelled", "paused"}

def number(value):
    return type(value) in (int,float) and math.isfinite(value) and 0 <= value <= 2**53-1

def stored_completion(value):
    """Normalize the existing owner's timezone-qualified ISO timestamp at read time."""
    if value is None or number(value):
        return value
    if (type(value) is not str or len(value) > 40 or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})", value)):
        raise ValueError("TASK_QUEUE")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("TASK_QUEUE")
    seconds = parsed.timestamp()
    if not number(seconds):
        raise ValueError("TASK_QUEUE")
    return seconds

def analysis_job(name, group):
    # Only existing read/analysis classes; no migration/deletion/copy approval.
    return group == "analyse" and (name in {"dubletten-planung","dubletten-pruefung",
            "rettung-katalogabgleich"} or name.startswith(("sha256/","inhalt/")))

def plan(data, tasks, tasks_running, reasons, now):
    if (not number(now) or len(data)>LIMIT or len(tasks)>LIMIT
            or type(tasks_running) is not int or not 0<=tasks_running<=LIMIT
            or type(reasons) not in (tuple,list) or len(reasons)>16
            or any(type(x) is not str or len(x)>80 for x in reasons)):
        raise ValueError("COORDINATION_INPUT")
    counts = dict(data_running=0,data_due=0,analysis_due=0,critical_due=0,
                  data_wait_resources=0,tasks_running=tasks_running,short_due=0)
    names=set()
    last_data=last_short=None
    for name,group,priority,due,state,finished in data:
        if (type(name) is not str or not 0<len(name)<=240 or name in names
                or type(group) is not str or len(group)>80
                or type(priority) is not int or not 0<=priority<=100
                or state not in DATA_STATES or not number(due)
                or (finished is not None and (not number(finished) or finished>now))):
            raise ValueError("DATA_QUEUE")
        names.add(name)
        analysis=analysis_job(name,group)
        counts["data_running"]+=int(state=="RUNNING")
        counts["data_wait_resources"]+=int(state=="WAIT_RESOURCES")
        if state in READY and due<=now:
            counts["data_due"]+=1
            counts["critical_due"]+=int(priority==0)
            counts["analysis_due"]+=int(analysis)
        if analysis and state in ("DONE","CONTINUE") and finished is not None:
            last_data=finished if last_data is None else max(last_data,finished)
    for status,due,finished,matched in tasks:
        if (status not in TASK_STATES or not number(due) or type(matched) is not int
                or matched not in (0,1) or (finished is not None and
                (not number(finished) or finished>now))):
            raise ValueError("TASK_QUEUE")
        counts["short_due"]+=int(status=="queued" and due<=now and matched==1)
        if status=="done" and matched==1 and finished is not None:
            last_short=finished if last_short is None else max(last_short,finished)
    if counts["data_running"] or tasks_running:
        preference="FINISH_CURRENT_TICK"
    elif counts["critical_due"]:
        preference="DATA_PRIORITY_CHECK"
    elif reasons:
        preference="WAIT_FOR_RESOURCES"
    elif counts["short_due"] and counts["analysis_due"]:
        # Alternate *recommendations* after observed completed work, not a
        # promised lease or fairness guarantee. Never interrupt a running tick.
        preference=("SHORT_CHECK_WINDOW" if last_data is not None and
                    (last_short is None or last_data>last_short) else "DATA_TICK_WINDOW")
    elif counts["short_due"]:
        preference="SHORT_CHECK_WINDOW"
    elif counts["data_due"]:
        preference="DATA_TICK_WINDOW"
    else:
        preference="NO_READY_WORK_OBSERVED"
    return dict(schema=SCHEMA,mode="advice_only",**counts,preference=preference,
                resource_reasons=list(reasons),authorizes_execution=False)

def unknown():
    return dict(schema=SCHEMA,mode="advice_only",preference="MEASUREMENTS_UNKNOWN",
                authorizes_execution=False)

def query(path, statements):
    if not path.is_file() or path.is_symlink():
        raise ValueError("QUEUE_UNAVAILABLE")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.2)) as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        return [c.execute(sql,args).fetchall() for sql,args in statements]

def read():
    """Only existing bounded queue metadata, no job payloads or changes."""
    try:
        import project_resource_gate as gate
        import project_regression as regression
        data,=query(DATA_DB,[("SELECT name,group_name,priority,due,state,last_finished "
                             "FROM jobs LIMIT ?",(LIMIT+1,))])
        tasks,running=query(TASK_DB,[
          ("""SELECT j.status,j.due,j.finished,CASE WHEN ((j.status='queued' AND j.attempts=0) OR
                (j.status='done' AND j.attempts=1)) AND
                a.active=1 AND a.revoke_pending=0 AND a.generation=p.generation
                AND a.policy=p.policy THEN 1 ELSE 0 END
              FROM jobs j JOIN project_development_jobs p ON p.job_id=j.id
              LEFT JOIN project_development_permissions a ON a.project=p.project
              WHERE j.kind='project_development_check_v1' AND j.origin='project_development'
              AND j.source_ref LIKE 'project-schedule-v1:%' AND p.case_name=?
              AND p.input_value IS NULL LIMIT ?""",(regression.CASE,LIMIT+1)),
          ("SELECT count(*) FROM jobs WHERE status='running'",())])
        tasks = [(status, due, stored_completion(finished), matched)
                 for status, due, finished, matched in tasks]
        return plan(data,tasks,running[0][0],gate.reasons(),time.time())
    except (OSError,ValueError,TypeError,OverflowError,sqlite3.Error,IndexError):
        return unknown()

if __name__=="__main__":
    import json
    print(json.dumps(read(),sort_keys=True))
