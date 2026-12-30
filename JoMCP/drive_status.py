# SPDX-License-Identifier: EUPL-1.2
"""Bounded JoMCP private-status snapshot publisher; never a job dispatcher.

Caller owns scheduling; existing status request owns its short resource window.
No actual Drive IDs or local credentials are part of the repository.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from JoMCP import status_refresh as refresh
from JoMCP import status_snapshot as snapshot

INTERVAL=300
MAX_DISPLAY_AGE=600
MAX_TRANSFER_AGE=30
LIMIT=4096
ID=re.compile(r"[A-Za-z0-9_-]{10,128}\Z")


def require(ok,reason):
    if not ok:raise ValueError(reason)


def validate(raw,now,*,max_age=MAX_DISPLAY_AGE):
    """Reuse the exact existing schema, with explicit transport freshness."""
    require(type(raw) is bytes and 0<len(raw)<=LIMIT,"SIZE")
    value=snapshot._decode(raw)
    require(snapshot._integer(now) and type(value) is dict and snapshot._integer(value.get("observed_at")),"STAMP")
    age=now-value["observed_at"]
    require(0<=age<max_age,"STALE_OR_FUTURE")
    # Schema validation at observation time; age is checked above.
    return snapshot.validate(raw,value["observed_at"])


def inspect(rows,file_id):
    require(type(rows) is list and len(rows)==1,"REMOTE_LAYOUT")
    v=rows[0]
    require(type(v) is dict and v.get("ID")==file_id and v.get("Path")=="status.json"
            and v.get("IsDir") is False and v.get("MimeType")=="application/json"
            and type(v.get("Size")) is int and 0<v["Size"]<=LIMIT,"REMOTE_IDENTITY")
    m=v.get("Metadata",{})
    require(type(m) is dict and type(m.get("owner")) is str and m["owner"],"OWNER_UNKNOWN")
    p=json.loads(m.get("permissions","null"),object_pairs_hook=snapshot._pairs)
    require(type(p) is list and len(p)==1 and type(p[0]) is dict
            and p[0].get("type")=="user" and p[0].get("role")=="owner"
            and p[0].get("emailAddress")==m["owner"],"NOT_PRIVATE")
    hashes=v.get("Hashes")
    require(type(hashes) is dict,"REMOTE_HASH")
    digest=hashes.get("sha256")
    require(type(digest) is str and re.fullmatch(r"[a-f0-9]{64}",digest),"REMOTE_HASH")
    return digest,v["Size"]


def read_checked(transport,file_id):
    before=inspect(transport.list(),file_id)
    raw=transport.read()
    require(type(raw) is bytes and len(raw)==before[1] and hashlib.sha256(raw).hexdigest()==before[0]
            and inspect(transport.list(),file_id)==before,"REMOTE_CHANGED")
    return raw


def plan(previous,candidate,now):
    # Reject corrupt/unknown remote schema even when the previous file is old.
    old=validate(previous,now,max_age=2**53)
    if now-old["observed_at"]<INTERVAL:return False
    new=validate(candidate,now,max_age=MAX_TRANSFER_AGE)
    require(new["observed_at"]>old["observed_at"],"NONMONOTONIC")
    return True


def publish(transport,file_id,collect,clock=time.time,*,expected_previous=None,before_write=None):
    """Single writer only; not a conditional Google API compare-and-swap.

    Never retries an upload. Caller retires an ambiguous attempt and reconciles
    through read_checked before a separately scheduled next attempt.
    """
    require(type(file_id) is str and ID.fullmatch(file_id),"FILE_ID")
    old=read_checked(transport,file_id)
    if expected_previous is not None:
        require(type(expected_previous) is str and
                hashlib.sha256(old).hexdigest()==expected_previous,"BASELINE_CHANGED")
    last=refresh._clock(clock)
    def now():
        nonlocal last
        current=refresh._clock(clock)
        require(current>=last,"CLOCK_ROLLBACK")
        last=current
        return current
    prior=validate(old,last,max_age=2**53)
    if now()-prior["observed_at"]<INTERVAL:return "NOT_DUE"
    candidate=collect()
    require(plan(old,candidate,now()),"NOT_DUE")
    require(read_checked(transport,file_id)==old,"REMOTE_CHANGED")
    require(plan(old,candidate,now()),"STALE_BEFORE_WRITE")
    if before_write is not None:
        before_write(old,candidate)
        require(read_checked(transport,file_id)==old,"REMOTE_CHANGED")
        require(plan(old,candidate,now()),"STALE_AFTER_RECEIPT")
    transport.write(candidate)
    require(read_checked(transport,file_id)==candidate,"WRITE_UNCERTAIN")
    now()
    return "UPDATED"


class Rclone:
    """Fixed existing remote, folder ID and filename, no caller shell input."""
    def __init__(self,binary,folder_id,private_directory,*,deadline=None):
        self.deadline=deadline
        self.binary=Path(binary)
        self.directory=Path(private_directory).absolute()
        require(self.binary.is_absolute() and self.binary.is_file() and ID.fullmatch(folder_id),"CONFIG")
        refresh._supported()
        refresh._private_dir(self.directory)
        self.flags=["--drive-root-folder-id",folder_id,"--retries","1","--low-level-retries","1",
                    "--timeout","8s","--contimeout","5s","--stats","0"]

    def _run(self,*args,raw=None,reserve=0):
        timeout=12 if self.deadline is None else self.deadline.timeout(12,reserve=reserve)
        p=subprocess.run([str(self.binary),*args,*self.flags],input=raw,
                         capture_output=True,timeout=timeout,check=False)
        require(p.returncode==0 and len(p.stdout)<=65536,"TRANSPORT_UNAVAILABLE")
        return p.stdout

    def list(self):
        return json.loads(self._run("lsjson","jodata-drive:","--max-depth","1","--metadata",
                   "--drive-metadata-permissions","read","--drive-metadata-owner","read","--hash"))

    def read(self):
        return self._run("cat","jodata-drive:status.json","--count",str(LIMIT+1))

    def write(self,raw):
        # A regular local file, not a stream. No metadata copying or permission edits.
        if self.deadline is not None:self.deadline.before_write()
        identity=refresh._private_dir(self.directory)
        fd,name=tempfile.mkstemp(prefix=".status-upload-",suffix=".json",dir=self.directory)
        p=Path(name)
        file_identity=refresh._identity(os.fstat(fd))
        try:
            with os.fdopen(fd,"wb") as f:
                os.fchmod(f.fileno(),0o600)
                f.write(raw);f.flush();os.fsync(f.fileno())
                file_identity=refresh._identity(os.fstat(f.fileno()))
            require(refresh._private_dir(self.directory)==identity and
                    refresh._identity(p.lstat())==file_identity,"UPLOAD_STAGE_CHANGED")
            from JoMCP.drive_budget import WRITE_RESERVE
            self._run("copyto",str(p),"jodata-drive:status.json","--ignore-times",reserve=WRITE_RESERVE)
        finally:
            # Remove only this invocation's regular staging file, not any
            # old crash residue. A changed directory is not safe to clean.
            if refresh._private_dir(self.directory)==identity:
                try:
                    if refresh._identity(p.lstat())==file_identity:p.unlink()
                except FileNotFoundError:pass
