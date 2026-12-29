# SPDX-License-Identifier: EUPL-1.2
"""Read-only display adapter for the independent kernel observer.

Not an attestation, scheduler input, or authorization source.
"""
import json
import os
import select
from pathlib import Path
import re
import subprocess
import time

UNIT = "jotasks-kernel-monitor.service"
SCHEMA = "jotasks-kernel-display-v1"
REPORT = "jotasks-kernel-observation-v1"
MAX_AGE = 150
COUNTERS = ("elapsed_seconds","windows","kernel_compared","pending","sequence_gaps")
STATUS = {"OBSERVED_MATCHES","PENDING_VERIFICATION","NO_KERNEL_ACTIVITY","UNVERIFIED"}
STATES = STATUS | {"UNAVAILABLE","INACTIVE","STARTING","STALE"}
ID = re.compile(r"[0-9a-f]{32}\Z")

def unknown(state="UNAVAILABLE"):
    return dict(schema=SCHEMA,mode="observation_only",state=state,
                age_seconds=None,**dict.fromkeys(COUNTERS),authorizes_execution=False)

def integer(v):
    return type(v) is int and 0<=v<=2**53-1

def validate(v):
    if (type(v) is not dict or set(v)!=set(unknown()) or v["schema"]!=SCHEMA
            or v["mode"]!="observation_only" or type(v["state"]) is not str
            or v["state"] not in STATES or v["authorizes_execution"] is not False):
        raise ValueError("DISPLAY_SCHEMA")
    if v["state"] not in STATUS:
        if v!=unknown(v["state"]):raise ValueError("DISPLAY_UNKNOWN")
    else:
        if not all(integer(v[k]) for k in (*COUNTERS,"age_seconds")) or v["age_seconds"]>MAX_AGE:
            raise ValueError("DISPLAY_COUNTER")
        if v["windows"]<1 or v["pending"]>4096:
            raise ValueError("DISPLAY_RANGE")
        if v["state"]!="UNVERIFIED" and v["sequence_gaps"]!=0:
            raise ValueError("DISPLAY_GAP")
        if v["state"]=="OBSERVED_MATCHES" and (not v["kernel_compared"] or v["pending"]):
            raise ValueError("DISPLAY_MATCH")
        if v["state"]=="NO_KERNEL_ACTIVITY" and (v["kernel_compared"] or v["pending"]):
            raise ValueError("DISPLAY_EMPTY")
        if v["state"]=="PENDING_VERIFICATION" and not v["pending"]:
            raise ValueError("DISPLAY_PENDING")
    return v

def command(args):
    """Bound the output while reading, not only after collecting it."""
    if not hasattr(select,"poll"):
        raise ValueError("POSIX_PIPE_UNAVAILABLE")
    p=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL)
    data=bytearray()
    deadline=time.monotonic()+2
    try:
        fd=p.stdout.fileno()
        os.set_blocking(fd,False)
        poll=select.poll()
        poll.register(fd,select.POLLIN|select.POLLHUP|select.POLLERR)
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise ValueError("COMMAND_TIMEOUT")
            if not poll.poll(max(1,int(remaining*1000))):continue
            try:chunk=os.read(fd,min(4096,16385-len(data)))
            except BlockingIOError:continue
            if not chunk:break
            data.extend(chunk)
            if len(data)>16384:raise ValueError("OUTPUT_LIMIT")
        if p.wait(timeout=max(.01,deadline-time.monotonic()))!=0:
            raise ValueError("COMMAND_FAILED")
        return data.decode("utf-8")
    finally:
        if p.poll() is None:p.kill();p.wait(timeout=2)
        p.stdout.close()

def _unique(pairs):
    value=dict(pairs)
    if len(value)!=len(pairs):
        raise ValueError("DUPLICATE_JSON_FIELD")
    return value

def _invalid_constant(_):
    raise ValueError("INVALID_JSON_CONSTANT")

def decode_json(raw):
    return json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid_constant)

def service():
    raw=command(["/usr/bin/systemctl","show",UNIT,"-p","ActiveState","-p","SubState",
                 "-p","MainPID","-p","InvocationID"])
    pairs=[line.split("=",1) for line in raw.splitlines()]
    p=dict(pairs)
    if len(pairs)!=len(p):raise ValueError("DUPLICATE_SERVICE_PROPERTY")
    if set(p)!={"ActiveState","SubState","MainPID","InvocationID"}:
        raise ValueError("SERVICE_PROPERTIES")
    return p

