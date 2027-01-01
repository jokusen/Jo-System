"""Portable read-only temperature history from a trusted standalone Health SQLite copy."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
import time

from JoHealth.device_freshness import TEMPERATURES, FAST_AGE_SECONDS
from JoHealth.room_history_writer import ROOMS, ROOM_TEMPERATURE_BOUNDS, LOCAL_SCHEMA
from JoHome.shelly_inventory import MAX_AGE_SECONDS

WINDOWS = {"6h": 21600, "24h": 86400, "7d": 604800}
LG = ("flow_c", "return_c", "heating_target_c", "outdoor_c")
LG_BOUNDS = {name: (minimum, maximum) for name, minimum, maximum in TEMPERATURES.values()}
MAX_ROWS = 12000
CLOUD_ROW_DELAY = 60


def object_value(value):
    return value if isinstance(value, dict) else {}


def number(value, minimum, maximum):
    return value if type(value) in (int, float) and minimum <= value <= maximum else None


def cloud_timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.timestamp() if stamp.tzinfo is not None else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def json_object(value):
    if not isinstance(value, str):
        return {}
    try:
        return object_value(json.loads(value))
    except ValueError:
        return {}


def lg_point(data, name, row_time, *, require_fresh=False):
    """Apply the existing Health writer's field-specific bounds to stored data."""
    data = object_value(data)
    if (require_fresh or "fresh" in data) and data.get("fresh") is not True:
        return None, None
    reading = object_value(object_value(data.get("temperatures")).get(name))
    stamp = number(reading.get("observed_at"), row_time - FAST_AGE_SECONDS, row_time)
    value = number(reading.get("value_c"), *LG_BOUNDS[name])
    return stamp, value


def add_point(points, previous, name, stamp, value, row_time, start, end):
    if value is None or stamp is None or not start <= stamp <= end:
        if points and points[-1][1] is not None:
            points.append([max(row_time, points[-1][0]), None])
    elif stamp > previous.get(name, -1):
        previous[name] = stamp
        points.append([stamp, value])


def temperature_history(window, *, db, heating_key, now=None, room_source="cloud"):
    """Export a bounded window without connecting to any device or changing the copy."""
    if room_source not in ("cloud","local"):
        raise ValueError("Explicit room history source required")
    if window not in WINDOWS:
        raise ValueError("Unsupported history window")
    if (not isinstance(heating_key, str) or not 1 <= len(heating_key) <= 10
            or any(c not in "0123456789" for c in heating_key)):
        raise ValueError("Heating key must be an explicit numeric schema key")
    heating_path = f'$.joenergy."{heating_key}"'
    end = int(time.time() if now is None else now)
    start = end - WINDOWS[window]
    series = {name: [] for name in (*ROOMS, *LG)}
    previous = {}
    try:
        # A standalone, consistent SQLite backup is required. Immutable mode
        # does not create WAL/SHM sidecars and must not be used on a live writer.
        db = Path(db).resolve(strict=True)
        if not db.is_file():
            raise ValueError("Expected standalone SQLite file")
        if any(Path(str(db) + suffix).exists() or Path(str(db) + suffix).is_symlink()
               for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError("SQLite copy has journal sidecars")
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1",
                                     uri=True, timeout=1)) as connection:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("PRAGMA trusted_schema = OFF")
            rows = connection.execute("""
                SELECT ts,
                  CASE WHEN json_valid(payload) THEN json_extract(payload, '$.room_climate') END,
                  CASE WHEN json_valid(payload) THEN
                    CASE WHEN json_type(payload, '$.room_climate_local') IS NULL
                      THEN json_extract(payload, '$.room_climate')
                      ELSE json_extract(payload, '$.room_climate_local') END
                    END,
                  CASE WHEN json_valid(payload) THEN json_extract(payload, ?) END
                FROM samples WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT ?
            """, (heating_path, start - CLOUD_ROW_DELAY, end, MAX_ROWS + 1))
            for index, (ts, room_json, local_json, lg_json) in enumerate(rows):
                if index == MAX_ROWS:
                    raise RuntimeError("History limit exceeded")
                room_data = json_object(room_json)
                if room_source == "local":
                    append_local_rooms(json_object(local_json), ts, start, end, series, previous)
                else:
                    append_rooms(room_data, ts, start, end, series, previous)
                data = json_object(lg_json)
                for name in LG:
                    stamp, value = lg_point(data, name, ts)
                    add_point(series[name], previous, name, stamp, value, ts, start, end)
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise RuntimeError("History unavailable") from exc
    for points in series.values():
        points.sort(key=lambda point: point[0])
    return {"range": window, "start": start, "end": end, "unit": "°C",
            "rooms_time_basis": "local_gateway_receipt" if room_source == "local" else "cloud_poll", "rooms_physical_sensor_at": None,
            "lg_time_basis": "passive_register_observation", "series": series}


