"""Cooperative resource window for the fixed parallel regression.

An advisory flock, not an authorization or independent security boundary.
Use the existing JoData lock, never create, truncate or replace it.
"""
from contextlib import closing
import math
import os
from pathlib import Path
import sqlite3
import stat
import time
from JoTasks import resource_workload_guard as workload_guard
try:
    import fcntl
except ImportError:
    fcntl = None

PROFILE = "jodata-existing-tick-lock-v2"
BUSY_WAIT_SECONDS = 5
REQUIRED_PRIORITY = {"nvme-reserve","laufwerke-migration"}
STATES = {"READY","RUNNING","CONTINUE","DONE","RETRY","WAIT_MEDIA",
          "WAIT_APPROVAL","WAIT_PROOF","WAIT_RESOURCES"}

def private_dir(info):
    return stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid() and not info.st_mode&0o022

def lock_file(info):
    return (stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid()
            and info.st_nlink==1 and stat.S_IMODE(info.st_mode)==0o600 and info.st_size==0)

def same(a,b):
    return (a.st_dev,a.st_ino)==(b.st_dev,b.st_ino)

def queue_reason(path, now):
    if not private_dir(path.parent.lstat()) or not math.isfinite(now):
        raise ValueError("DATA_QUEUE")
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o022:
        raise ValueError("DATA_QUEUE")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.2)) as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        priority=c.execute("SELECT name,due,state FROM jobs WHERE priority=0 LIMIT 33").fetchall()
        running=c.execute("SELECT EXISTS(SELECT 1 FROM jobs WHERE state='RUNNING')").fetchone()[0]
    if not same(info,path.lstat()) or len(priority)>32:
        raise ValueError("DATA_QUEUE_CHANGED")
    names=set()
    due=False
    for name,stamp,state in priority:
        if (type(name) is not str or name in names or state not in STATES
                or type(stamp) not in (int,float) or not math.isfinite(stamp) or stamp<0):
            raise ValueError("DATA_PRIORITY")
        names.add(name)
        # Match the existing JoData claim rule, including due WAIT_* checks.
        due=due or stamp<=now
    if not REQUIRED_PRIORITY<=names:
        raise ValueError("DATA_PRIORITY_MISSING")
    if running:
        return "JODATA_TICK_RUNNING"
    if due:
        return "JODATA_PRIORITY_DUE"
    return None

class TickWindow:
    def __init__(self, *, _lock, _queue, _residual=None):
        self.path=Path(_lock)
        self.queue=Path(_queue)
        self.residual=(lambda: workload_guard.UNKNOWN) if _residual is None else _residual
        self.fd=None
        self.parent=None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self.fd is not None:
            fd,self.fd=self.fd,None
            os.close(fd)
        if self.parent is not None:
            fd,self.parent=self.parent,None
            os.close(fd)

    def valid(self):
        if self.fd is None or self.parent is None:
            return False
        try:
            parent=os.fstat(self.parent)
            info=os.fstat(self.fd)
            named=os.stat(self.path.name,dir_fd=self.parent,follow_symlinks=False)
            return (private_dir(parent) and same(parent,self.path.parent.lstat())
                    and lock_file(info) and lock_file(named) and same(info,named)
                    and same(info,self.path.lstat()))
        except OSError:
            return False

    def residual_reason(self):
        value=self.residual()
        if value is None:
            return None
        if type(value) is str and value in (workload_guard.BUSY,workload_guard.UNKNOWN):
            return value
        return workload_guard.UNKNOWN

    def ready(self):
        try:
            return (self.valid() and queue_reason(self.queue,time.time()) is None
                    and self.residual_reason() is None and self.valid())
        except (OSError,ValueError,TypeError,sqlite3.Error,OverflowError):
            return False

    def acquire(self):
        if self.fd is not None or self.parent is not None:
            raise ValueError("WINDOW_REUSE")
        if fcntl is None or not hasattr(os,"O_NOFOLLOW") or not hasattr(os,"getuid"):
            return "JODATA_TICK_UNKNOWN"
        try:
            # Verify the exact private path, reject symlinked ancestors.
            if self.path.resolve(strict=True)!=self.path or self.queue.parent!=self.path.parent:
                raise ValueError("LOCK_PATH")
            self.parent=os.open(self.path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
            if not private_dir(os.fstat(self.parent)):
                raise ValueError("LOCK_PARENT")
            self.fd=os.open(self.path.name,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC,
                            dir_fd=self.parent)
            if not self.valid():
                raise ValueError("LOCK_IDENTITY")
            try:
                fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                self.close()
                return "JODATA_TICK_BUSY"
            if not self.valid():
                raise ValueError("LOCK_CHANGED")
            reason=queue_reason(self.queue,time.time()) or self.residual_reason()
            if not self.valid():
                raise ValueError("LOCK_CHANGED")
            if reason:
                self.close()
            return reason
        except (OSError,ValueError,TypeError,sqlite3.Error,OverflowError):
            self.close()
            return "JODATA_TICK_UNKNOWN"
