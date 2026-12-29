# SPDX-License-Identifier: EUPL-1.2
"""Read-only independent health observation, not a receipt issuer.

Reuse the three approved passive SMART roles, never invoke smartctl,
access a disk node, scan rescue media, or modify smartd/JoData. This
adapter is intentionally non-authorizing and does not import user
configuration or accept caller-supplied device paths in its live entry.
"""
from datetime import datetime
import hashlib
import json
import re
import os
from pathlib import Path
import stat
import time

from . import host_resource_reader as resources
from . import kernel_observation as view
from . import project_host_evidence as custody
from . import project_host_review as review
from . import project_kernel_review as kernel
from .resource_policy import read_linux_snapshot
from .routine_policy import boot_id

SMART_DIR = Path("/var/lib/smartmontools")
SMART_CONFIG = Path("/etc/smartd.conf")
MANIFEST = Path("/etc/jotasks/passive-smart.json")
MANIFEST_SCHEMA = "jotasks-passive-smart-local-v1"
ROLES = frozenset({"system","usb","sata"})
TAIL_LIMIT = 8192
CONFIG_LIMIT = 32768
MAX_COLLECTION_SECONDS = 10

def parse_health(role, raw, now):
    if role not in ROLES or not raw or len(raw)>TAIL_LIMIT or not raw.endswith(b"\n"):
        raise ValueError("SMART_RECORD")
    stamp,*fields=raw.decode("ascii").strip().rstrip(";").split(";")
    if len(stamp)!=19:
        raise ValueError("SMART_CLOCK")
    parsed=datetime.strptime(stamp,"%Y-%m-%d %H:%M:%S")
    # Reject ambiguous/nonexistent local times, rather than guess a DST fold.
    options={int(parsed.replace(fold=fold).timestamp()) for fold in (0,1)}
    if len(options)!=1:
        raise ValueError("SMART_CLOCK_AMBIGUOUS")
    recorded=options.pop()
    if datetime.fromtimestamp(recorded)!=parsed or not 0<=now-recorded<=review.MAX_SMART_AGE_SECONDS:
        raise ValueError("SMART_STALE")
    fields=[f.strip() for f in fields]
    ata=role=="sata"
    width=3 if ata else 2
    if len(fields)%width or len(fields)>512:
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
    return review.Health(role,recorded,healthy)

def read_protected(path,*,tail=False):
    custody.require_custody()
    for parent in path.parents:
        if not custody.directory_ok(parent.lstat(),0):
            raise ValueError("SMART_ANCESTOR")
    fd=os.open(path,custody.FILE_FLAGS)
    with os.fdopen(fd,"rb") as f:
        before=os.fstat(f.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=0 or before.st_nlink!=1
                or before.st_mode&0o022 or not before.st_size):
            raise ValueError("SMART_METADATA")
        if tail:
            offset=max(0,before.st_size-TAIL_LIMIT)
            f.seek(offset)
            raw=f.read(TAIL_LIMIT+1)
        else:
            offset=0
            raw=f.read(CONFIG_LIMIT+1)
        after=os.fstat(f.fileno())
        if (len(raw)!=before.st_size-offset
                or len(raw)>(TAIL_LIMIT if tail else CONFIG_LIMIT)
                or custody.identity(before)!=custody.identity(after)
                or custody.identity(after)!=custody.identity(path.lstat())):
            raise ValueError("SMART_CHANGED")
    if tail:
        if not raw.endswith(b"\n"):raise ValueError("SMART_PARTIAL_RECORD")
        lines=raw.splitlines(keepends=True)
        if not lines or (offset and len(lines)<2):
            raise ValueError("SMART_RECORD_TRUNCATED")
        return lines[-1]
    return raw

def smart_service():
    raw=view.command(["/usr/bin/systemctl","show","smartmontools.service",
                      "-p","ActiveState","-p","SubState","-p","MainPID",
                      "-p","InvocationID","-p","FragmentPath","-p","DropInPaths","-p","ExecStart"])
    pairs=[line.split("=",1) for line in raw.splitlines()]
    result=dict(pairs)
    if len(pairs)!=len(result) or set(result)!={"ActiveState","SubState","MainPID",
            "InvocationID","FragmentPath","DropInPaths","ExecStart"}:
        raise ValueError("SMART_SERVICE")
    if (result["ActiveState"]!="active" or result["SubState"]!="running"
            or result["FragmentPath"]!="/usr/lib/systemd/system/smartmontools.service"
            or result["DropInPaths"] or not view.ID.fullmatch(result["InvocationID"])
            or not result["MainPID"].isascii() or not result["MainPID"].isdecimal()
            or int(result["MainPID"])<=1
            or not result["ExecStart"].startswith("{ path=/usr/sbin/smartd ;")
            or "argv[]=/usr/sbin/smartd -n $smartd_opts ;" not in result["ExecStart"]):
        raise ValueError("SMART_SERVICE")
    return result

