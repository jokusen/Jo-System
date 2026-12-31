"""Read-only trust boundary for a separate, exact parallel-offline scope.

No publisher, root operations, or legacy host-stability assertion.
"""
import json
import os
import time
import project_host_evidence as custody
import project_regression as regression
from project_schedule import integer, KEY, DIGEST
from routine_policy import boot_id

PROFILE = "jotasks-scheduled-parallel-offline-v1"
SCHEMA = "jotasks-scoped-evidence-v2"
DIRECTORY = "jotasks-scoped-evidence"
FILENAME = "attestation.json"
MAX_AGE = 60

def boot_seconds():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)//1000000000

def validate(raw, now, boot, key, generation, policy, boot_now):
    if (not 0<len(raw)<=custody.MAX_BYTES or not integer(now,1)
            or not integer(boot_now,1)
            or type(boot) is not str or not custody.BOOT.fullmatch(boot)
            or type(key) is not str or not KEY.fullmatch(key)
            or not integer(generation,1) or type(policy) is not str or not DIGEST.fullmatch(policy)):
        raise ValueError("SCOPED_IDENTITY")
    v=json.loads(raw.decode("utf-8"),object_pairs_hook=custody.unique)
    if type(v) is not dict or set(v)!={"schema","scope","boot_id","project","generation",
            "policy","source_digest","checked_at","expires_at","checked_boot","expires_boot","scoped_review_passed"}:
        raise ValueError("SCOPED_FIELDS")
    if (v["schema"]!=SCHEMA or v["scope"]!=PROFILE or v["boot_id"]!=boot
            or v["project"]!=key or not integer(v["generation"],1) or v["generation"]!=generation
            or v["policy"]!=policy or v["source_digest"]!=regression.SOURCE_DIGEST
            or v["scoped_review_passed"] is not True
            or not integer(v["checked_at"],1) or not integer(v["expires_at"],1)
            or not 0<v["expires_at"]-v["checked_at"]<=MAX_AGE
            or not v["checked_at"]<=now<v["expires_at"]
            or not integer(v["checked_boot"],1) or not integer(v["expires_boot"],1)
            or not v["checked_boot"]<=boot_now<v["expires_boot"]
            or v["expires_boot"]-v["checked_boot"]!=v["expires_at"]-v["checked_at"]
            or abs((now-v["checked_at"])-(boot_now-v["checked_boot"]))>2):
        raise ValueError("SCOPED_BINDING")
    return v["checked_at"]

def _read_from(run, uid, now, boot, key, generation, policy, boot_now):
    fd=os.open(run,custody.DIR_FLAGS)
    try:
        if not custody.directory_ok(os.fstat(fd),uid):raise ValueError("RUN_METADATA")
        parent=os.open(DIRECTORY,custody.DIR_FLAGS,dir_fd=fd)
        try:
            if not custody.directory_ok(os.fstat(parent),uid):raise ValueError("PARENT_METADATA")
            with os.fdopen(os.open(FILENAME,custody.FILE_FLAGS,dir_fd=parent),"rb") as stream:
                before=os.fstat(stream.fileno())
                if not custody.file_ok(before,uid):raise ValueError("FILE_METADATA")
                raw=stream.read(custody.MAX_BYTES+1)
                after=os.fstat(stream.fileno())
                named=os.stat(FILENAME,dir_fd=parent,follow_symlinks=False)
                if (len(raw)!=before.st_size or custody.identity(before)!=custody.identity(after)
                        or custody.identity(after)!=custody.identity(named)):
                    raise ValueError("FILE_CHANGED")
            if not os.path.samestat(os.fstat(parent),os.stat(DIRECTORY,dir_fd=fd,follow_symlinks=False)):
                raise ValueError("PARENT_CHANGED")
            return validate(raw,now,boot,key,generation,policy,boot_now)
        finally:os.close(parent)
    finally:os.close(fd)

def read(key,generation,policy):
    try:
        return _read_from("/run",0,int(time.time()),boot_id(),key,generation,policy,boot_seconds())
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        return None
