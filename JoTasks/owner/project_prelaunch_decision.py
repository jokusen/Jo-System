"""Exact protected decision review, in private fixtures only.

No root publisher, production reader, approval API or dispatch. A matching
record retires an existing review; it does not authorize any operation.
"""
from dataclasses import asdict
import hashlib
import json
import os

import project_host_evidence as custody
import project_prelaunch_contract as c

SCHEMA="jotasks-prelaunch-decision-review-v1"
DIRECTORY="prelaunch-decision-fixture"
FILENAME="decision.json"


def digest(record):
    raw=json.dumps(asdict(record),sort_keys=True,separators=(",",":"),
                   allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def validate(raw,intent,measured,current,*,now,boot_now,boot,revoked):
    verdict=c.review(intent,measured,current,now=now,boot_now=boot_now,
                     boot=boot,consumed=False,revoked=revoked)
    if verdict["result"]!="MATCH_REVIEW_ONLY":
        raise ValueError(verdict["result"])
    if type(raw) is not bytes or not 0<len(raw)<=custody.MAX_BYTES:
        raise ValueError("DECISION_SIZE")
    v=json.loads(raw.decode("utf-8"),object_pairs_hook=custody.unique)
    if type(v) is not dict or set(v)!={"schema","decision_id","intent_digest",
            "observation_digest","checked_at","checked_boot","expires_at",
            "expires_boot","mode"}:
        raise ValueError("DECISION_FIELDS")
    if (v["schema"]!=SCHEMA or v["mode"]!="review_only"
            or not c.matches(c.REQUEST,v["decision_id"])
            or v["decision_id"]=="0"*32
            or v["intent_digest"]!=digest(intent)
            or v["observation_digest"]!=digest(measured)
            or not all(c.integer(v[k],1) for k in ("checked_at","checked_boot",
                                                    "expires_at","expires_boot"))
            or not measured.checked_at<=v["checked_at"]<=current.checked_at<=now
            or not measured.checked_boot<=v["checked_boot"]<=current.checked_boot<=boot_now
            or not now<v["expires_at"]<=intent.expires_at
            or not boot_now<v["expires_boot"]<=intent.expires_boot
            or not 0<v["expires_at"]-v["checked_at"]<=c.MAX_AGE
            or v["expires_boot"]-v["checked_boot"]!=v["expires_at"]-v["checked_at"]
            or abs((now-v["checked_at"])-(boot_now-v["checked_boot"]))>2):
        raise ValueError("DECISION_BINDING")
    return v["decision_id"],hashlib.sha256(raw).hexdigest()


def _read_fixture(run,uid,intent,measured,current,**clock):
    """Reuse the established protected-file custody pattern; no writer."""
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
            if (not os.path.samestat(os.fstat(parent),os.stat(DIRECTORY,dir_fd=fd,follow_symlinks=False))
                    or not os.path.samestat(os.fstat(fd),os.stat(run,follow_symlinks=False))):
                raise ValueError("PARENT_CHANGED")
            return validate(raw,intent,measured,current,**clock)
        finally:os.close(parent)
    finally:os.close(fd)
