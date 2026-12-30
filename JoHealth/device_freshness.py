# SPDX-License-Identifier: EUPL-1.2
"""Data freshness inside the existing Health writer. No sockets or new collector.

Accept a trusted report from the existing passive decoder; never infer measurements from TCP status.
Only the normal Health transaction writes transition state and alert rows.
"""
from datetime import datetime, timezone
import json
import math

FAST_AGE_SECONDS = 35
DEBOUNCE_SECONDS = 60
STATE_PREFIX = 'joenergy_data_v1_'
def devices(heating_unit, meter_unit):
    if (any(type(u) is not int or not 1 <= u <= 247 for u in (heating_unit,meter_unit))
            or heating_unit == meter_unit):
        raise ValueError('Two distinct explicit Modbus units required')
    return ((heating_unit, 'Heating'), (meter_unit, 'Energy meter'))

# Keyed by function code and zero-based address. Bounds are display sanity checks.
TEMPERATURES = {
    (4, 3): ('flow_c', -30, 90),
    (4, 2): ('return_c', -30, 90),
    (3, 2): ('heating_target_c', 0, 90),
    (4, 12): ('outdoor_c', -60, 80),
}


def number(value):
    try:
        return (float(value) if type(value) in (int, float)
                and math.isfinite(value) else None)
    except OverflowError:
        return None


def observation_time(value, now):
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            return None
        ts = stamp.timestamp()
        return ts if math.isfinite(ts) and ts <= now else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _passive(report):
    source = report.get('source', {}) if isinstance(report, dict) else {}
    return (isinstance(source, dict) and source.get('provenance') == 'passive_hems_capture'
            and source.get('own_modbus_requests') is False)


def _unique_registers(report):
    rows = report.get('registers')
    if not isinstance(rows, list) or len(rows) > 8192:
        return []
    unique, duplicates = {}, set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = tuple(row.get(k) for k in ('unit', 'fc', 'address0'))
        if (any(type(x) is not int for x in key) or not 1 <= key[0] <= 247
                or key[1] not in (1, 2, 3, 4) or not 0 <= key[2] <= 65535):
            continue
        if key in unique:
            duplicates.add(key)
        unique[key] = row
    return [row for key, row in unique.items() if key not in duplicates]


def temperature_observations(report, now, heating_unit):
    if not _passive(report):
        return {}
    result = {}
    for row in _unique_registers(report):
        spec = TEMPERATURES.get((row.get('fc'), row.get('address0')))
        if (spec is None or row.get('unit') != heating_unit or row.get('units') != '°C'
                or row.get('fresh') is not True or row.get('quality') != 'current'):
            continue
        name, minimum, maximum = spec
        value = number(row.get('value'))
        stamp = observation_time(row.get('observed_at'), now)
        if (value is not None and minimum <= value <= maximum
                and stamp is not None and now - stamp <= FAST_AGE_SECONDS):
            result[name] = {'value_c': value, 'observed_at': stamp}
    return result


def read_devices(now, report, *, heating_unit, meter_unit):
    """Use a caller-supplied trusted passive report; never perform a read."""
    result = {str(u): {'fresh': False, 'observed_at': None, 'reason': 'missing'}
              for u, _ in devices(heating_unit,meter_unit)}
    heating = result[str(heating_unit)]
    heating['temperatures'] = {}
    if number(now) is None or not _passive(report):
        for item in result.values():
            item['reason'] = 'unverified_source'
        return result
    older, current = [], []
    for row in _unique_registers(report):
        if row.get('unit') != heating_unit or row.get('quality') not in ('current', 'stale'):
            continue
        fc, address = row['fc'], row['address0']
        if fc == 4 and (address == 13 or 36 <= address <= 45 or address >= 9997):
            continue
        value = row.get('value')
        numeric = number(value)
        spec = TEMPERATURES.get((fc, address))
        if spec is not None and (numeric is None or row.get('units') != '°C'
                                 or not spec[1] <= numeric <= spec[2]):
            continue
        if numeric is None and not (fc in (1, 2) and type(value) is bool):
            continue
        stamp = observation_time(row.get('observed_at'), now)
        if stamp is not None:
            older.append(stamp)
            if (row.get('fresh') is True and row.get('quality') == 'current'
                    and now-stamp <= FAST_AGE_SECONDS):
                current.append(stamp)
    if current:
        heating.update(fresh=True, observed_at=max(current), reason='current')
    elif older:
        heating.update(observed_at=max(older), reason='stale_or_invalid')
    heating['temperatures'] = temperature_observations(report, now, heating_unit)
    meter_report = report.get('meter')
    power = meter_report.get('active_power_w') if isinstance(meter_report,dict) else None
    meter = result[str(meter_unit)]
    if isinstance(power,dict):
        stamp = observation_time(power.get('observed_at'), now)
        value = number(power.get('value'))
        if stamp is not None and value is not None and -100000 <= value <= 100000 and power.get('units') == 'W':
            fresh = power.get('fresh') is True and now-stamp <= FAST_AGE_SECONDS
            meter.update(fresh=fresh, observed_at=stamp, reason='current' if fresh else 'stale_or_invalid')
    return result


