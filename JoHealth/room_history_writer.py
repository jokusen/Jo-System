# SPDX-License-Identifier: EUPL-1.2
"""Optional room-temperature history in existing JoEnergy Health writer.
Normalize results supplied by the existing reader; no default reader or device writes.
"""
import math
from datetime import datetime, timezone

KEY = "joenergy_room_last_attempt_v1"
POLL_KEY = "joenergy_room_cloud_poll_v1"
INTERVAL = 300
SCHEMA = "joenergy-room-cloud-v1"
ROOMS = ("wohnzimmer", "kinderzimmer", "badezimmer", "draußen")
ROOM_TEMPERATURE_BOUNDS = {name: (-40, 65) if name == "draußen" else (-30, 55)
                           for name in ROOMS}


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def finite(v, lo, hi):
    return round(float(v), 1) if type(v) in (int, float) and lo <= v <= hi and math.isfinite(v) else None


def canonical(name):
    if not isinstance(name, str):
        return None
    key = name.strip().casefold()
    return "draußen" if key in ("draussen", "aussen") else key if key in ROOMS else None


def normalize(data, now, last_poll=None):
    out = {"schema": SCHEMA, "recorded_at": iso(now),
           "cloud_polled_at": None, "physical_sensor_at": None,
           "sample_age_confirmed": False, "state": "unavailable", "rooms": {}}
    if not isinstance(data, dict) or data.get("state") != "ok":
        return out
    try:
        point = datetime.fromisoformat(data["last_cloud_poll"])
        stamp = point.timestamp() if point.tzinfo is not None else None
        if stamp is None or not math.isfinite(stamp) or not 0 <= now-stamp <= 600:
            out["state"] = "invalid_poll_time"
            return out
    except (ValueError, TypeError, KeyError, OverflowError):
        out["state"] = "invalid_poll_time"
        return out
    out["cloud_polled_at"] = point.astimezone(timezone.utc).isoformat()
    if last_poll is not None and stamp <= last_poll:
        out["state"] = "repeated_poll"
        return out
    readings = data.get("readings")
    if not isinstance(readings, list) or len(readings) != 4:
        out["state"] = "incomplete"
        return out
    by_name = {}
    for entry in readings:
        name = canonical(entry.get("label")) if isinstance(entry, dict) else None
        if name is None or name in by_name:
            out["state"] = "invalid_room"
            return out
        by_name[name] = entry
    if set(by_name) != set(ROOMS):
        out["state"] = "incomplete"
        return out
    good = 0
    for name in ROOMS:
        entry = by_name[name]
        online = entry.get("online") is True
        limits = ROOM_TEMPERATURE_BOUNDS[name]
        temp = finite(entry.get("temperature_c"), *limits) if online else None
        humidity = finite(entry.get("humidity_percent"),0,100) if online else None
        battery = finite(entry.get("battery_percent"),0,100) if online else None
        valid = online and temp is not None and humidity is not None
        good += int(valid)
        out["rooms"][name] = {"temperature_c":temp, "humidity_percent":humidity,
                              "battery_percent":battery, "online":online,
                              "quality":"cloud_polled_age_unverified" if valid else "missing",
                              "physical_sample_fresh":False}
    out["state"] = "cloud_ok_age_unverified" if good == 4 else "partial"
    return out


def collect(c, now, reader=None, *, clock=None):
    """At most one attempt every five minutes; no extra database/table/service."""
    if reader is None:
        return None
    row=c.execute("SELECT val FROM meta WHERE key=?",(KEY,)).fetchone()
    try:
        last=float(row[0]) if row else None
        if last is not None and not math.isfinite(last):last=None
    except (ValueError,TypeError,OverflowError):
        last=None
    if last is not None and 0<=now-last<INTERVAL:
        return {"schema": SCHEMA, "state": "not_due"}
    c.execute("INSERT OR REPLACE INTO meta (key,val) VALUES (?,?)",(KEY,str(int(now))))
    row=c.execute("SELECT val FROM meta WHERE key=?",(POLL_KEY,)).fetchone()
    try: prior=float(row[0]) if row else None
    except (ValueError,TypeError):prior=None
    try:
        data=reader()
        out=normalize(data,max(now,clock()) if clock is not None else now,prior)
    except Exception:
        out=normalize(None,now)
    if out["state"] in ("cloud_ok_age_unverified","partial"):
        stamp=datetime.fromisoformat(out["cloud_polled_at"]).timestamp()
        c.execute("INSERT OR REPLACE INTO meta (key,val) VALUES (?,?)",(POLL_KEY,str(stamp)))
    return out
