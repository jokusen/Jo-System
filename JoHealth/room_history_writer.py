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
LOCAL_SCHEMA = "joenergy-room-local-v1"
LOCAL_KEY = "joenergy_room_local_last_attempt_v1"
LOCAL_POLL_KEY = "joenergy_room_local_poll_v1"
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


def _timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        seconds = stamp.timestamp() if stamp.tzinfo is not None else None
        return seconds if seconds is not None and math.isfinite(seconds) else None
    except (ValueError,TypeError,OverflowError,OSError):
        return None


def normalize_local(data, now, last_poll=None):
    """Normalize the existing local BLE snapshot without implying sensor time.

    This is gateway receipt evidence, not physical measurement verification.
    Only the explicitly mapped canonical room slots are stored.
    """
    from JoHome.shelly_inventory import MAX_AGE_SECONDS
    from JoHome.web.climate import CACHE_SECONDS
    out = {"schema":LOCAL_SCHEMA, "recorded_at":iso(now),
           "local_polled_at":None, "physical_sensor_at":None,
           "sample_age_confirmed":False, "state":"unavailable", "rooms":{}}
    if (not isinstance(data,dict) or data.get("source")!="shelly_local_ble_relay"
            or data.get("state") not in ("ok","partial")
            or data.get("gateway_receipt_time_basis")!="approximate_untrusted_lan"
            or data.get("control_enabled") is not False
            or data.get("last_cloud_poll") is not None):
        return out
    stamp = _timestamp(data.get("last_local_poll"))
    if stamp is None or not 0 <= now-stamp < CACHE_SECONDS:
        out["state"]="invalid_poll_time"
        return out
    out["local_polled_at"]=iso(stamp)
    if last_poll is not None and stamp<=last_poll:
        out["state"]="repeated_poll"
        return out
    readings=data.get("readings")
    if not isinstance(readings,list) or not 1<=len(readings)<=30:
        out["state"]="incomplete"
        return out
    mapped={}
    for reading in readings:
        if not isinstance(reading,dict):
            out["state"]="invalid_room";return out
        name=canonical(reading.get("label"))
        if name is None:
            continue  # Other explicitly configured sensors are not history slots.
        if name in mapped:
            out["state"]="invalid_room";return out
        mapped[name]=reading
    if not mapped:
        out["state"]="incomplete";return out
    good=0
    for name in ROOMS:
        entry=mapped.get(name,{})
        receipt=_timestamp(entry.get("gateway_received_at"))
        age=entry.get("gateway_age_seconds")
        temp=finite(entry.get("temperature_c"),*ROOM_TEMPERATURE_BOUNDS[name])
        humidity=finite(entry.get("humidity_percent"),0,100)
        battery=finite(entry.get("battery_percent"),0,100)
        valid=(entry.get("online") is True and entry.get("status_recent") is True
               and entry.get("status_quality")=="gateway_recent_unverified"
               and entry.get("physical_sample_at") is None
               and entry.get("physical_sample_time_verified") is False
               and entry.get("identity_verified") is False
               and type(age) is int and 0<=age<=MAX_AGE_SECONDS
               and receipt is not None and 0<=now-receipt<=MAX_AGE_SECONDS
               and stamp<=receipt+age<=now
               and None not in (temp,humidity,battery))
        good+=int(valid)
        out["rooms"][name]={"temperature_c":temp if valid else None,
            "humidity_percent":humidity if valid else None,"battery_percent":battery if valid else None,
            "online":valid,"quality":"gateway_recent_unverified" if valid else "missing",
            "gateway_received_at":iso(receipt) if valid else None,
            "physical_sample_at":None,"physical_sample_fresh":False}
    out["state"]="local_ok_age_unverified" if good==len(ROOMS) else "partial"
    return out


def collect(c, now, reader=None, *, clock=None, source="cloud"):
    """At most one attempt per source every five minutes, same transaction."""
    if source not in ("cloud","local"):
        raise ValueError("Explicit room history source required")
    local=source=="local"
    key,poll_key,schema,normalizer=(LOCAL_KEY,LOCAL_POLL_KEY,LOCAL_SCHEMA,normalize_local) if local else (KEY,POLL_KEY,SCHEMA,normalize)
    if reader is None:
        return None
    row=c.execute("SELECT val FROM meta WHERE key=?",(key,)).fetchone()
    try:
        last=float(row[0]) if row else None
        if last is not None and not math.isfinite(last):last=None
    except (ValueError,TypeError,OverflowError):
        last=None
    if last is not None and 0<=now-last<INTERVAL:
        return {"schema": schema, "state": "not_due"}
    c.execute("INSERT OR REPLACE INTO meta (key,val) VALUES (?,?)",(key,str(int(now))))
    row=c.execute("SELECT val FROM meta WHERE key=?",(poll_key,)).fetchone()
    try: prior=float(row[0]) if row else None
    except (ValueError,TypeError):prior=None
    try:
        data=reader()
        out=normalizer(data,max(now,clock()) if clock is not None else now,prior)
    except Exception:
        out=normalizer(None,now)
    if out["state"] in ("cloud_ok_age_unverified","local_ok_age_unverified","partial"):
        stamp=datetime.fromisoformat(out["local_polled_at" if local else "cloud_polled_at"]).timestamp()
        c.execute("INSERT OR REPLACE INTO meta (key,val) VALUES (?,?)",(poll_key,str(stamp)))
    return out
