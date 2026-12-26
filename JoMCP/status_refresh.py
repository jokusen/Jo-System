"""One private, atomic JoMCP status-file refresh from explicit captured JSON.

Adapted from the existing JoTasks jomcp_status_refresh helper. No timer,
live database, service command, Drive upload, or job/permission mutation.
"""
from __future__ import annotations

import argparse
try:
    import fcntl
except ImportError:
    fcntl=None
import json
import os
from pathlib import Path
import secrets
import stat
import time

from JoMCP.status_snapshot import MAX_BYTES, MAX_INT, _decode, validate, require

MIN_INTERVAL=5
MAX_AGE=30
NAME="status.json"


def _supported():
    require(fcntl is not None and hasattr(os,"getuid") and os.getuid()!=0
            and all(hasattr(os,n) for n in ("O_DIRECTORY","O_NOFOLLOW","O_NONBLOCK","O_CLOEXEC")),
            "UNPRIVILEGED_POSIX_ONLY")


def _private_dir(path):
    info=path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid()
            and stat.S_IMODE(info.st_mode)==0o700
            and path.resolve(strict=True)==path,"SNAPSHOT_DIRECTORY")
    return info.st_dev,info.st_ino


def _identity(info):
    return info.st_dev,info.st_ino


def _stamp(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns,
            info.st_mode,info.st_uid,info.st_nlink)


def _read(dirfd,name):
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=dirfd)
    with os.fdopen(fd,"rb") as f:
        before=os.fstat(f.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_uid==os.getuid()
                and before.st_nlink==1 and stat.S_IMODE(before.st_mode)==0o600
                and 0<before.st_size<=MAX_BYTES,"SNAPSHOT_METADATA")
        raw=f.read(MAX_BYTES+1)
        after=os.fstat(f.fileno())
        require(len(raw)==before.st_size and _stamp(before)==_stamp(after)
                and _stamp(after)==_stamp(os.stat(name,dir_fd=dirfd,follow_symlinks=False)),
                "SNAPSHOT_CHANGED")
    return raw


def _encode(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode("ascii")


def _old(dirfd):
    try:
        raw=_read(dirfd,NAME)
    except FileNotFoundError:
        return None,None
    parsed=_decode(raw)
    require(type(parsed) is dict,"SNAPSHOT_SCHEMA")
    value=validate(raw,parsed.get("observed_at"))
    require(raw in (_encode(value),_encode(value)+b"\n"),"NONCANONICAL_EXISTING")
    return raw,value


def _clock(clock):
    stamp=clock()
    require(type(stamp) in (int,float) and 0<=stamp<=MAX_INT,"REFERENCE_TIME")
    return int(stamp)


def _publish(dirfd,raw,check):
    # The original helper used an exclusive fixed temporary filename.
    # An inert crash-left temp is now never overwritten or a permanent blocker.
    tmp=".status-next-"+secrets.token_hex(16)
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=dirfd)
    try:
        with os.fdopen(fd,"wb") as stream:
            os.fchmod(stream.fileno(),0o600)
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        check()
        os.replace(tmp,NAME,src_dir_fd=dirfd,dst_dir_fd=dirfd)
        os.fsync(dirfd)
    finally:
        try:os.unlink(tmp,dir_fd=dirfd)
        except FileNotFoundError:pass


def refresh(directory,candidate,*,clock=time.time):
    """Update only status.json in a dedicated trusted private directory.

    Only an explicitly provided new, fresh snapshot is eligible. A valid
    recent identical or newer candidate may return NOT_DUE without rewriting.
    Directory flock coordinates cooperating publishers, not other same-user
    processes; use a dedicated directory and this single writer.
    """
    _supported()
    directory=Path(directory).absolute()
    identity=_private_dir(directory)
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        require(_identity(os.fstat(fd))==identity,"SNAPSHOT_DIRECTORY_CHANGED")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        current=_clock(clock)
        value=validate(candidate,current)
        require(current-value["observed_at"]<MIN_INTERVAL,"COLLECTION_NOT_FRESH")
        before,prior=_old(fd)
        if prior is not None:
            previous=prior["observed_at"]
            require(previous<=current,"CLOCK_ROLLBACK")
            require(value["observed_at"]>=previous,"NONMONOTONIC")
            require(value["observed_at"]!=previous or value==prior,"SNAPSHOT_CONFLICT")
            if current-previous<MIN_INTERVAL:
                require(_private_dir(directory)==identity and _read(fd,NAME)==before,
                        "SNAPSHOT_CHANGED")
                later=_clock(clock)
                require(later>=current and 0<=later-previous<MAX_AGE,"STALE_RESULT")
                return "NOT_DUE"
        raw=_encode(value)

        precommit_time=current
        def precommit():
            nonlocal precommit_time
            require(_private_dir(directory)==identity and _old(fd)[0]==before,
                    "SNAPSHOT_CHANGED")
            precommit_time=_clock(clock)
            require(precommit_time>=current and 0<=precommit_time-value["observed_at"]<MIN_INTERVAL,
                    "COLLECTION_NOT_FRESH")

        _publish(fd,raw,precommit)
        require(_private_dir(directory)==identity and _read(fd,NAME)==raw,"SNAPSHOT_READBACK")
        later=_clock(clock)
        require(later>=precommit_time and 0<=later-value["observed_at"]<MAX_AGE,"STALE_RESULT")
        return "UPDATED"
    finally:
        os.close(fd)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate",type=Path,help="Explicit private status capture")
    parser.add_argument("directory",type=Path,help="Dedicated owner-only 0700 target directory")
    args=parser.parse_args()
    try:
        _supported()
        candidate=args.candidate.absolute()
        parent=candidate.parent
        identity=_private_dir(parent)
        fd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        try:
            require(_identity(os.fstat(fd))==identity,"SOURCE_CHANGED")
            raw=_read(fd,candidate.name)
            require(_private_dir(parent)==identity,"SOURCE_CHANGED")
        finally:os.close(fd)
        print(refresh(args.directory,raw))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        parser.exit(2,"STATUS_UNAVAILABLE\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
