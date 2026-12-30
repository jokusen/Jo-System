# SPDX-License-Identifier: EUPL-1.2
"""Original local JoHome room snapshot/cache contract over the public BLE relay.

No discovery, Cloud fallback, registration or control. The caller provides a
private explicit mapping; public transport/packet validation is reused.
"""
from datetime import datetime, timezone
import hashlib
import json
import threading
import time

from JoHome import shelly_relay
from JoHome.shelly_inventory import MAX_AGE_SECONDS, _unique_pairs

CACHE_SECONDS = 30


def validate_config(config):
    if (not isinstance(config, dict) or set(config) != {"version", "gateways", "sensors"}
            or not isinstance(config["sensors"], list) or not 1 <= len(config["sensors"]) <= 30):
        raise ValueError("configuration")
    labels, sensors = [], []
    for sensor in config["sensors"]:
        if not isinstance(sensor, dict) or set(sensor) != {"label", "mac", "outdoor"}:
            raise ValueError("sensor")
        label = sensor["label"]
        if (not isinstance(label, str) or not 1 <= len(label.strip()) <= 95
                or any(ord(c) < 32 for c in label)
                or label.strip().casefold() in {v.casefold() for v in labels}):
            raise ValueError("label")
        labels.append(label.strip())
        sensors.append({"mac": sensor["mac"], "outdoor": sensor["outdoor"]})
    relay_config = {"version": config["version"], "gateways": config["gateways"], "sensors": sensors}
    shelly_relay._validate_config(relay_config)
    return relay_config, labels


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def _number(value, low, high):
    return value if type(value) in (int, float) and low <= value <= high else None


def render_snapshot(report, labels, *, now):
    """Use only the original assigned slots and recheck receipt age at display."""
    anchor = report["as_of"]
    if type(anchor) is not int or not 0 <= anchor <= now or now - anchor >= CACHE_SECONDS:
        raise ValueError("relay snapshot expired or clock changed")
    state = report["state"]
    if state not in {"ok", "partial", "gateways_unavailable"}:
        raise ValueError("relay state")
    assigned = [row for row in report["devices"] if row["assigned"] is True]
    if len(assigned) != len(labels):
        raise ValueError("sensor mapping")
    readings = []
    for i, (label, row) in enumerate(zip(labels, assigned), 1):
        if row["room"] != f"Sensor {i}":
            raise ValueError("slot mapping")
        age = row.get("gateway_age_seconds")
        age = age + now - anchor if type(age) is int and age >= 0 else None
        temp = _number(row.get("temperature_c"), -40, 65)
        humidity = _number(row.get("humidity_percent"), 0, 100)
        battery = _number(row.get("battery_percent"), 0, 100)
        valid = (state in ("ok", "partial") and row["status"] == "recent"
                 and age is not None and 0 <= age <= MAX_AGE_SECONDS
                 and None not in (temp, humidity, battery))
        readings.append({
            "label": label, "online": valid, "status_recent": valid,
            "status_quality": "gateway_recent_unverified" if valid else
                "gateway_stale" if age is not None and age > MAX_AGE_SECONDS else row["status"],
            "temperature_c": temp if valid else None,
            "humidity_percent": humidity if valid else None,
            "battery_percent": battery if valid else None,
            "gateway_received_at": _iso(now-age) if age is not None and 0 <= age <= now else None,
            "gateway_age_seconds": age,
            "physical_sample_at": None,
            "physical_sample_time_verified": False, "identity_verified": False,
        })
    return {"source": "shelly_local_ble_relay", "state": state,
            "last_local_poll": _iso(anchor), "last_cloud_poll": None,
            "gateway_count": report["gateway_count"], "gateways_valid": report["gateways_valid"],
            "gateway_receipt_time_basis": "approximate_untrusted_lan",
            "control_enabled": False, "readings": readings}


def snapshot_from_config(config):
    relay_config, labels = validate_config(config)
    report = shelly_relay.capture(relay_config)
    return render_snapshot(report, labels, now=int(time.time()))


class ClimateSource:
    """Original bounded local read cache; no retry or autonomous background thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._key = None
        self._at = None
        self._report = None

    def snapshot(self, raw):
        config = json.loads(raw, object_pairs_hook=_unique_pairs,
                            parse_constant=shelly_relay._invalid_constant)
        relay_config, labels = validate_config(config)
        key = hashlib.sha256(raw).digest()
        with self._lock:
            tick = time.monotonic()
            now = int(time.time())
            if (self._key == key and self._report is not None
                    and 0 <= tick-self._at < CACHE_SECONDS
                    and 0 <= now-self._report["as_of"] < CACHE_SECONDS):
                return render_snapshot(self._report, labels, now=now)
            # Never serve old cached measurements after a failed or changed input.
            self._key = self._report = self._at = None
            report = shelly_relay.capture(relay_config)
            result = render_snapshot(report, labels, now=int(time.time()))
            self._key, self._report, self._at = key, report, time.monotonic()
            return result
