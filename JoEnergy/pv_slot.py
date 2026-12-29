# SPDX-License-Identifier: EUPL-1.2
"""Private, persistent spacing and process exclusion; no radio or service actions."""
from contextlib import contextmanager
try:
    import fcntl
except ImportError:
    fcntl=None
import json
import math
import os
import secrets
import stat
import time
from .pv_tick import PERIOD_SECONDS, SESSION_TIMEOUT

class SlotDenied(RuntimeError):
    pass

def _safe(fd, mode):
    s=os.fstat(fd)
    return (s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)==mode
            and (stat.S_ISDIR(s.st_mode) if mode==0o700
                 else stat.S_ISREG(s.st_mode) and s.st_nlink==1))

def _unique(pairs):
    row=dict(pairs)
    if len(row)!=len(pairs):
        raise SlotDenied("PV_SLOT_STATE")
    return row

def _read(directory):
    try:
        fd=os.open('slot.json',os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW,dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,'rb') as f:
        if not _safe(f.fileno(),0o600):
            raise SlotDenied('PV_SLOT_STATE')
        raw=f.read(513)
        if len(raw)>512:
            raise SlotDenied("PV_SLOT_STATE")
        row=json.loads(raw,object_pairs_hook=_unique)
    if (type(row) is not dict or set(row)!={'boot','wall','mono','delay'}
            or type(row['boot']) is not str or not 1<=len(row['boot'])<=128
            or any(type(row[k]) is not int or row[k]<0 for k in ('wall','mono','delay'))
            or row['delay'] not in {PERIOD_SECONDS,PERIOD_SECONDS+SESSION_TIMEOUT}):
        raise SlotDenied('PV_SLOT_STATE')
    return row

def _clock_value(clock):
    value=clock()
    if type(value) not in (int,float) or not 0<=value<=2**53-1 or not math.isfinite(value):
        raise SlotDenied("PV_SLOT_CLOCK")
    return value

def _record(directory, boot, wall, mono, delay):
    name='.slot-'+secrets.token_hex(12)
    fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(dict(boot=boot,wall=wall,mono=mono,delay=delay),f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name,'slot.json',src_dir_fd=directory,dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try: os.unlink(name,dir_fd=directory)
        except FileNotFoundError: pass

@contextmanager
def admission(root, *, boot, wall=time.time, mono=time.monotonic):
    if fcntl is None or not hasattr(os,"O_DIRECTORY") or not hasattr(os,"O_NOFOLLOW") or not hasattr(os,"O_NONBLOCK"):
        raise SlotDenied("PV_SLOT_UNAVAILABLE")
    if type(boot) is not str or not 1<=len(boot)<=128:
        raise SlotDenied("PV_SLOT_STATE")
    try:
        directory=os.open(root,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
    except OSError as e:
        raise SlotDenied('PV_SLOT_STATE') from e
    lock=None
    try:
        if not _safe(directory,0o700):
            raise SlotDenied('PV_SLOT_STATE')
        lock=os.open('slot.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=directory)
        if not _safe(lock,0o600):
            raise SlotDenied('PV_SLOT_STATE')
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise SlotDenied('PV_SLOT_BUSY') from None
        row=_read(directory)
        w_raw,m_raw=_clock_value(wall),_clock_value(mono)
        w,m=math.floor(w_raw),math.floor(m_raw)
        if row is not None:
            elapsed=[w-row['wall']]
            if boot==row['boot']:
                elapsed.append(m-row['mono'])
            if min(elapsed)<0:
                raise SlotDenied('PV_SLOT_CLOCK')
            if min(elapsed)<row['delay']:
                raise SlotDenied('PV_SLOT_COOLDOWN')
        w_start,m_start=math.ceil(w_raw),math.ceil(m_raw)
        _record(directory,boot,w_start,m_start,PERIOD_SECONDS+SESSION_TIMEOUT)
    except (OSError,ValueError,TypeError) as e:
        if lock is not None: os.close(lock)
        os.close(directory)
        raise SlotDenied('PV_SLOT_STATE') from e
    except BaseException:
        if lock is not None: os.close(lock)
        os.close(directory)
        raise
    try:
        yield
    finally:
        try: _record(directory,boot,max(w_start,math.ceil(_clock_value(wall))),max(m_start,math.ceil(_clock_value(mono))),PERIOD_SECONDS)
        finally:
            os.close(lock)
            os.close(directory)
