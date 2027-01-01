"""Read-only, fail-closed evidence for JoHome's historic heating shadow.

Uses the existing JoEnergy Health SQLite; never opens a Modbus connection,
never creates a database, never emits a suggested LG register value.
"""
from __future__ import annotations

from contextlib import closing
import argparse
import json
import math
from pathlib import Path
import sqlite3
import time

from .temperature_history import json_object, cloud_timestamp, lg_point, local_room_point

from JoHealth.room_history_writer import ROOMS, ROOM_TEMPERATURE_BOUNDS
INDOORS = ("wohnzimmer", "kinderzimmer", "badezimmer")
WINDOW_SECONDS = 14 * 86400
MAX_ROWS = 40000
# A stored row may precede the Cloud poll by 60 s or follow it by 600 s;
# a verified sensor timestamp can precede its recording by another 5400 s.
ROW_LOOKBACK = 60
ROW_LOOKAHEAD = 600 + 5400


def _stamp(value):
    stamp = cloud_timestamp(value)
    return stamp if stamp is not None and math.isfinite(stamp) else None


def _number(value, low, high):
    return value if type(value) in (int, float) and low <= value <= high and math.isfinite(value) else None


def _empty(reason, *, start=None, end=None):
    return {
        "status": "BLOCKED",
        "archive_readable": False,
        "control_enabled": False,
        "recommended_shift_k": None,
        "window_days": 14,
        "start": start,
        "end": end,
        "room_basis": "cloud_poll_vs_local_gateway_receipt_vs_verified_sample",
        "lg_basis": "passive_modbus_observation",
        "room_cloud_days": {room: 0 for room in ROOMS},
        "room_verified_days": {room: 0 for room in ROOMS},
        "room_local_gateway_days": {room: 0 for room in ROOMS},
        "lg_valid_days": 0,
        "blocking_reasons": [reason],
    }


def _evaluation_window(heating_key, now):
    if (not isinstance(heating_key, str) or not 1 <= len(heating_key) <= 10
            or any(c not in "0123456789" for c in heating_key)):
        raise ValueError("Heating key must be an explicit numeric schema key")
    heating_path = f'$.joenergy."{heating_key}"'
    now = time.time() if now is None else now
    if _number(now, 0, 253402300799) is None:
        raise ValueError("Invalid evaluation time")
    end = int(now)
    start = end - WINDOW_SECONDS
    return heating_path, start, end


def history_evidence(*, db: Path, heating_key: str, now: float | None = None) -> dict:
    """Read only a consistent, standalone SQLite copy; reject all sidecars."""
    _, start, end = _evaluation_window(heating_key, now)
    try:
        db = Path(db).resolve(strict=True)
        if not db.is_file():
            raise ValueError("Expected standalone SQLite file")
        if any(Path(str(db) + suffix).exists() or Path(str(db) + suffix).is_symlink()
               for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError("SQLite copy has journal sidecars")
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1",
                                     uri=True, timeout=2)) as connection:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("PRAGMA trusted_schema = OFF")
            return history_evidence_from_connection(connection,heating_key=heating_key,now=end)
    except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError, OverflowError):
        return _empty("Vorhandenes Temperaturarchiv nicht sicher lesbar.", start=start, end=end)


