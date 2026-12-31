"""Bind private metadata to the existing, committed one-use owner claim.

Diagnostic only. Does not create jobs, grants, requests or replay authority.
Only the owner calls begin(), after its STARTING transaction commits.
A claim marker is local correlation evidence, not proof of a model call.
"""
from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat
from uuid import uuid4

import ai_software

from .response_metadata_binding import MODELS, ENDPOINT
from .response_metadata_capture import persist_capture

MAX_ARTIFACTS = 1000


def _matches(conn, job_id, task, runtime, *, starting):
    if (type(job_id) is not int or job_id <= 0 or conn.in_transaction
            or task.kind != ai_software.KIND
            or task.external_grant_id is None
            or runtime.grant_id != task.external_grant_id
            or runtime.model not in MODELS):
        return False
    row = conn.execute("""SELECT j.status,j.attempts,j.kind,j.origin,j.source_ref,
        c.request_id,c.contract,c.phase,c.cancel_requested,g.request_id AS claimed_request
        FROM jobs j JOIN codex_tasks c ON c.job_id=j.id
        LEFT JOIN codex_external_grants g ON g.grant_id=?
        WHERE j.id=?""", (runtime.grant_id, job_id)).fetchone()
    if row is None:
        return False
    return (row["status"] == "running" and row["attempts"] == 1
            and row["kind"] == "codex_owner_v1" and row["origin"] == "codex_owner"
            and row["source_ref"] == "codex-owner-v1:" + task.request_id
            and row["request_id"] == row["claimed_request"] == task.request_id
            and row["contract"] == json.dumps(asdict(task),sort_keys=True,separators=(",",":"))
            and row["phase"] in (("STARTING",) if starting else ("STARTING","RUNNING"))
            and row["cancel_requested"] == 0)


def _directory(root):
    # The existing runtime supplies a private diagnostic root. Do not follow a
    # symlink or create a sibling outside it. Reject mutable shared ancestry;
    # sticky system /tmp is the sole exception for isolated test roots.
    root = Path(root)
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError("DIAGNOSTIC_ROOT")
    for parent in root.parents:
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or
                (info.st_mode & 0o022 and not
                 (parent == Path("/tmp") and info.st_uid == 0 and info.st_mode & stat.S_ISVTX))):
            raise ValueError("DIAGNOSTIC_ANCESTRY")
    base = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(base)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("DIAGNOSTIC_ROOT")
        try:
            os.mkdir("http-diagnostics", 0o700, dir_fd=base)
        except FileExistsError:
            pass
        fd = os.open("http-diagnostics", os.O_RDONLY | os.O_DIRECTORY |
                     os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=base)
    finally:
        os.close(base)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("DIAGNOSTIC_DIRECTORY")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with os.scandir(fd) as entries:
            for n, _ in enumerate(entries, 1):
                # Reserve room for the claim, final record and temp publication.
                if n > MAX_ARTIFACTS - 3:
                    raise ValueError("DIAGNOSTIC_CAPACITY")
        return fd
    except BaseException:
        os.close(fd)
        raise


class Claim:
    def __init__(self, fd, db, job_id, task, runtime, correlation, lock):
        self._fd, self._db = fd, db
        self._job_id, self._task, self._runtime = job_id, task, runtime
        self._correlation = correlation
        self._lock = lock
        self._used = False
        self._attempted = False

    def claim_for_transfer(self, bound, model):
        # Consume this in-memory diagnostic context even if the existing
        # transport later fails before sending or is cancelled. This is not
        # the owner's execution grant and cannot provide replay authority.
        if (self._fd is None or self._used or self._attempted
                or model != self._runtime.model or type(bound) is not dict
                or bound != ai_software.request(self._task.request_id,self._task.parent_sha)):
            return False
        self._attempted = True
        return True

    def close(self):
        fd, self._fd = self._fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def record(self, captured_headers, curl_metadata):
        """At most one private publication; no status or authority returned.

        A cancelled/recovered/replaced claim is never rebound. A missing
        capture stays unverified. Failure cannot authorize another request.
        """
        if self._used or self._fd is None:
            return False
        self._used = True
        try:
            with self._lock:
                with self._db() as conn:
                    if not _matches(conn,self._job_id,self._task,self._runtime,starting=False):
                        return False
                persist_capture(self._fd, captured_headers=captured_headers,
                    job_id=self._job_id, observed_at=datetime.now(timezone.utc),
                    model=self._runtime.model, endpoint=ENDPOINT,
                    curl_metadata=curl_metadata, client_request_id=self._correlation)
                return True
        except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,sqlite3.Error):
            return False


def begin(db, job_id, task, runtime, *, lock=None):
    """Create exclusive local claim marker only for the existing committed job.

    A retained marker is not a second queue or a provider receipt. It cannot
    be replaced, even after an interrupted write. No automatic cleanup.
    """
    fd = None
    try:
        with db() as conn:
            if not _matches(conn,job_id,task,runtime,starting=True):
                return None
        # Loader supplies the existing private config root. Standalone
        # runtimes without that local path retain the scratch-root contract.
        # Never fall back after an explicit root is rejected.
        root = getattr(runtime, "diagnostic_root", None)
        fd = _directory(runtime.scratch_root if root is None else root)
        # Never bind an orphaned final record to a new correlation marker.
        try:
            os.stat("job-%d.json"%job_id,dir_fd=fd,follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            return None
        correlation = str(uuid4())
        # No grant, request or credential bytes in the durable marker.
        raw = (json.dumps(dict(schema="jotasks-http-diagnostic-claim-v1",
                 job_id=job_id, client_request_id=correlation,
                 observed_at=datetime.now(timezone.utc).isoformat()),
                 sort_keys=True,separators=(",",":"))+"\n").encode("ascii")
        out = os.open("claim-%d.json"%job_id, os.O_WRONLY | os.O_CREAT |
                      os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=fd)
        with os.fdopen(out,"wb") as stream:
            os.fchmod(stream.fileno(),0o600)
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.fsync(fd)
        result=Claim(fd,db,job_id,task,runtime,correlation,lock if lock is not None else nullcontext())
        fd=None
        return result
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,sqlite3.Error):
        return None
    finally:
        if fd is not None:
            os.close(fd)