def validate_manifest(raw):
    if not 0<len(raw)<=4096:raise ValueError("SMART_MANIFEST_SIZE")
    v=json.loads(raw.decode("utf-8"),object_pairs_hook=custody.unique)
    if (type(v) is not dict or set(v)!={"schema","config_sha256","roles"}
            or v["schema"]!=MANIFEST_SCHEMA or type(v["config_sha256"]) is not str
            or not re.fullmatch(r"[0-9a-f]{64}",v["config_sha256"])
            or type(v["roles"]) is not dict or set(v["roles"])!=ROLES):
        raise ValueError("SMART_MANIFEST")
    for role,name in v["roles"].items():
        suffix="ata" if role=="sata" else "nvme"
        if (type(name) is not str or len(name)>240
                or not re.fullmatch(r"attrlog\.[A-Za-z0-9_.-]+\."+suffix+r"\.csv",name)):
            raise ValueError("SMART_ROLE_PATH")
    if len(set(v["roles"].values()))!=len(ROLES):
        raise ValueError("SMART_ROLE_DUPLICATE")
    return v

def collect_smart(now,manifest):
    # The only public collector reads its manifest from the protected path.
    # This internal seam is also used for explicitly non-authorizing diagnostics.
    manifest=validate_manifest(json.dumps(manifest).encode())

    first=smart_service()
    config=read_protected(SMART_CONFIG)
    if hashlib.sha256(config).hexdigest()!=manifest["config_sha256"]:
        raise ValueError("SMART_ALLOWLIST_CHANGED")
    health=tuple(parse_health(role,read_protected(SMART_DIR/name,tail=True),now)
                 for role,name in sorted(manifest["roles"].items()))
    if smart_service()!=first or read_protected(SMART_CONFIG)!=config:
        raise ValueError("SMART_SERVICE_CHANGED")
    return health

def require_unprivileged():
    if not hasattr(os,"geteuid") or not hasattr(time,"CLOCK_BOOTTIME") or os.geteuid()==0:
        raise ValueError("UNPRIVILEGED_LINUX_DIAGNOSTIC_REQUIRED")

def _collect(manifest):
    """Fresh passive review; raw recovery inactivity always remains unknown.

    No worker status or supplied boolean is accepted as evidence. This live
    diagnostic still needs a separately reviewed trusted deployment before
    an issuer could consume it. Never call it in a privileged interpreter
    from a user-writable source checkout.
    """
    require_unprivileged()
    boot=boot_id()
    started=time.monotonic()
    now=int(time.time())
    mono=time.clock_gettime(time.CLOCK_BOOTTIME)
    try:health=collect_smart(now,manifest);smart_ok=True
    except (OSError,ValueError,TypeError,OverflowError,KeyError):
        health=();smart_ok=False
    qualified=kernel.read()
    try:
        # Use the existing resource reader, in the unprivileged user context.
        measured=resources.validate(resources.read_observation(read_linux_snapshot()))
    except (OSError,ValueError,TypeError,OverflowError):
        measured=resources.observation(ram=None,free=None,memory=None,io=None,swap=None,archive="unknown")
    end=int(time.time())
    end_mono=time.clock_gettime(time.CLOCK_BOOTTIME)
    if (boot_id()!=boot or end<now or time.monotonic()-started>MAX_COLLECTION_SECONDS
            or abs((end-now)-(end_mono-mono))>2):
        raise ValueError("COLLECTION_CHANGED")
    # Age from actual kernel end, not the time we reread its report.
    checked=now
    if qualified is not None:
        checked=min(checked,end-int(max(0,end_mono-qualified["end_boot_us"]/1e6)+.999999))
    return review.Review(boot,checked,int(mono),smart_ok,smart_ok,health,
                         qualified is not None,
                         qualified["error_count"] if qualified is not None else -1,
                         False,measured)

def collect():
    """Fixed root-owned local manifest; never accepts a caller's path or flags."""
    require_unprivileged()
    try:manifest=validate_manifest(read_protected(MANIFEST))
    except (OSError,ValueError,TypeError,OverflowError,KeyError):
        manifest=None
    return _collect(manifest)


def main(argv=None):
    """Explicit local read-only diagnosis; output contains aggregates only."""
    import argparse
    parser=argparse.ArgumentParser(description="Passive host health diagnosis (no execution or hardware action)")
    parser.add_argument("--local",action="store_true",required=True,
                        help="read local existing observations without modifying services or devices")
    parser.parse_args(argv)
    out={"schema":"jotasks-passive-health-summary-v1","mode":"observation_only",
         "state":"unavailable","authorizes_execution":False,"host_receipt_created":False}
    rc=2
    try:
        captured=collect()
        assessment=review.assess(captured,None,int(time.time()),boot_id())
        if "REVIEW_INVALID_OR_STALE" in assessment["reasons"]:
            raise ValueError("STALE")
        out.update(state="observed",smart_monitor_active=captured.smart_monitor_active,
                   smart_allowlist_verified=captured.smart_allowlist_verified,
                   smart={role: next((x.unremarkable for x in captured.smart if x.role==role),None)
                          for role in sorted(ROLES)},
                   kernel_window_complete=captured.kernel_window_complete,
                   kernel_error_count=captured.kernel_error_count if captured.kernel_window_complete else None,
                   resources=resources.validate(captured.resources),
                   reasons=assessment["reasons"])
        rc=0
    except (OSError,ValueError,TypeError,KeyError,OverflowError,AttributeError,RecursionError):
        pass
    print(json.dumps(out,sort_keys=True))
    return rc

if __name__=="__main__":
    raise SystemExit(main())
