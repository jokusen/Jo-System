# SPDX-License-Identifier: EUPL-1.2
"""Read-only trust boundary for independent local host attestation.

No writer, privilege acquisition, device probing or automatic attestation.
A root-owned, boot-bound receipt is necessary, never sufficient for dispatch.
"""
import json
import os
import re
import stat
import time

from .project_schedule import MAX_EVIDENCE_AGE, integer
from .routine_policy import boot_id

SCHEMA = "jotasks-local-host-evidence-v1"
SCOPE = "jotasks-scheduled-offline-v1"
DIRECTORY = "jotasks-host-evidence"
FILENAME = "attestation.json"
MAX_BYTES = 2048
BOOT = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
CUSTODY_SUPPORTED = (os.name == "posix" and all(hasattr(os, flag) for flag in
                    ("O_DIRECTORY","O_NOFOLLOW","O_NONBLOCK","O_CLOEXEC"))
                    and os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd)
DIR_FLAGS = (os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC) if CUSTODY_SUPPORTED else None
FILE_FLAGS = (os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC) if CUSTODY_SUPPORTED else None

def require_custody():
    if not CUSTODY_SUPPORTED:
        raise ValueError("POSIX_CUSTODY_UNAVAILABLE")

def unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("DUPLICATE")
        out[key] = value
    return out

def validate(raw, now, boot):
    if not 0 < len(raw) <= MAX_BYTES or not integer(now,1) or not BOOT.fullmatch(boot):
        raise ValueError("EVIDENCE_SIZE_OR_CLOCK")
    v = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if type(v) is not dict or set(v) != {"schema","scope","boot_id",
            "checked_at","expires_at","host_verified_stable","rescue_state"}:
        raise ValueError("EVIDENCE_FIELDS")
    if (v["schema"] != SCHEMA or v["scope"] != SCOPE or v["boot_id"] != boot
        or v["host_verified_stable"] is not True or v["rescue_state"] != "inactive"
        or not integer(v["checked_at"],1) or not integer(v["expires_at"],1)
        or not 0 < v["expires_at"]-v["checked_at"] <= MAX_EVIDENCE_AGE
        or not v["checked_at"] <= now < v["expires_at"]):
        raise ValueError("EVIDENCE_SCOPE_OR_FRESHNESS")
    return (True,"inactive",v["checked_at"])

def directory_ok(s, uid):
    return stat.S_ISDIR(s.st_mode) and s.st_uid == uid and not s.st_mode & 0o022

def file_ok(s, uid):
    return (stat.S_ISREG(s.st_mode) and s.st_uid == uid and s.st_nlink == 1
            and stat.S_IMODE(s.st_mode) in (0o644,0o444) and 0 < s.st_size <= MAX_BYTES)

def identity(s):
    return (s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)

def _read_from(run, uid, now, boot):
    # Private fixture seam. Production entry point fixes /run and uid 0.
    require_custody()
    fd = os.open(run,DIR_FLAGS)
    try:
        if not directory_ok(os.fstat(fd),uid):
            raise ValueError("RUN_METADATA")
        parent = os.open(DIRECTORY,DIR_FLAGS,dir_fd=fd)
        try:
            if not directory_ok(os.fstat(parent),uid):
                raise ValueError("PARENT_METADATA")
            child = os.open(FILENAME,FILE_FLAGS,dir_fd=parent)
            with os.fdopen(child,"rb") as stream:
                before = os.fstat(stream.fileno())
                if not file_ok(before,uid):
                    raise ValueError("FILE_METADATA")
                raw = stream.read(MAX_BYTES+1)
                after = os.fstat(stream.fileno())
                named = os.stat(FILENAME,dir_fd=parent,follow_symlinks=False)
                if (len(raw)!=before.st_size or identity(before)!=identity(after)
                        or identity(after)!=identity(named)):
                    raise ValueError("FILE_CHANGED")
            if not os.path.samestat(os.fstat(parent),os.stat(DIRECTORY,dir_fd=fd,follow_symlinks=False)):
                raise ValueError("PARENT_CHANGED")
            return validate(raw,now,boot)
        finally:
            os.close(parent)
    finally:
        os.close(fd)

def read():
    try:
        return _read_from("/run",0,int(time.time()),boot_id())
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        return None
