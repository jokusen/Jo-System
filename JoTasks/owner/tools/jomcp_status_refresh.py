"""Bounded local refresh for the JoMCP status facade.

Only the existing read-only collector. No network, command input, queue
mutation, credentials, provider action or persistent service.
"""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

MIN_INTERVAL=5
MAX_AGE=30
MAX_BYTES=4096


def require(ok,reason):
    if not ok:raise ValueError(reason)


def _private_dir(path):
    info=path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid()
            and stat.S_IMODE(info.st_mode)==0o700
            and path.resolve(strict=True)==path,"SNAPSHOT_DIRECTORY")
    return info.st_dev,info.st_ino


def _pairs(pairs):
    out={}
    for k,v in pairs:
        require(k not in out,"DUPLICATE_FIELD")
        out[k]=v
    return out


def _read(dirfd,name):
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=dirfd)
    with os.fdopen(fd,"rb") as f:
        before=os.fstat(f.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_uid==os.getuid()
                and before.st_nlink==1 and stat.S_IMODE(before.st_mode)==0o600
                and 0<before.st_size<=MAX_BYTES,"SNAPSHOT_METADATA")
        raw=f.read(MAX_BYTES+1)
        after=os.fstat(f.fileno())
        def stamp(s):
            return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_mode,s.st_uid,s.st_nlink)
        require(len(raw)==before.st_size and stamp(before)==stamp(after)
                and stamp(after)==stamp(os.stat(name,dir_fd=dirfd,follow_symlinks=False)),
                "SNAPSHOT_CHANGED")
    return raw


def _validate(raw,now):
    from jomcp_status_export import SCHEMA,TASK_STATES,DATA_STATES,SERVICES,SERVICE_STATES,MAX_COUNT
    v=json.loads(raw,object_pairs_hook=_pairs)
    require(type(v) is dict and set(v)=={"schema","mode","observed_at","jotasks","jodata",
                "active_or_pending_grants","services","free_mib"},"SNAPSHOT_SCHEMA")
    require(v["schema"]==SCHEMA and v["mode"]=="read_only_snapshot"
            and type(v["observed_at"]) is int and 0<=now-v["observed_at"]<MAX_AGE,"SNAPSHOT_AGE")
    for k,states in (("jotasks",TASK_STATES),("jodata",DATA_STATES)):
        counts=v[k]
        require(type(counts) is dict and set(counts)==set(states)
                and all(type(n) is int and 0<=n<=MAX_COUNT for n in counts.values())
                and sum(counts.values())<=MAX_COUNT,"SNAPSHOT_COUNTS")
    require(type(v["active_or_pending_grants"]) is int
            and 0<=v["active_or_pending_grants"]<=MAX_COUNT
            and type(v["free_mib"]) is int and 0<=v["free_mib"]<=2**53-1,"SNAPSHOT_NUMBER")
    require(type(v["services"]) is dict and set(v["services"])==set(SERVICES)
            and all(type(x) is str and x in SERVICE_STATES for x in v["services"].values()),"SNAPSHOT_SERVICES")
    return v


def _publish(dirfd,raw):
    # Replacing one regular file atomically; the sandbox sees the directory,
    # never the live databases. No path supplied by the MCP client.
    name="status.json"
    try:_read(dirfd,name)
    except FileNotFoundError:pass
    tmp=".status-next"
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=dirfd)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(tmp,name,src_dir_fd=dirfd,dst_dir_fd=dirfd)
        os.fsync(dirfd)
    finally:
        try:os.unlink(tmp,dir_fd=dirfd)
        except FileNotFoundError:pass


def refresh(directory,collector,*,now=None):
    """Private local seam; fixed collector only in the pilot wrapper.

    Caller owns the existing resource window. No stale fallback after a
    collection error. Minimum refresh interval applies to successful data.
    """
    require(os.getuid()!=0,"UNPRIVILEGED_ONLY")
    directory=Path(directory)
    identity=_private_dir(directory)
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        info=os.fstat(fd)
        require((info.st_dev,info.st_ino)==identity,"SNAPSHOT_DIRECTORY_CHANGED")
        current=int(time.time()) if now is None else now
        try:
            old=_validate(_read(fd,"status.json"),current)
            if current-old["observed_at"]<MIN_INTERVAL:
                return old
        except FileNotFoundError:pass
        except ValueError:pass
        raw=collector()
        require(type(raw) is bytes and 0<len(raw)<=MAX_BYTES,"SNAPSHOT_SIZE")
        stamp=int(time.time()) if now is None else now
        value=_validate(raw,stamp)
        require(stamp-value["observed_at"]<MIN_INTERVAL,"COLLECTION_NOT_FRESH")
        require(_private_dir(directory)==identity,"SNAPSHOT_DIRECTORY_CHANGED")
        _publish(fd,raw)
        require(_private_dir(directory)==identity and _read(fd,"status.json")==raw,"SNAPSHOT_READBACK")
        return value
    finally:os.close(fd)


def fixed_collector():
    path=Path(__file__).resolve().with_name("jomcp_status_export.py")
    result=subprocess.run([sys.executable,"-B","-I",str(path)],
        capture_output=True,timeout=12,check=False)
    require(result.returncode==0,"STATUS_UNAVAILABLE")
    return result.stdout
