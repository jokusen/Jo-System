"""Read-only bridge from the existing JoStage Health monitor into JoHome.

No socket, Modbus or systemd access. Never shows an old snapshot as healthy.
"""
import argparse
import json
from contextlib import closing
import math
import os
import sqlite3
import stat
import time
from pathlib import Path

from JoHealth.device_freshness import FAST_AGE_SECONDS

MAX_AGE_SECONDS = 180  # 60-second monitoring cadence, with modest jitter
MAX_BYTES = 65536


def _stamp(value):
    try:
        return float(value) if type(value) in (int, float) and math.isfinite(value) else None
    except OverflowError:
        return None


def _reported_fresh(item, ts, now):
    """Check optional writer evidence at the monitor's check, not at read time.

    Older snapshots contain only fresh/alarm_active/phase. Explicit modern
    fields must not contradict that flag. The integer snapshot clock may
    truncate a fraction of a second from the actual check time.
    """
    if item.get('fresh') is not True:
        return False
    if 'reason' in item and item['reason'] != 'current':
        return False
    if 'age_seconds' in item:
        age = _stamp(item['age_seconds'])
        if age is None or not 0 <= age <= FAST_AGE_SECONDS:
            return False
    if 'observed_at' in item:
        observed = _stamp(item['observed_at'])
        if (observed is None or observed > now
                or not -1 < ts - observed <= FAST_AGE_SECONDS):
            return False
    return True


def _latest(path):
    # Fixed local source, no path supplied through HTTP. Refuse a symlink or a
    # nonregular file, and bound the JSON before parsing.
    if not hasattr(os, 'O_NOFOLLOW'):
        raise OSError('snapshot reader requires no-follow support')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size <= MAX_BYTES:
            raise ValueError('invalid health snapshot')
        with os.fdopen(fd, 'rb', closefd=False) as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('oversized health snapshot')
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError('invalid health snapshot')
        return obj
    finally:
        os.close(fd)


def _history(path, now, events):
    if path.is_symlink() or not path.is_file():
        return [], False
    # Use a consistent standalone backup, not an actively written database.
    path = path.resolve(strict=True)
    if any(Path(str(path) + suffix).exists() or Path(str(path) + suffix).is_symlink()
           for suffix in ('-wal', '-shm', '-journal')):
        return [], False
    uri = path.as_uri() + '?mode=ro&immutable=1'
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as con:
        con.execute('PRAGMA query_only=ON')
        con.execute('PRAGMA trusted_schema=OFF')
        # LIMIT bounds results, not scans through unrelated alerts. Bound SQL
        # work as well; an interrupted history remains explicitly unavailable.
        remaining = 100
        def budget():
            nonlocal remaining
            remaining -= 1
            return remaining <= 0
        con.set_progress_handler(budget, 1000)
        rows = con.execute(
            'SELECT ts, code, level FROM alerts WHERE code IN (?,?,?,?) '
            'ORDER BY rowid DESC LIMIT 8', tuple(events)
        ).fetchall()
    results = []
    for ts, code, level in rows:
        stamp = _stamp(ts)
        if (stamp is None or stamp > now + 60 or stamp < 1577836800
                or code not in events or level not in ('INFO', 'WARNING')):
            continue
        results.append({'at': int(stamp), 'code': code, 'level': level,
                        'message': events[code]})
    return results, True


def health_snapshot(*, latest_path, heating_unit, meter_unit, database_path=None, now=None):
    """Read trusted, local copies; unknown or stale status is never healthy."""
    now = time.time() if now is None else now
    if _stamp(now) is None:
        raise ValueError('invalid evaluation time')
    if (any(type(unit) is not int or not 1 <= unit <= 247
            for unit in (heating_unit, meter_unit)) or heating_unit == meter_unit):
        raise ValueError('select two distinct Modbus unit keys (1–247)')
    path = Path(latest_path)
    db = None if database_path is None else Path(database_path)
    device_keys = ((heating_unit, 'Wärmepumpe'), (meter_unit, 'Energiezähler'))
    events = {f'joenergy_data_{event}_{unit}': f'{name}: {message}'
              for unit, name in device_keys
              for event, message in (('lost', 'Messdaten ausgefallen'),
                                     ('restored', 'Messdaten wieder vorhanden'))}
    devices = [{'unit': unit, 'name': name, 'state': 'unknown',
                'fresh': False, 'alarm_active': None} for unit, name in device_keys]
    result = {'available': False, 'checked_at': None, 'devices': devices,
              'history_available': False, 'events': []}
    try:
        doc = _latest(path)
        ts = _stamp(doc.get('ts'))
        if ts is None or not 0 <= now - ts <= MAX_AGE_SECONDS:
            return result  # host/monitor stopped: NEVER show old green states
        observations = doc.get('joenergy')
        if not isinstance(observations, dict):
            return result
        result['available'] = True
        result['checked_at'] = int(ts)
        for row in devices:
            item = observations.get(str(row['unit']))
            if not isinstance(item, dict):
                continue
            alarm = item.get('alarm_active')
            fresh = _reported_fresh(item, ts, now)
            if type(alarm) is not bool:
                continue
            row['fresh'] = fresh
            row['alarm_active'] = alarm
            # Pending/recovering are not a proven healthy state.
            phase = item.get('phase')
            row['state'] = ('alarm' if alarm else 'healthy'
                            if fresh and phase == 'healthy' else 'checking')
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        return result
    try:
        if db is not None:
            result['events'], result['history_available'] = _history(db, now, events)
    except (OSError, sqlite3.Error, ValueError):
        pass  # Do not lose current status if only history is unavailable.
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description='Read a private local JoEnergy health snapshot.')
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--database', type=Path, help='optional consistent standalone SQLite backup')
    parser.add_argument('--heating-unit', type=int, required=True)
    parser.add_argument('--meter-unit', type=int, required=True)
    args = parser.parse_args(argv)
    try:
        result = health_snapshot(latest_path=args.snapshot, database_path=args.database,
                                 heating_unit=args.heating_unit, meter_unit=args.meter_unit)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['available'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
