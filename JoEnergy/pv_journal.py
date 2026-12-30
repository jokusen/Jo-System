# SPDX-License-Identifier: EUPL-1.2
"""Private daily PV journal and crash hold from the original read-only service.

No launcher, service activation, host identity or device configuration. The
operating adapter supplies the existing trusted authorization and health checks.
"""
from datetime import datetime, timezone
import json
import math
import os
import stat
import time
from contextlib import contextmanager

from .pv_runner import run_tick
from .pv_tick import PERIOD_SECONDS, MAX_WATTS

HOLD = 'cleanup.pending'
_FIELDS = {'schema', 'read_only', 'online', 'observed_at_utc', 'ac_power_w', 'sample_period_seconds'}
_MAX_RECORD = 1024


class JournalDenied(RuntimeError):
    pass


@contextmanager
def _directory(root):
    if not all(hasattr(os, x) for x in ('O_DIRECTORY', 'O_NOFOLLOW', 'O_NONBLOCK', 'getuid', 'pread')):
        raise JournalDenied('PV_PRIVATE_JOURNAL_UNAVAILABLE')
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        s = os.fstat(fd)
        if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or stat.S_IMODE(s.st_mode) != 0o700:
            raise JournalDenied('PV_PRIVATE_DIRECTORY_REQUIRED')
        yield fd
    finally:
        os.close(fd)


def _safe_fd(fd):
    s = os.fstat(fd)
    if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_nlink != 1 or stat.S_IMODE(s.st_mode) != 0o600:
        raise JournalDenied('PV_PRIVATE_FILE_REQUIRED')
    return s


def _stamp(row):
    try:
        if type(row) is not dict or set(row) != _FIELDS:
            raise ValueError
        raw = row['observed_at_utc']
        if type(raw) is not str or len(raw)>64 or 'T' not in raw:
            raise ValueError
        stamp = datetime.fromisoformat(raw)
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError
        watts = row['ac_power_w']
        sane = type(watts) in (float,int) and 0 <= watts <= MAX_WATTS and math.isfinite(watts)
        if (row['schema'] != 'joenergy.pv-ac/v1' or row['read_only'] is not True
                or type(row['sample_period_seconds']) is not int or row['sample_period_seconds'] != PERIOD_SECONDS
                or not ((row['online'] is True and sane) or (row['online'] is False and watts is None))):
            raise ValueError
        return stamp.astimezone(timezone.utc)
    except (ValueError,TypeError,OverflowError,KeyError) as e:
        raise JournalDenied('PV_INVALID_OUTPUT') from e


def _unique(pairs):
    row=dict(pairs)
    if len(row)!=len(pairs):
        raise JournalDenied('PV_INVALID_JOURNAL_TAIL')
    return row


def _publish(directory, row):
    stamp = _stamp(row)
    filename = stamp.date().isoformat()+'.jsonl'
    payload = (json.dumps(row,allow_nan=False,separators=(',',':'))+'\n').encode()
    if len(payload)>_MAX_RECORD:
        raise JournalDenied('PV_INVALID_OUTPUT')
    fd = os.open(filename,os.O_RDWR|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=directory)
    try:
        s = _safe_fd(fd)
        if s.st_size:
            position=max(0,s.st_size-_MAX_RECORD-1)
            tail=os.pread(fd,s.st_size-position,position)
            if not tail.endswith(b'\n'):
                raise JournalDenied('PV_INVALID_JOURNAL_TAIL')
            lines=tail[:-1].rsplit(b'\n',1)
            if len(lines)==1 and position:
                raise JournalDenied('PV_INVALID_JOURNAL_TAIL')
            try:
                previous=_stamp(json.loads(lines[-1],object_pairs_hook=_unique))
            except (ValueError,UnicodeError) as e:
                raise JournalDenied('PV_INVALID_JOURNAL_TAIL') from e
            if previous.date()!=stamp.date() or previous>=stamp:
                raise JournalDenied('PV_JOURNAL_ORDER')
        if os.write(fd,payload)!=len(payload):
            raise OSError('PV_SHORT_WRITE')
        os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(directory)


def publish(root,row):
    """Append a validated record; caller must own the single-writer slot."""
    with _directory(root) as directory:
        _publish(directory,row)


def _hold_exists(directory):
    try:
        os.stat(HOLD,dir_fd=directory,follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _mark(directory):
    fd=os.open(HOLD,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
    try:
        s=_safe_fd(fd)
        marker=b'No further radio until verified cleanup.\n'
        if os.write(fd,marker)!=len(marker):
            raise OSError('PV_SHORT_WRITE')
        os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(directory)
    return s.st_dev,s.st_ino


async def run_journal_tick(root, *, boot, authorize, healthy, read,
                           wall=time.time, mono=time.monotonic,
                           clock=lambda:datetime.now(timezone.utc)):
    """Use the existing slot/runner, retain hold on every unproven result.

    Root is a dedicated stable operator-owned state directory. No stale marker is
    removed automatically. A durable published record is the only success path.
    """
    with _directory(root) as directory:
        if _hold_exists(directory):
            raise JournalDenied('PV_PREVIOUS_CLEANUP_UNPROVEN')
        marker=None

        def same_root():
            current=os.stat(root,follow_symlinks=False)
            original=os.fstat(directory)
            if (current.st_dev,current.st_ino)!=(original.st_dev,original.st_ino):
                raise JournalDenied('PV_PRIVATE_DIRECTORY_CHANGED')

        async def gate_read():
            nonlocal marker
            same_root()
            marker=_mark(directory)
            return await read()

        def sink(row):
            same_root()
            hold=os.stat(HOLD,dir_fd=directory,follow_symlinks=False)
            if marker!=(hold.st_dev,hold.st_ino) or not stat.S_ISREG(hold.st_mode) or hold.st_nlink!=1:
                raise JournalDenied('PV_CLEANUP_MARKER_CHANGED')
            _publish(directory,row)
            os.unlink(HOLD,dir_fd=directory)
            os.fsync(directory)

        return await run_tick(root,boot=boot,authorize=authorize,healthy=healthy,
                              read=gate_read,sink=sink,wall=wall,mono=mono,clock=clock)
