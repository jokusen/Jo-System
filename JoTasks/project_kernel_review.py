# SPDX-License-Identifier: EUPL-1.2
"""Read-only, finite-window kernel evidence adapter for a future collector.

No assertion of host stability, no root file writer or execution authority.
An older unqualified observer must not pass this qualification.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import time
from . import kernel_observation as view
from . import project_host_evidence as custody

MONITOR = Path("/usr/local/lib/jotasks-host-monitor/kernel_monitor.py")
UNIT = Path("/etc/systemd/system/jotasks-kernel-monitor.service")
# Generated from the reviewed source payloads, not from caller parameters.
PINS = {
    MONITOR:"404a836ec528882c7878d4f58540460a35e4b3ac534db80bb81836459f0bd9bc",
    UNIT:"28ad46309d48ea2ec524a08b0aa52e1bdc4baf95a113cb37bbc4385192bb37f4",
}
MAX_AGE_US = 60_000_000  # preserve the existing review freshness ceiling
MIN_WINDOW_US = 60_000_000

def pinned_file(path,expected):
    custody.require_custody()
    # Check every ancestor without following symlinks. The root-owned paths
    # are not writable by the worker. No user-writable source is imported.
    for parent in path.parents:
        if not custody.directory_ok(parent.lstat(),0):
            return False
    fd=os.open(path,custody.FILE_FLAGS)
    with os.fdopen(fd,"rb") as f:
        before=os.fstat(f.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=0 or before.st_nlink!=1
                or stat.S_IMODE(before.st_mode)!=0o444 or not 0<before.st_size<=65536):
            return False
        raw=f.read(65537)
        return (len(raw)==before.st_size and hashlib.sha256(raw).hexdigest()==expected
                and custody.identity(before)==custody.identity(os.fstat(f.fileno()))
                ==custody.identity(path.lstat()))

def service():
    fields=("ActiveState","SubState","MainPID","InvocationID","User","FragmentPath",
            "DropInPaths","ExecStart","NoNewPrivileges","ProtectSystem","ProtectHome",
            "PrivateNetwork","CapabilityBoundingSet","DevicePolicy","DeviceAllow","NRestarts")
    args=["/usr/bin/systemctl","show",view.UNIT]
    for name in fields:args.extend(["-p",name])
    result={}
    devices=[]
    for line in view.command(args).splitlines():
        key,value=line.split("=",1)
        if key=="DeviceAllow":
            devices.append(value)
        else:
            if key in result:raise ValueError("DUPLICATE_SERVICE_PROPERTY")
            result[key]=value
    result["DeviceAllow"]=tuple(sorted(devices))
    if set(result)!=set(fields):raise ValueError("SERVICE_PROPERTIES")
    return result

def expected_service(p):
    required={"ActiveState":"active","SubState":"running","User":"root",
              "FragmentPath":str(UNIT),"DropInPaths":"","NoNewPrivileges":"yes",
              "ProtectSystem":"strict","ProtectHome":"yes","PrivateNetwork":"yes",
              "CapabilityBoundingSet":"cap_syslog","DevicePolicy":"closed",
              "DeviceAllow":("/dev/kmsg r","char-rtc r"),"NRestarts":"0"}
    # systemd's ExecStart text contains additional execution metadata.
    expected="argv[]=/usr/bin/python3 -B -I "+str(MONITOR)+" ;"
    return (all(p.get(k)==v for k,v in required.items())
            and type(p.get("ExecStart")) is str and p["ExecStart"].count("argv[]=")==1
            and expected in p["ExecStart"]
            and p["ExecStart"].startswith("{ path=/usr/bin/python3 ;")
            and view.ID.fullmatch(p.get("InvocationID","")) is not None
            and p.get("MainPID","").isascii() and p["MainPID"].isdecimal()
            and int(p["MainPID"])>1)

def from_row(row,p,boot,now_us,boot_now_us):
    if not expected_service(p):raise ValueError("OBSERVER_NOT_PINNED")
    display=view.from_row(row,p,boot,now_us)
    if display["state"] not in ("OBSERVED_MATCHES","NO_KERNEL_ACTIVITY"):
        raise ValueError("OBSERVER_NOT_SETTLED")
    q=view.decode_json(row["MESSAGE"]).get("qualification")
    if type(q) is not dict or q.get("qualified_window") is not True:
        raise ValueError("WINDOW_NOT_QUALIFIED")
    start,end=q["start_us"],q["end_us"]
    stamp=int(row["__MONOTONIC_TIMESTAMP"])
    if (not MIN_WINDOW_US<=end-start or not 0<=now_us-end<=MAX_AGE_US
            or end>stamp or not 0<=stamp-end<=MAX_AGE_US
            or not view.integer(boot_now_us)
            or not 0<=boot_now_us-q["end_boot_us"]<=MAX_AGE_US
            or abs((now_us-end)-(boot_now_us-q["end_boot_us"]))>2_000_000):
        raise ValueError("WINDOW_STALE_OR_FUTURE")
    # Keep errors visible rather than claiming that a qualified window is healthy.
    return dict(qualified_window=True,error_count=q["error_count"],
                start_us=start,end_us=end,end_boot_us=q["end_boot_us"],authorizes_execution=False)

def read():
    try:
        if not all(pinned_file(path,digest) for path,digest in PINS.items()):
            return None
        p=service()
        if not expected_service(p):return None
        boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-","")
        if not view.ID.fullmatch(boot):return None
        raw=view.command(["/usr/bin/journalctl","-b","-u",view.UNIT,"-n","1","--no-pager","-o","json",
                         "--output-fields=MESSAGE,_UID,_PID,_SYSTEMD_UNIT,_SYSTEMD_INVOCATION_ID,_BOOT_ID,__MONOTONIC_TIMESTAMP",
                         "_PID="+p["MainPID"],"_SYSTEMD_INVOCATION_ID="+p["InvocationID"]])
        if (service()!=p or not all(pinned_file(path,digest) for path,digest in PINS.items())
                or Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-","")!=boot):
            return None
        return from_row(view.decode_json(raw),p,boot,time.monotonic_ns()//1000,
                        time.clock_gettime_ns(time.CLOCK_BOOTTIME)//1000)
    except (OSError,ValueError,TypeError,KeyError,OverflowError,subprocess.SubprocessError,RecursionError):
        return None
