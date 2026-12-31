"""Non-authorizing historical TAP guest observation using the existing journal.

The fixed service's successful completion is not an independent protected
receipt, full rollback verification, or current network admission. Never
runs a privileged command, reads a secret or starts a test.
"""
import json
from pathlib import Path
import re
import time
import subprocess
import kernel_observation as journal

UNIT = "joeg-accept-vm.service"
SCHEMA = "jotasks-tap-display-v1"
START = "0bb8fcc112370ef79f226e0680e959f9"
STOP = "691f229429f5b487f27f5d7340e7c717"
FINISH = "a38061d23753e48f799c021e0874ba81"
ACCOUNTING = "cc293d588df6fbfea06e1e33301c8135"
MARKER = re.compile(r"VM_TAP_ACCEPTANCE_PASS NO_AUTH NO_MODEL SERIAL_SHA256=[a-f0-9]{64}\Z")
STATES = {"HISTORICAL_GUEST_PASS", "UNVERIFIED", "UNAVAILABLE"}


def unknown(state="UNAVAILABLE"):
    return dict(schema=SCHEMA, state=state, age_seconds=None,
                protected_closeout="UNVERIFIED", authorizes_execution=False)


def validate(value):
    if (type(value) is not dict or set(value)!=set(unknown())
            or value["schema"]!=SCHEMA or type(value["state"]) is not str
            or value["state"] not in STATES
            or value["protected_closeout"]!="UNVERIFIED"
            or value["authorizes_execution"] is not False):
        raise ValueError("TAP_DISPLAY_SCHEMA")
    if value["state"]=="HISTORICAL_GUEST_PASS":
        if not journal.integer(value["age_seconds"]):
            raise ValueError("TAP_DISPLAY_AGE")
    elif value["age_seconds"] is not None:
        raise ValueError("TAP_DISPLAY_UNKNOWN")
    return value


def manager(row, message_id):
    return (row.get("_UID")=="0" and row.get("_PID")=="1"
            and row.get("_SYSTEMD_UNIT")=="init.scope"
            and row.get("UNIT")==UNIT and row.get("MESSAGE_ID")==message_id)


def stamp(row):
    v=row.get("__MONOTONIC_TIMESTAMP")
    if type(v) is not str or not v.isascii() or not v.isdecimal() or len(v)>20:
        raise ValueError("TAP_JOURNAL_TIME")
    return int(v)


def _from_rows(rows, boot, now_us):
    if (type(rows) is not list or not 0<len(rows)<=32
            or not journal.ID.fullmatch(boot)):
        return unknown("UNVERIFIED"), None
    if any(type(r) is not dict or r.get("_BOOT_ID")!=boot for r in rows):
        return unknown("UNVERIFIED"), None
    times=[stamp(r) for r in rows]
    if times!=sorted(times) or times[-1]>now_us:
        return unknown("UNVERIFIED"), None
    starts=[i for i,r in enumerate(rows) if manager(r,START)]
    if not starts:
        return unknown("UNVERIFIED"), None
    # Only the most recent manager-observed start may qualify.
    tail=rows[starts[-1]:]
    invocation=tail[0].get("INVOCATION_ID","")
    if not journal.ID.fullmatch(invocation):
        return unknown("UNVERIFIED"), None
    marker=[]
    stopped=[]
    finished=[]
    for i,r in enumerate(tail):
        if r.get("_SYSTEMD_UNIT")==UNIT:
            if r.get("_SYSTEMD_INVOCATION_ID")!=invocation:
                return unknown("UNVERIFIED"), None
            if type(r.get("MESSAGE")) is str and MARKER.fullmatch(r["MESSAGE"]):
                uid=r.get("_UID","")
                pid=r.get("_PID","")
                if not (type(uid) is str and uid.isascii() and uid.isdecimal()
                        and 100<=int(uid)<=999 and type(pid) is str and
                        pid.isascii() and pid.isdecimal() and int(pid)>1):
                    return unknown("UNVERIFIED"), None
                marker.append(i)
        elif r.get("UNIT")==UNIT:
            if r.get("INVOCATION_ID")!=invocation or not (r.get("_UID")=="0"
                    and r.get("_PID")=="1" and r.get("_SYSTEMD_UNIT")=="init.scope"):
                return unknown("UNVERIFIED"), None
            if manager(r,STOP):stopped.append(i)
            elif manager(r,FINISH):finished.append(i)
            elif i!=0 and r.get("MESSAGE_ID")!=ACCOUNTING:
                return unknown("UNVERIFIED"), None
        else:
            return unknown("UNVERIFIED"), None
    if not (len(marker)==len(stopped)==len(finished)==1
            and 0<marker[0]<stopped[0]<finished[0]):
        return unknown("UNVERIFIED"), None
    display=validate(dict(unknown("HISTORICAL_GUEST_PASS"),
                         age_seconds=(now_us-stamp(tail[finished[0]]))//1000000))
    binding=dict(boot=boot,invocation=invocation,
                 serial_sha=tail[marker[0]]["MESSAGE"].rsplit("=",1)[1])
    return display,binding


def from_rows(rows,boot,now_us):
    return _from_rows(rows,boot,now_us)[0]


def read_with_binding():
    try:
        boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-","")
        raw=journal.command(["/usr/bin/journalctl","-b","-u",UNIT,"-n","32",
            "--no-pager","-o","json",
            "--output-fields=MESSAGE,MESSAGE_ID,_UID,_PID,_SYSTEMD_UNIT,UNIT,INVOCATION_ID,_SYSTEMD_INVOCATION_ID,_BOOT_ID,__MONOTONIC_TIMESTAMP"])
        if not raw.strip():return unknown(),None
        return _from_rows([json.loads(line) for line in raw.splitlines()],
                         boot,time.monotonic_ns()//1000)
    except (OSError,ValueError,TypeError,KeyError,OverflowError,subprocess.SubprocessError):
        return unknown(),None


def read():
    return read_with_binding()[0]