def from_row(row,service_state,boot,now_us):
    if (type(row) is not dict or row.get("_UID")!="0" or row.get("_SYSTEMD_UNIT")!=UNIT
            or row.get("_BOOT_ID")!=boot or row.get("_PID")!=service_state["MainPID"]
            or row.get("_SYSTEMD_INVOCATION_ID")!=service_state["InvocationID"]):
        raise ValueError("JOURNAL_IDENTITY")
    stamp=row.get("__MONOTONIC_TIMESTAMP")
    if type(stamp) is not str or not stamp.isascii() or not stamp.isdecimal() or len(stamp)>20:
        raise ValueError("JOURNAL_TIME")
    age=now_us-int(stamp)
    if age<0:raise ValueError("FUTURE_REPORT")
    if age>MAX_AGE*1000000:return unknown("STALE")
    v=decode_json(row["MESSAGE"])
    if v==dict(schema=REPORT,status="STARTING",authorizes_execution=False):
        return unknown("STARTING")
    expected=set(COUNTERS)|{"schema","mode","status","reason","authorizes_execution",
                            "continuous_capture_proven","host_receipt_created"}
    if type(v) is dict and "qualification" in v:
        q=v["qualification"]
        if (type(q) is not dict or set(q)!={"schema","qualified_window","start_us","end_us",
                                            "error_count","authorizes_execution","end_boot_us"}
                or q["schema"]!="jotasks-kernel-window-v2"
                or type(q["qualified_window"]) is not bool
                or q["authorizes_execution"] is not False or not integer(q["error_count"])
                or (q["qualified_window"] and (not integer(q["start_us"]) or not integer(q["end_us"])
                    or not integer(q["end_boot_us"]) or q["end_boot_us"]<q["end_us"]
                    or not 60_000_000<=q["end_us"]-q["start_us"] or q["end_us"]>now_us))
                or (not q["qualified_window"] and (q["start_us"] is not None or q["end_us"] is not None or q["end_boot_us"] is not None))):
            raise ValueError("QUALIFICATION_SCHEMA")
        # Display only; do not turn qualification into global authority.
        v={k:x for k,x in v.items() if k!="qualification"}
    if (type(v) is not dict or set(v)!=expected or v["schema"]!=REPORT
            or v["mode"]!="observation_only" or v["status"] not in STATUS
            or any(v[k] is not False for k in ("authorizes_execution",
                       "continuous_capture_proven","host_receipt_created"))):
        raise ValueError("REPORT_SCHEMA")
    if v["status"]!="UNVERIFIED" and v["reason"] is not None:
        raise ValueError("REPORT_CONFLICT")
    return validate(dict(schema=SCHEMA,mode="observation_only",state=v["status"],
                         age_seconds=age//1000000,authorizes_execution=False,
                         **{k:v[k] for k in COUNTERS}))

def read():
    try:
        p=service()
        if p["ActiveState"]!="active" or p["SubState"]!="running":
            return unknown("INACTIVE")
        if not ID.fullmatch(p["InvocationID"]) or not p["MainPID"].isascii() or not p["MainPID"].isdecimal() or int(p["MainPID"])<=1:
            return unknown()
        boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-","")
        if not ID.fullmatch(boot):return unknown()
        raw=command(["/usr/bin/journalctl","-b","-u",UNIT,"-n","1","--no-pager","-o","json",
                     "--output-fields=MESSAGE,_UID,_PID,_SYSTEMD_UNIT,_SYSTEMD_INVOCATION_ID,_BOOT_ID,__MONOTONIC_TIMESTAMP",
                     "_PID="+p["MainPID"],"_SYSTEMD_INVOCATION_ID="+p["InvocationID"]])
        if service()!=p or Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-","")!=boot:return unknown()
        if not raw.strip():return unknown()
        return from_row(decode_json(raw),p,boot,time.monotonic_ns()//1000)
    except (OSError,ValueError,TypeError,KeyError,OverflowError,subprocess.SubprocessError,RecursionError):
        return unknown()
