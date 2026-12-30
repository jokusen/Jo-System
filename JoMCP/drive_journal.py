# SPDX-License-Identifier: EUPL-1.2
"""Durable single-writer receipt for the JoMCP Drive refresh candidate.

Software seam, not a production scheduler, queue, or permission.
Only synthetic transport tests in this delivery. No CLI or live entrypoint.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
try:
    import fcntl
except ImportError:
    fcntl=None

from JoMCP import drive_status as drive
from JoMCP import status_refresh as refresh
from JoMCP import status_snapshot as snapshot

SCHEMA="jomcp-drive-receipt-v1"
NAME="receipt.json"
FIELDS={"schema","file_id","phase","known_sha","known_at","pending_sha",
        "pending_at","last_at","next_at","failures"}
DIGEST=re.compile(r"[a-f0-9]{64}\Z")
MAX_TIME=2**53-1


def need(ok,reason):
    if not ok:raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def stamp(clock):
    return refresh._clock(clock)


def _validate(v,file_id):
    need(type(v) is dict and set(v)==FIELDS and v["schema"]==SCHEMA
         and type(file_id) is str and drive.ID.fullmatch(file_id)
         and v["file_id"]==file_id,"RECEIPT_SCOPE")
    need(v["phase"] in ("ready","pending") and type(v["known_sha"]) is str
         and DIGEST.fullmatch(v["known_sha"]),"RECEIPT_STATE")
    need(all(type(v[k]) is int and 0<=v[k]<=MAX_TIME
             for k in ("known_at","last_at","next_at"))
         and v["known_at"]<=v["last_at"]<=v["next_at"]
         and type(v["failures"]) is int and 0<=v["failures"]<=4,"RECEIPT_TIME")
    if v["phase"]=="ready":
        need(v["pending_sha"] is None and v["pending_at"] is None,"READY_FIELDS")
    else:
        need(type(v["pending_sha"]) is str and DIGEST.fullmatch(v["pending_sha"])
             and v["pending_sha"]!=v["known_sha"]
             and type(v["pending_at"]) is int
             and v["known_at"]<v["pending_at"]<=v["last_at"],"PENDING_FIELDS")
    return v


def _encode(v):
    return json.dumps(v,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


@contextmanager
def _directory(directory):
    refresh._supported()
    p=Path(directory).absolute()
    identity=refresh._private_dir(p)
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        s=os.fstat(fd)
        need((s.st_dev,s.st_ino)==identity,"RECEIPT_DIRECTORY_CHANGED")
        # No second job queue. Serialize only writers to this private receipt.
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield fd,lambda:need(refresh._private_dir(p)==identity,"RECEIPT_DIRECTORY_CHANGED")
    finally:os.close(fd)


def _load(fd,file_id):
    raw=refresh._read(fd,NAME)
    v=_validate(json.loads(raw,object_pairs_hook=snapshot._pairs),file_id)
    need(_encode(v)==raw,"RECEIPT_ENCODING")
    return v


def _save(fd,check,old,new,file_id):
    check()
    raw=_encode(_validate(new,file_id))
    need(len(raw)<=snapshot.MAX_BYTES,"RECEIPT_SIZE")
    if old is not None:
        need(_load(fd,file_id)==old,"RECEIPT_CHANGED")
    else:
        # Explicit provisioning only. Never infer initial state from missing
        # receipt during normal scheduled operation.
        try:refresh._read(fd,NAME)
        except FileNotFoundError:pass
        else:raise ValueError("RECEIPT_EXISTS")
    tmp=".receipt-"+secrets.token_hex(16)
    out=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,
                0o600,dir_fd=fd)
    try:
        with os.fdopen(out,"wb") as f:
            f.write(raw);f.flush();os.fsync(f.fileno())
        check()
        if old is None:
            # No overwrite on initialization.
            os.link(tmp,NAME,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
            os.unlink(tmp,dir_fd=fd)
        else:
            need(_load(fd,file_id)==old,"RECEIPT_CHANGED")
            os.replace(tmp,NAME,src_dir_fd=fd,dst_dir_fd=fd)
        os.fsync(fd)
        check()
        need(_load(fd,file_id)==new,"RECEIPT_READBACK")
    finally:
        try:os.unlink(tmp,dir_fd=fd)
        except FileNotFoundError:pass


def initialize(directory,file_id,verified_raw,clock=time.time):
    """Explicit local provisioning seam using independently verified bytes."""
    now=stamp(clock)
    v=drive.validate(verified_raw,now,max_age=2**53)
    initial=dict(schema=SCHEMA,file_id=file_id,phase="ready",known_sha=digest(verified_raw),
        known_at=v["observed_at"],pending_sha=None,pending_at=None,last_at=now,
        next_at=max(now,v["observed_at"]+drive.INTERVAL),failures=0)
    with _directory(directory) as (fd,check):
        _save(fd,check,None,initial,file_id)


def _delay(state,now):
    failures=min(state["failures"]+1,4)
    return dict(state,failures=failures,last_at=now,
                next_at=now+min(3600,drive.INTERVAL*2**(failures-1)))


def _accepted(state,now):
    return dict(state,phase="ready",known_sha=state["pending_sha"],
                known_at=state["pending_at"],pending_sha=None,pending_at=None,
                failures=0,last_at=now,next_at=now+drive.INTERVAL)


def run(directory,file_id,transport,collect,clock=time.time):
    """One bounded scheduling decision; pending attempts reconcile read-only.

    The caller must separately supply approved transport, resources, and
    scheduling. No automatic replay even if the old remote digest is seen.
    A mismatched or uncertain baseline requires review.
    """
    with _directory(directory) as (fd,check):
        state=_load(fd,file_id)
        now=stamp(clock)
        need(now>=state["last_at"],"CLOCK_ROLLBACK")
        if now<state["next_at"]:return "WAIT"
        if state["phase"]=="pending":
            try:
                raw=drive.read_checked(transport,file_id)
                v=drive.validate(raw,stamp(clock),max_age=2**53)
                matched=(digest(raw)==state["pending_sha"] and
                         v["observed_at"]==state["pending_at"])
            except (OSError,ValueError,TypeError,RuntimeError,KeyError,subprocess.SubprocessError):
                matched=False
            now=stamp(clock);need(now>=state["last_at"],"CLOCK_ROLLBACK")
            new=_accepted(state,now) if matched else _delay(state,now)
            _save(fd,check,state,new,file_id)
            return "RECONCILED" if matched else "REVIEW_REQUIRED"

        def before_write(old,candidate):
            nonlocal state
            now=stamp(clock)
            need(now>=state["last_at"] and digest(old)==state["known_sha"],"BASELINE_CHANGED")
            v=drive.validate(candidate,now,max_age=drive.MAX_TRANSFER_AGE)
            need(v["observed_at"]>state["known_at"],"NONMONOTONIC")
            pending=dict(state,phase="pending",pending_sha=digest(candidate),
                pending_at=v["observed_at"],last_at=now,next_at=now+drive.INTERVAL)
            _save(fd,check,state,pending,file_id)
            state=pending

        try:
            result=drive.publish(transport,file_id,collect,clock,
                     expected_previous=state["known_sha"],before_write=before_write)
        except (OSError,ValueError,TypeError,RuntimeError,KeyError,subprocess.SubprocessError):
            # Reload durable truth, including a failure after fsync but before
            # callback return. Never replace a pending record with ready.
            actual=_load(fd,file_id)
            if actual["phase"]=="pending":return "UNCERTAIN"
            now=stamp(clock);need(now>=actual["last_at"],"CLOCK_ROLLBACK")
            _save(fd,check,actual,_delay(actual,now),file_id)
            return "DEFERRED"
        now=stamp(clock);need(now>=state["last_at"],"CLOCK_ROLLBACK")
        if result=="UPDATED":
            need(state["phase"]=="pending","MISSING_ATTEMPT")
            new=_accepted(state,now)
        elif result=="NOT_DUE":
            need(state["phase"]=="ready","UNEXPECTED_PENDING")
            new=dict(state,last_at=now,next_at=now+drive.INTERVAL,failures=0)
        else:raise ValueError("UNKNOWN_RESULT")
        _save(fd,check,state,new,file_id)
        return result