def history_evidence_from_connection(connection, *, heating_key: str, now: float | None = None) -> dict:
    """Use one bounded SELECT on the caller's trusted existing read-only connection.

    The caller opens its approved local Health database using SQLite mode=ro
    (not immutable for a live owner) and sets query_only=ON, trusted_schema=OFF.
    This adapter does not open files, set pragmas, commit, close the connection,
    or issue device requests. It does not turn receipt time into physical time
    or grant any control authority. The ordinary CLI still accepts copies only.
    """
    heating_path, start, end = _evaluation_window(heating_key, now)
    cloud_days = {room: set() for room in ROOMS}
    verified_days = {room: set() for room in ROOMS}
    local_days = {room: set() for room in ROOMS}
    lg_days = set()
    seen = 0
    try:
        if (not isinstance(connection, sqlite3.Connection)
                or connection.execute("PRAGMA query_only").fetchone() != (1,)
                or connection.execute("PRAGMA trusted_schema").fetchone() != (0,)):
            return _empty("Lesende Datenbankverbindung nicht bestätigt.", start=start, end=end)
        with closing(connection.execute("""
            SELECT ts,
              CASE WHEN json_valid(payload) THEN json_extract(payload, '$.room_climate') END,
              CASE WHEN json_valid(payload) THEN
                CASE WHEN json_type(payload, '$.room_climate_local') IS NULL
                  THEN json_extract(payload, '$.room_climate')
                  ELSE json_extract(payload, '$.room_climate_local') END
                END,
              CASE WHEN json_valid(payload) THEN json_extract(payload, ?) END
            FROM samples WHERE ts >= ? AND ts < ? ORDER BY ts LIMIT ?
        """, (heating_path, start - ROW_LOOKBACK, end + ROW_LOOKAHEAD, MAX_ROWS + 1))) as cursor:
            for ts, room_json, local_json, lg_json in cursor:
                seen += 1
                if seen > MAX_ROWS:
                    return _empty("Datenmenge überschreitet sichere Auswertungsgrenze.", start=start, end=end)
                if _number(ts, start - ROW_LOOKBACK, end + ROW_LOOKAHEAD) is None:
                    continue
                room_data = json_object(room_json)
                schema, state = room_data.get("schema"), room_data.get("state")
                is_cloud = (schema == "joenergy-room-cloud-v1"
                            and state in ("cloud_ok_age_unverified", "partial"))
                # This is a reserved, explicitly versioned *future* producer
                # contract. The installed Cloud-v1 writer never supplies it.
                is_verified = (schema == "joenergy-room-verified-v1"
                               and state == "sensor_samples_verified")
                if is_cloud or is_verified:
                    event_time = _stamp(room_data.get(
                        "cloud_polled_at" if is_cloud else "recorded_at"))
                    # The Health row is created before the Cloud callback.
                    if event_time is not None and ts - 600 <= event_time <= ts + 60:
                        readings = room_data.get("rooms")
                        if isinstance(readings, dict):
                            for room in ROOMS:
                                reading = readings.get(room)
                                if not isinstance(reading, dict) or reading.get("online") is not True:
                                    continue
                                temp = _number(reading.get("temperature_c"), *ROOM_TEMPERATURE_BOUNDS[room])
                                if temp is None:
                                    continue
                                if is_cloud:
                                    # Even contradicting 'verified' fields in
                                    # Cloud-v1 cannot override its known quality.
                                    if start <= event_time < end:
                                        cloud_days[room].add(int((event_time - start) // 86400))
                                    continue
                                physical = _stamp(reading.get("physical_sample_at"))
                                # Neither the Cloud poll nor a global
                                # physical_sensor_at is per-sensor evidence.
                                if (room_data.get("sample_age_confirmed") is True
                                        and reading.get("physical_sample_fresh") is True
                                        and reading.get("quality") == "sensor_timestamp_verified"
                                        and physical is not None
                                        and 0 <= event_time - physical <= 5400
                                        and start <= physical < end):
                                    verified_days[room].add(int((physical - start) // 86400))
                local_data=json_object(local_json)
                for room in ROOMS:
                    instant,temp=local_room_point(local_data,room,ts)
                    if instant is not None and temp is not None and start<=instant<end:
                        local_days[room].add(int((instant-start)//86400))
                lg = json_object(lg_json)
                days = []
                for name in ("flow_c", "return_c", "outdoor_c"):
                    instant, temp = lg_point(lg, name, ts, require_fresh=True)
                    if instant is not None and temp is not None and start <= instant < end:
                        days.append(int((instant - start) // 86400))
                if len(days) == 3 and len(set(days)) == 1:
                    lg_days.add(days[0])
    except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError, OverflowError):
        return _empty("Vorhandenes Temperaturarchiv nicht sicher lesbar.", start=start, end=end)

    result = _empty("Keine belastbare Heizkurvenempfehlung freigegeben.", start=start, end=end)
    result["archive_readable"] = True
    result["room_cloud_days"] = {k: len(v) for k, v in cloud_days.items()}
    result["room_verified_days"] = {k: len(v) for k, v in verified_days.items()}
    result["room_local_gateway_days"] = {k: len(v) for k, v in local_days.items()}
    result["lg_valid_days"] = len(lg_days)
    reasons = []
    if any(not cloud_days[k] and not verified_days[k] and not local_days[k] for k in INDOORS):
        reasons.append("Mindestens ein Innenraum hat keine Cloud- oder lokale Gateway-Historie im Prüfzeitraum.")
    if any(len(verified_days[k]) < 14 for k in ("wohnzimmer", "kinderzimmer")):
        reasons.append("Physisch datierte, qualitätsgesicherte Shelly-Messungen über 14 Tage fehlen.")
    if len(lg_days) < 14:
        reasons.append("14 Tage plausibler LG-Vorlauf-/Rücklauf-/Außenwerte fehlen.")
    # Required irrespective of data coverage: a valid measurement archive
    # is never itself authorization for an actual or hypothetical offset.
    reasons.append("Kalibrierung, hydraulischer Abgleich und Regelungsfreigabe werden hier nicht nachgewiesen.")
    result["blocking_reasons"] = reasons
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Review 14-day heating data coverage without control")
    parser.add_argument("database", type=Path, help="consistent standalone SQLite backup")
    parser.add_argument("--heating-key", required=True, help="explicit numeric joenergy schema key")
    parser.add_argument("--at", type=int, help="optional end of coverage window (Unix seconds)")
    args = parser.parse_args(argv)
    try:
        report = history_evidence(db=args.database, heating_key=args.heating_key, now=args.at)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    return 0 if report["archive_readable"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
