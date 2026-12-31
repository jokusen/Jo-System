"""Fixed, non-authorizing result contract for administrator-owned diagnostics.

No publisher process, privilege acquisition, command endpoint or file writer.
An independently reviewed administrator component must perform the checks
and supply a protected sanitized report. This module cannot establish that
a producer has actually performed them. The display is never a grant.
"""
import json
import os
import re
import time

import project_host_evidence as custody

SCHEMA = "jotasks-tap-closeout-result-v1"
DISPLAY = "jotasks-tap-closeout-display-v1"
DIRECTORY = "jotasks-diagnostics"
FILENAME = "tap-closeout.json"
CHECKS = ("protected_receipts", "original_firewall", "retained_payload", "resources_absent")
RESULTS = frozenset({"PASS", "FAIL", "UNKNOWN"})
STATES = RESULTS | {"UNAVAILABLE", "STALE"}
MAX_AGE = 300
HEX32 = re.compile(r"[0-9a-f]{32}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
FIELDS = {"schema","boot","invocation","serial_sha","checked_boot_us","checks","authorizes_execution"}


def _hex(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def _integer(value):
    return type(value) is int and 0 <= value <= 2**53-1


def unknown(state="UNAVAILABLE"):
    return dict(schema=DISPLAY,state=state,age_seconds=None,
                checks=dict.fromkeys(CHECKS,"UNKNOWN"),authorizes_execution=False)


def validate_display(v):
    if (type(v) is not dict or set(v)!=set(unknown()) or v["schema"]!=DISPLAY
            or type(v["state"]) is not str or v["state"] not in STATES
            or v["authorizes_execution"] is not False):
        raise ValueError("CLOSEOUT_DISPLAY")
    if v["state"] in ("UNAVAILABLE","STALE"):
        if v!=unknown(v["state"]):raise ValueError("CLOSEOUT_UNKNOWN")
        return v
    _checks(v["checks"])
    if (not _integer(v["age_seconds"]) or v["age_seconds"]>=MAX_AGE
            or v["state"]!=_state(v["checks"])):
        raise ValueError("CLOSEOUT_STATE")
    return v


def _checks(v):
    if (type(v) is not dict or set(v)!=set(CHECKS)
            or any(type(x) is not str or x not in RESULTS for x in v.values())):
        raise ValueError("CLOSEOUT_CHECKS")


def _state(checks):
    return "FAIL" if "FAIL" in checks.values() else (
        "PASS" if all(x=="PASS" for x in checks.values()) else "UNKNOWN")


def encode_result(binding, checked_boot_us, checks):
    """Pure serialization only. The caller does not gain any authority."""
    _checks(checks)
    if (type(binding) is not dict or set(binding)!={"boot","invocation","serial_sha"}
            or not _hex(binding["boot"],HEX32) or not _hex(binding["invocation"],HEX32)
            or not _hex(binding["serial_sha"],HEX64) or not _integer(checked_boot_us)):
        raise ValueError("CLOSEOUT_BINDING")
    return json.dumps(dict(schema=SCHEMA,**binding,checked_boot_us=checked_boot_us,
                           checks=checks,authorizes_execution=False),
                      sort_keys=True,separators=(",",":")).encode()


def _validated_report(raw, binding, now_us):
    if not 0<len(raw)<=custody.MAX_BYTES or not _integer(now_us):
        raise ValueError("CLOSEOUT_SIZE")
    v=json.loads(raw.decode("utf-8"),object_pairs_hook=custody.unique)
    if type(v) is not dict or set(v)!=FIELDS or v["schema"]!=SCHEMA or v["authorizes_execution"] is not False:
        raise ValueError("CLOSEOUT_SCHEMA")
    checks=v["checks"]
    b={k:v[k] for k in ("boot","invocation","serial_sha")}
    # Validate canonical field types even if the caller's binding is wrong.
    encode_result(b,v["checked_boot_us"],checks)
    if binding!=b or v["checked_boot_us"]>now_us:
        raise ValueError("CLOSEOUT_BINDING")
    age=(now_us-v["checked_boot_us"])//1000000
    return age,checks


def parse(raw,binding,now_us):
    age,checks=_validated_report(raw,binding,now_us)
    if age>=MAX_AGE:return unknown("STALE")
    return validate_display(dict(schema=DISPLAY,state=_state(checks),
        age_seconds=age,checks=checks,authorizes_execution=False))


HISTORY_SCHEMA="jotasks-tap-closeout-history-v1"


def no_history():
    return dict(schema=HISTORY_SCHEMA,state="UNAVAILABLE",age_seconds=None,
                checks=dict.fromkeys(CHECKS,"UNKNOWN"),authorizes_execution=False)


def validate_history(v):
    if (type(v) is not dict or set(v)!=set(no_history())
            or v["schema"]!=HISTORY_SCHEMA or v["authorizes_execution"] is not False):
        raise ValueError("CLOSEOUT_HISTORY")
    if v==no_history():return v
    _checks(v["checks"])
    if (not _integer(v["age_seconds"]) or
            v["state"]!="HISTORICAL_"+_state(v["checks"])):
        raise ValueError("CLOSEOUT_HISTORY_STATE")
    return v


def parse_pair(raw,binding,now_us):
    age,checks=_validated_report(raw,binding,now_us)
    fresh=unknown("STALE") if age>=MAX_AGE else validate_display(
        dict(schema=DISPLAY,state=_state(checks),age_seconds=age,
             checks=checks,authorizes_execution=False))
    history=validate_history(dict(schema=HISTORY_SCHEMA,
        state="HISTORICAL_"+_state(checks),age_seconds=age,
        checks=checks,authorizes_execution=False))
    return fresh,history


def _read_from(run, uid, binding, now_us, *, pair=False):
    # Reuse the existing host evidence custody checks. Fixture seam only;
    # live path and uid are fixed and never caller-controlled.
    fd=os.open(run,custody.DIR_FLAGS)
    try:
        if not custody.directory_ok(os.fstat(fd),uid):raise ValueError("CLOSEOUT_RUN")
        parent=os.open(DIRECTORY,custody.DIR_FLAGS,dir_fd=fd)
        try:
            if not custody.directory_ok(os.fstat(parent),uid):raise ValueError("CLOSEOUT_DIR")
            child=os.open(FILENAME,custody.FILE_FLAGS,dir_fd=parent)
            with os.fdopen(child,"rb") as f:
                before=os.fstat(f.fileno())
                if not custody.file_ok(before,uid):raise ValueError("CLOSEOUT_FILE")
                raw=f.read(custody.MAX_BYTES+1)
                after=os.fstat(f.fileno())
                named=os.stat(FILENAME,dir_fd=parent,follow_symlinks=False)
                if (len(raw)!=before.st_size or custody.identity(before)!=custody.identity(after)
                        or custody.identity(after)!=custody.identity(named)):
                    raise ValueError("CLOSEOUT_CHANGED")
            if not os.path.samestat(os.fstat(parent),os.stat(DIRECTORY,dir_fd=fd,follow_symlinks=False)):
                raise ValueError("CLOSEOUT_DIR_CHANGED")
            return (parse_pair if pair else parse)(raw,binding,now_us)
        finally:os.close(parent)
    finally:os.close(fd)


def read(binding):
    if binding is None:return unknown()
    try:
        return _read_from("/run",0,binding,time.clock_gettime_ns(time.CLOCK_BOOTTIME)//1000)
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        return unknown()


def read_pair(binding):
    """Single custody-checked read; history is never current evidence."""
    if binding is None:return unknown(),no_history()
    try:
        return _read_from("/run",0,binding,time.clock_gettime_ns(time.CLOCK_BOOTTIME)//1000,pair=True)
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        return unknown(),no_history()