def append_alert(connection, ts, level, code, detail):
    """Retention-safe IDs for the existing consumer cursor; no schema change.

    SQLite implicit rowids can restart at 1 after retention empties alerts.
    Keep the high-water mark in existing meta, in the event's transaction.
    """
    row = connection.execute("SELECT val FROM meta WHERE key='health_alert_id_v1'").fetchone()
    high = int(row[0]) if row else 0
    maximum = connection.execute('SELECT coalesce(max(rowid),0) FROM alerts').fetchone()[0]
    event_id = max(high, maximum) + 1
    connection.execute('INSERT INTO alerts (rowid,ts,level,code,detail) VALUES (?,?,?,?,?)',
                       (event_id, int(ts), level, code, detail[:400]))
    connection.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',
                       ('health_alert_id_v1', str(event_id)))


def check(connection, now, observations, *, heating_unit, meter_unit):
    """Persist debounced transitions in caller's existing SQLite transaction."""
    if number(now) is None:
        raise ValueError("Invalid evaluation time")
    result = {}
    for unit, name in devices(heating_unit,meter_unit):
        key = STATE_PREFIX + str(unit)
        row = connection.execute('SELECT val FROM meta WHERE key=?', (key,)).fetchone()
        try:
            state = json.loads(row[0]) if row else {}
        except (ValueError, TypeError):
            state = {}
        if not isinstance(state, dict) or type(state.get('active', False)) is not bool:
            state = {}
        active = state.get('active', False)
        pending = number(state.get('pending_at'))
        recovering = number(state.get('recovering_at'))
        previous_check = number(state.get('checked_at'))
        if previous_check is not None and now < previous_check:
            pending = recovering = None
        # Unobserved downtime cannot prove sustained loss or recovery.
        if previous_check is not None and now-previous_check > 120:
            pending = recovering = None
        item = observations.get(str(unit), {}) if isinstance(observations,dict) else {}
        if not isinstance(item,dict):
            item = {}
        stamp = number(item.get('observed_at'))
        if stamp is not None and stamp > now:
            stamp = None
        fresh = (item.get('fresh') is True and stamp is not None
                 and 0 <= now-stamp <= FAST_AGE_SECONDS)
        event = None
        if fresh:
            pending = None
            if active:
                if recovering is None:
                    recovering = now
                elif now-recovering >= DEBOUNCE_SECONDS:
                    active = False
                    recovering = None
                    event = ('INFO', 'joenergy_data_restored_',
                             f'{name} (Modbus-ID {unit}): gültige Messwerte wieder stabil vorhanden.')
            else:
                recovering = None
        else:
            recovering = None
            if not active:
                if pending is None:
                    pending = now
                elif now-pending >= DEBOUNCE_SECONDS:
                    active = True
                    pending = None
                    event = ('WARNING', 'joenergy_data_lost_',
                             f'{name} (Modbus-ID {unit}): keine frischen gültigen Messwerte; '
                             'Datenstillstand bestätigt. Keine automatische Geräteaktion.')
        if event:
            level, prefix, detail = event
            code = prefix + str(unit)
            append_alert(connection, now, level, code, detail)
        state = {'active': active, 'pending_at': pending,
                 'recovering_at': recovering, 'checked_at': now}
        connection.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',
                           (key, json.dumps(state, separators=(',', ':'))))
        reason = item.get('reason')
        if reason not in ('missing','stale','stale_or_invalid','unverified_source','decoder_unavailable'):
            reason = 'missing'
        result[str(unit)] = {'name': name, 'fresh': fresh,
            'observed_at': stamp, 'age_seconds': round(now-stamp, 1) if stamp is not None else None,
            'alarm_active': active,
            'phase': ('recovering' if recovering is not None else 'alarm') if active
                     else ('pending' if pending is not None else 'healthy'),
            'reason': 'current' if fresh else reason}
        if unit == heating_unit and 'temperatures' in item:
            temperatures = item['temperatures']
            clean = {}
            if isinstance(temperatures,dict):
                for metric, minimum, maximum in TEMPERATURES.values():
                    reading = temperatures.get(metric)
                    if not isinstance(reading,dict):
                        continue
                    value = number(reading.get('value_c'))
                    observed = number(reading.get('observed_at'))
                    if (value is not None and minimum <= value <= maximum
                            and observed is not None and 0 <= now-observed <= FAST_AGE_SECONDS):
                        clean[metric] = {'value_c':value,'observed_at':observed}
            result[str(unit)]['temperatures'] = clean
    return result
