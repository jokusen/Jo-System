"""Fixed launcher custody gate for the separately approved parallel profile.

Read-only verification; no installation, privilege acquisition, fallback,
or authority to execute. The host administrator must install the exact
reviewed binary in the protected path in a separate deployment.
"""
import hashlib
import os
from pathlib import Path
import stat
from functools import lru_cache

from project_host_evidence import DIR_FLAGS, FILE_FLAGS, directory_ok, identity

PATH = Path("/usr/local/lib/jotasks-parallel-sandbox/bin/codex")
VERSION = "0.178.0-x86_64-unknown-linux-musl"
SHA256 = "fd1a66f8a2b9da897fab5da8918ed8fa34c821e16ab15c1ecf3dc82dce89d3f4"
SIZE = 308552632
PROFILE = "jotasks-pinned-launcher-v1"
RESERVE = 32 * 1024**3

def binding():
    return (PROFILE,str(PATH),VERSION,SHA256,SIZE)

def space_required(free_bytes, *, overhead=16*1024**2):
    if type(free_bytes) is not int or free_bytes<0 or type(overhead) is not int or overhead<0:
        raise ValueError("SPACE_MEASUREMENT")
    return max(0,RESERVE+SIZE+overhead-free_bytes)

def _metadata_ok(info,uid,size):
    return (stat.S_ISREG(info.st_mode) and info.st_uid==uid
            and info.st_nlink==1 and stat.S_IMODE(info.st_mode)==0o555
            and info.st_size==size)

# Cache only the exact root-owned identity, not a path or a caller assertion.
# A changed inode, mode, owner, link count, size, mtime or ctime forces rehash.
# Avoid reading a 294 MiB executable during every scheduler poll.
@lru_cache(maxsize=4)
def _verified_digest(path,uid,size,expected,stamp):
    fd=os.open(path,FILE_FLAGS)
    with os.fdopen(fd,"rb") as f:
        before=os.fstat(f.fileno())
        if not _metadata_ok(before,uid,size) or identity(before)!=stamp:
            raise ValueError("LAUNCHER_CHANGED")
        digest=hashlib.sha256()
        total=0
        while total<size:
            chunk=f.read(min(1024*1024,size-total))
            if not chunk:raise ValueError("LAUNCHER_SHORT_READ")
            digest.update(chunk)
            total+=len(chunk)
        if f.read(1) or identity(os.fstat(f.fileno()))!=stamp or digest.hexdigest()!=expected:
            raise ValueError("LAUNCHER_HASH")
        return True

def _verify(path,uid,size,expected,*,anchor=Path("/")):
    # Private fixture seam. Production entry point is fixed and root-owned.
    if not path.is_absolute() or not path.is_relative_to(anchor) or path==anchor:
        raise ValueError("LAUNCHER_PATH")
    parent=os.open(anchor,DIR_FLAGS)
    try:
        if not directory_ok(os.fstat(parent),uid):raise ValueError("LAUNCHER_ANCESTOR")
        for part in path.relative_to(anchor).parts[:-1]:
            if part in ("",".",".."):raise ValueError("LAUNCHER_PATH")
            child=os.open(part,DIR_FLAGS,dir_fd=parent)
            os.close(parent);parent=child
            if not directory_ok(os.fstat(parent),uid):raise ValueError("LAUNCHER_ANCESTOR")
        before=os.stat(path.name,dir_fd=parent,follow_symlinks=False)
        if not _metadata_ok(before,uid,size):raise ValueError("LAUNCHER_METADATA")
        if set(os.listdir(parent))!={path.name}:raise ValueError("LAUNCHER_DIRECTORY_CONTENTS")
        stamp=identity(before)
        if not _verified_digest(path,uid,size,expected,stamp):
            raise ValueError("LAUNCHER_HASH")
        if (identity(os.stat(path.name,dir_fd=parent,follow_symlinks=False))!=stamp
                or identity(path.lstat())!=stamp
                or not os.path.samestat(os.fstat(parent),path.parent.lstat())):
            raise ValueError("LAUNCHER_CHANGED")
        return path
    finally:os.close(parent)

def verify():
    return _verify(PATH,0,SIZE,SHA256)

def available():
    try:return verify()==PATH
    except (OSError,ValueError,TypeError,OverflowError):return False
