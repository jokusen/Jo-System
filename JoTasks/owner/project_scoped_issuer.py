"""Scoped receipt transaction for a future independent local collector.

No production entry point. Do not feed this module queue data, a worker
self-report or operator-provided success flags. The root-owned collector
must establish review/isolation facts independently before invoking it.
"""
from dataclasses import dataclass
import fcntl
import json
import os
import secrets
import stat

import project_host_evidence as custody
import project_host_review as host
import project_regression as regression
import project_scoped_evidence as evidence
import project_scoped_review as scoped
from project_schedule import Schedule, integer, INTERVAL

# Shorten the actual lease within the existing reader's 60s maximum.
LEASE_SECONDS = 30
LOCK = ".issuer.lock"

@dataclass(frozen=True)
class ApprovedScope:
    schedule: Schedule
    boot: str
    profile: str
    approved: bool
    approval_expires: int

def candidate(approval, review, isolation, now, boot, boot_now):
    """Pure decision; even a candidate is not an execution permission."""
    def denied(reason):
        return None,(reason,)
    if (type(approval) is not ApprovedScope or type(approval.schedule) is not Schedule
            or not approval.schedule.valid() or approval.boot!=boot
            or approval.profile!=evidence.PROFILE or approval.approved is not True
            or not integer(now,1) or not integer(boot_now,1)
            or not integer(approval.approval_expires,1)):
        return denied("SCOPE_APPROVAL_INVALID")
    schedule=approval.schedule
    end=schedule.begins+schedule.slots*INTERVAL
    if not schedule.begins<=now<approval.approval_expires<=end:
        return denied("SCOPE_APPROVAL_EXPIRED_OR_NOT_STARTED")
    verdict=scoped.assess(review,isolation,schedule.policy,now,boot)
    if verdict["reasons"] or verdict["rescue_inactivity_required"] is not False:
        return None,tuple(verdict["reasons"] or ["ISOLATION_UNVERIFIED"])
    # Do not extend the lifetime of an older measurement by refreshing it.
    checked=min(review.checked_at,isolation.checked_at)
    expires=min(now+LEASE_SECONDS,checked+evidence.MAX_AGE,
                approval.approval_expires,end)
    if expires<=now or boot_now-(now-checked)<1:
        return denied("MEASUREMENT_EXPIRED")
    record=dict(schema=evidence.SCHEMA,scope=evidence.PROFILE,boot_id=boot,
                project=schedule.project,generation=schedule.generation,
                policy=schedule.policy,source_digest=regression.SOURCE_DIGEST,
                checked_at=checked,expires_at=expires,
                checked_boot=boot_now-(now-checked),expires_boot=boot_now+(expires-now),
                scoped_review_passed=True)
    raw=json.dumps(record,sort_keys=True,separators=(",",":")).encode()
    evidence.validate(raw,now,boot,schedule.project,schedule.generation,schedule.policy,boot_now)
    return raw,()

def _same_dir(fd,parent,name):
    return os.path.samestat(os.fstat(fd),os.stat(name,dir_fd=parent,follow_symlinks=False))

def _revoke(parent,uid):
    try:
        s=os.stat(evidence.FILENAME,dir_fd=parent,follow_symlinks=False)
    except FileNotFoundError:
        return
    # Never follow a link, remove a directory or replace an unrelated object.
    if not custody.file_ok(s,uid):
        raise ValueError("UNEXPECTED_RECEIPT_METADATA")
    os.unlink(evidence.FILENAME,dir_fd=parent)
    os.fsync(parent)

def _cycle(run,uid,collect,clock,boot_id,boot_clock):
    """Internal transaction seam, exercised only with private fixture paths.

    Collect is a trusted in-process collector, NOT an IPC/API callback.
    No production wrapper is installed or exposed. Caller must enforce the
    independently reviewed root-owned code/config and local admin lifecycle.
    """
    fd=os.open(run,custody.DIR_FLAGS)
    try:
        if not custody.directory_ok(os.fstat(fd),uid):raise ValueError("RUN_METADATA")
        parent=os.open(evidence.DIRECTORY,custody.DIR_FLAGS,dir_fd=fd)
        try:
            if not custody.directory_ok(os.fstat(parent),uid):raise ValueError("PARENT_METADATA")
            lock=os.open(LOCK,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,
                         0o600,dir_fd=parent)
            try:
                meta=os.fstat(lock)
                if (not stat.S_ISREG(meta.st_mode) or meta.st_uid!=uid or meta.st_nlink!=1
                        or stat.S_IMODE(meta.st_mode)!=0o600):
                    raise ValueError("LOCK_METADATA")
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                # Revoke first, before collecting. Failure/crash before publication
                # therefore leaves no positive receipt from this transaction.
                _revoke(parent,uid)
                first_boot=boot_id()
                first_wall,first_mono=clock(),boot_clock()
                approval,review,isolation=collect()
                now,boot_now=clock(),boot_clock()
                if now<first_wall or boot_now<first_mono or abs((now-first_wall)-(boot_now-first_mono))>2:
                    return ("CLOCK_CHANGED",)
                if boot_id()!=first_boot:
                    return ("BOOT_CHANGED",)
                raw,reasons=candidate(approval,review,isolation,now,first_boot,boot_now)
                if raw is None:return reasons
                tmp=".pending-"+secrets.token_hex(16)
                child=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,
                              0o600,dir_fd=parent)
                published=False
                try:
                    with os.fdopen(child,"wb") as stream:
                        stream.write(raw);stream.flush()
                        os.fchmod(stream.fileno(),0o444);os.fsync(stream.fileno())
                    if not _same_dir(parent,fd,evidence.DIRECTORY):
                        raise ValueError("PARENT_CHANGED")
                    if boot_id()!=first_boot: return ("BOOT_CHANGED",)
                    fresh_now,fresh_boot=clock(),boot_clock()
                    if fresh_now<now or fresh_boot<boot_now or abs((fresh_now-now)-(fresh_boot-boot_now))>2:
                        return ("CLOCK_CHANGED",)
                    schedule=approval.schedule
                    evidence.validate(raw,fresh_now,first_boot,schedule.project,
                                      schedule.generation,schedule.policy,fresh_boot)
                    # No overwriting an unexpected destination.
                    os.link(tmp,evidence.FILENAME,src_dir_fd=parent,dst_dir_fd=parent,
                            follow_symlinks=False)
                    published=True
                    os.unlink(tmp,dir_fd=parent)
                    os.fsync(parent)
                    result=evidence._read_from(run,uid,clock(),first_boot,schedule.project,
                                               schedule.generation,schedule.policy,boot_clock())
                    if result!=json.loads(raw)["checked_at"] or boot_id()!=first_boot:
                        raise ValueError("PUBLISH_READBACK")
                    return ()
                except BaseException:
                    if published:_revoke(parent,uid)
                    raise
                finally:
                    try:os.unlink(tmp,dir_fd=parent)
                    except FileNotFoundError:pass
            finally:os.close(lock)
        finally:os.close(parent)
    finally:os.close(fd)
