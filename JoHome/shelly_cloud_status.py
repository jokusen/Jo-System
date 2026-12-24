"""Offline interpretation of a copied Shelly Cloud status response."""
from __future__ import annotations
import datetime as dt
import json
import math
from pathlib import Path
import re
import argparse
import stat
import sys

def _metric(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        return None
    value = float(value)
    return round(value, 1) if low <= value <= high else None


def _item_status(item):
    status = item.get("status") if isinstance(item, dict) else None
    if not isinstance(status, dict):
        return {}
    power = status.get("devicepower:0")
    battery = power.get("battery") if isinstance(power, dict) else None
    temp = status.get("temperature:0")
    humid = status.get("humidity:0")
    return {
        "temperature_c": _metric(temp.get("tC"), -40, 125) if isinstance(temp, dict) else None,
        "humidity_percent": _metric(humid.get("rh"), 0, 100) if isinstance(humid, dict) else None,
        "battery_percent": _metric(battery.get("percent"), 0, 100) if isinstance(battery, dict) else None,
    }


# Cloud GBLE status._updated is a provider status-update timestamp, NOT
# the time taken from the battery sensor's (absent) clock. Its current
# UTC-like format is an observed Cloud convention rather than a signed sensor
# timestamp. Never promote it to the verified physical-sample contract.
CLOUD_STATUS_MAX_AGE_SECONDS = 600


def cloud_status_update(value, *, now):
    """Return (provider-reported time, age, quality) without certifying BLE age.

    The observed naive Cloud time string is interpreted as UTC for *display
    freshness screening only*. This convention MUST NOT authorize control.
    """
    if not isinstance(value, str) or len(value) > 35:
        return None, None, "unknown"
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", value):
            stamp = dt.datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc)
        else:
            stamp = dt.datetime.fromisoformat(value)
            if stamp.tzinfo is None:
                return None, None, "unknown"
        reported = stamp.timestamp()
        age = now - reported
        if not math.isfinite(age) or age < -5:
            return None, None, "invalid_or_future"
        state = "recent_unverified" if age <= CLOUD_STATUS_MAX_AGE_SECONDS else "stale"
        age = round(age, 3)
        return stamp.astimezone(dt.timezone.utc).isoformat(), age, state
    except (ValueError, TypeError, OverflowError, OSError):
        return None, None, "unknown"


def cloud_packet_id(value):
    if not isinstance(value, dict) or type(value.get("id")) is not int or value["id"] != 0:
        return None
    packet = value.get("pid")
    return packet if type(packet) is int and 0 <= packet <= 255 else None



MAX_INPUT = 200_000

def analyze(snapshot):
    """Interpret a trusted copied reply at an explicit historical reference time."""
    if not isinstance(snapshot, dict) or set(snapshot) != {"as_of", "device_ids", "rows"}:
        raise ValueError("snapshot")
    now, expected, payload = snapshot["as_of"], snapshot["device_ids"], snapshot["rows"]
    if type(now) not in (int, float) or not 0 <= now <= 253402300799:
        raise ValueError("reference time")
    if (not isinstance(expected, list) or not 1 <= len(expected) <= 4 or
            any(not isinstance(i, str) or not re.fullmatch(r"[A-Za-z0-9_-]{6,80}", i)
                for i in expected) or len(set(expected)) != len(expected)):
        raise ValueError("device list")
    if not isinstance(payload, list) or len(payload) > len(expected):
        raise ValueError("status rows")
    by_id = {}
    for item in payload:
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                or item["id"] not in expected or item["id"] in by_id):
            raise ValueError("unexpected device")
        by_id[item["id"]] = item

    readings = []
    for index, device_id in enumerate(expected, 1):
        row = by_id.get(device_id, {})
        online = row.get("online") is True or (type(row.get("online")) is int and row["online"] == 1)
        status = row.get("status") if online else None
        status = status if isinstance(status, dict) else {}
        updated, age, quality = cloud_status_update(status.get("_updated"), now=now)
        is_blu_ht = row.get("gen") == "GBLE" and row.get("code") in ("SBHT-203C", "SBHT-003C")
        pid = cloud_packet_id(status.get("packetid:0")) if is_blu_ht else None
        recent = online and is_blu_ht and pid is not None and quality == "recent_unverified"
        values = _item_status(row) if recent else {}
        if not row:
            quality = "missing"
        elif not online:
            quality = "offline"
        elif not is_blu_ht:
            quality = "unsupported_model"
        elif pid is None and quality == "recent_unverified":
            quality = "invalid_packet"
        readings.append({"sensor": f"Sensor {index}", "online": online,
                         "status_recent": bool(recent), "status_quality": quality,
                         "cloud_status_updated_at": updated,
                         "cloud_status_age_seconds": age,
                         "cloud_status_time_basis": "provider_utc_assumed",
                         "physical_sample_at": None,
                         "physical_sample_time_verified": False,
                         "temperature_c": values.get("temperature_c"),
                         "humidity_percent": values.get("humidity_percent"),
                         "battery_percent": values.get("battery_percent")})
    return {"source": "shelly_cloud_copy", "state": "ok",
            "as_of": now, "control_enabled": False, "readings": readings}


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args(argv)
    try:
        # A regular local file, not a stream or network source.
        if args.snapshot.is_symlink() or not stat.S_ISREG(args.snapshot.stat().st_mode):
            raise ValueError("regular file required")
        with args.snapshot.open("rb") as source:
            raw = source.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            raise ValueError("input too large")
        result = analyze(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                                    parse_constant=_invalid_constant))
    except (OSError, ValueError, UnicodeError, RecursionError, OverflowError):
        print("Cloud status copy cannot be evaluated.", file=sys.stderr)
        return 2
    print(json.dumps(result, allow_nan=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