def cloud_room_point(data, name, ts):
    """Existing cloud poll freshness and per-room bounds, not sensor time."""
    state = data.get("state") if data.get("schema") == "joenergy-room-cloud-v1" else None
    stamp = cloud_timestamp(data.get("cloud_polled_at")) if state in ("cloud_ok_age_unverified", "partial") else None
    stamp = number(stamp, ts - 600, ts + CLOUD_ROW_DELAY)
    reading = object_value(object_value(data.get("rooms")).get(name))
    value = number(reading.get("temperature_c"), *ROOM_TEMPERATURE_BOUNDS[name]) if reading.get("online") is True else None
    return stamp,value


def append_rooms(data, ts, start, end, series, previous):
    if data.get("schema") == "joenergy-room-cloud-v1" and data.get("state") == "not_due":
        return
    for name in ROOMS:
        stamp,value=cloud_room_point(data,name,ts)
        add_point(series[name],previous,name,stamp,value,ts,start,end)


def local_room_point(data, name, ts):
    """Revalidate stored approximate gateway receipt and explicit quality."""
    if data.get("schema") != LOCAL_SCHEMA:
        return None,None
    recorded=number(cloud_timestamp(data.get("recorded_at")),ts,ts+CLOUD_ROW_DELAY)
    poll=number(cloud_timestamp(data.get("local_polled_at")),recorded-30,recorded) if recorded is not None else None
    accepted=(data.get("state") in ("local_ok_age_unverified","partial") and poll is not None
              and recorded-poll<30 and data.get("sample_age_confirmed") is False
              and data.get("physical_sensor_at") is None)
    reading=object_value(object_value(data.get("rooms")).get(name))
    valid=(accepted and reading.get("online") is True
           and reading.get("quality")=="gateway_recent_unverified"
           and reading.get("physical_sample_at") is None
           and reading.get("physical_sample_fresh") is False)
    stamp=number(cloud_timestamp(reading.get("gateway_received_at")),recorded-MAX_AGE_SECONDS,recorded) if valid else None
    value=number(reading.get("temperature_c"),*ROOM_TEMPERATURE_BOUNDS[name]) if valid else None
    return stamp,value


def append_local_rooms(data, ts, start, end, series, previous):
    if data.get("schema")==LOCAL_SCHEMA and data.get("state")=="not_due":
        return
    for name in ROOMS:
        stamp,value=local_room_point(data,name,ts)
        add_point(series[name],previous,name,stamp,value,ts,start,end)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Standalone, consistent SQLite backup copy")
    parser.add_argument("--heating-key", required=True, help="Numeric key under joenergy in the schema")
    parser.add_argument("--window", choices=WINDOWS, default="24h")
    parser.add_argument("--room-source", choices=("cloud","local"), default="cloud")
    parser.add_argument("--at", type=int, help="Optional end of window, Unix timestamp (seconds)")
    args = parser.parse_args(argv)
    try:
        result = temperature_history(args.window, db=args.database,
                                     heating_key=args.heating_key, now=args.at, room_source=args.room_source)
        output = json.dumps(result, ensure_ascii=False, allow_nan=False)
    except (OSError, ValueError, RuntimeError, OverflowError) as exc:
        # Keep filenames, payloads and private values out of the error output.
        print(f"Temperature history unavailable: {type(exc).__name__}", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
