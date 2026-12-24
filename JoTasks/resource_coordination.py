"""Read-only cross-project resource planning. No queue writes or execution authority."""
import argparse
import json
import math
from pathlib import Path

SCHEMA = "jo-resource-coordination-v1"
LIMIT = 256
MAX_BYTES = 256 * 1024
READY = {"READY", "CONTINUE", "DONE", "RETRY"}
WAITING = {"WAIT_RESOURCES", "WAIT_MEDIA", "WAIT_PROOF", "WAIT_APPROVAL"}
DATA_STATES = READY | WAITING | {"RUNNING"}
TASK_STATES = {"queued", "running", "done", "failed", "cancelled", "paused"}

def number(value):
    return type(value) in (int,float) and 0 <= value <= 2**53-1 and math.isfinite(value)

def analysis_job(name, group):
    # Only existing read/analysis classes; no migration/deletion/copy approval.
    return group == "analyse" and (name in {"dubletten-planung","dubletten-pruefung",
            "rettung-katalogabgleich"} or name.startswith(("sha256/","inhalt/")))

def plan(data, tasks, tasks_running, reasons, now):
    if (not number(now) or type(data) not in (tuple,list) or type(tasks) not in (tuple,list)
            or len(data)>LIMIT or len(tasks)>LIMIT
            or type(tasks_running) is not int or not 0<=tasks_running<=LIMIT
            or type(reasons) not in (tuple,list) or len(reasons)>16
            or any(type(x) is not str or len(x)>80 for x in reasons)):
        raise ValueError("COORDINATION_INPUT")
    counts = dict(data_running=0,data_due=0,analysis_due=0,critical_due=0,
                  data_wait_resources=0,tasks_running=tasks_running,short_due=0)
    names=set()
    last_data=last_short=None
    for row in data:
        if type(row) not in (tuple,list) or len(row)!=6:
            raise ValueError('DATA_QUEUE')
        name,group,priority,due,state,finished = row
        if (type(name) is not str or not 0<len(name)<=240 or name in names
                or type(group) is not str or len(group)>80
                or type(priority) is not int or not 0<=priority<=100
                or type(state) is not str or state not in DATA_STATES or not number(due)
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
    observed_running = 0
    for row in tasks:
        if type(row) not in (tuple,list) or len(row)!=4:
            raise ValueError('TASK_QUEUE')
        status,due,finished,matched = row
        if (type(status) is not str or status not in TASK_STATES or not number(due) or type(matched) is not int
                or matched not in (0,1) or (finished is not None and
                (not number(finished) or finished>now))):
            raise ValueError("TASK_QUEUE")
        observed_running += int(status=="running")
        counts["short_due"]+=int(status=="queued" and due<=now and matched==1)
        # For completed rows, the supplied match flag identifies observed
        # short-check history, not whether an old admission is still active.
        if status=="done" and matched==1 and finished is not None:
            last_short=finished if last_short is None else max(last_short,finished)
    if observed_running > tasks_running:
        raise ValueError("TASK_QUEUE")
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


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate supplied queue metadata without scheduling work.")
    parser.add_argument("snapshot", type=Path, help="trusted, local, complete JSON snapshot")
    args = parser.parse_args(argv)
    try:
        if not args.snapshot.is_file():
            raise ValueError("QUEUE_UNAVAILABLE")
        with args.snapshot.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("COORDINATION_INPUT")
        snapshot = json.loads(raw)
        if type(snapshot) is not dict or set(snapshot) != {
            "data", "tasks", "tasks_running", "reasons", "now"
        }:
            raise ValueError("COORDINATION_INPUT")
        result = plan(**snapshot)
    except (OSError, ValueError, UnicodeError, RecursionError):
        print(json.dumps(unknown(), sort_keys=True))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
