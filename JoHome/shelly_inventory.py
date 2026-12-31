"""Offline JoHome BTHome relay snapshot inventory.

Decoder and receipt selection extracted from the existing JoHome local BLE and
passive device inventory modules. No network, hardware or host configuration.
A relay receipt is not a verified physical sample or sensor identity.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import json
from pathlib import Path
import re
import stat

MAX_AGE_SECONDS = 600
MAX_CLOCK_SKEW_SECONDS = 120
MAX_UNASSIGNED = 20
MAX_INPUT = 384 * 1024
MAC_PATTERN = re.compile(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}\Z")


def parse_bthome(encoded):
    """Decode documented unencrypted climate fields; ignore button events.

    Packet ID is optional and is never fabricated.
    """
    if not isinstance(encoded, str) or len(encoded) > 120:
        raise ValueError("payload")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("base64") from None
    if not 8 <= len(data) <= 40 or data[0] != 0x40:
        raise ValueError("header_or_encrypted")
    values = {}
    widths = {0x00: 1, 0x01: 1, 0x2e: 1, 0x3a: 1, 0x45: 2,
              0xf0: 2, 0xf1: 4, 0xf2: 3}
    index = 1
    while index < len(data):
        kind = data[index]
        index += 1
        width = widths.get(kind)
        if width is None or kind in values or index + width > len(data):
            raise ValueError("object_or_duplicate")
        raw = data[index:index+width]
        index += width
        values[kind] = raw
    required = (0x01, 0x2e, 0x45)
    if any(item not in values for item in required):
        raise ValueError("incomplete")
    pid = values[0x00][0] if 0x00 in values else None
    battery = values[0x01][0]
    humidity = values[0x2e][0]
    temperature = round(int.from_bytes(values[0x45], "little", signed=True) / 10, 1)
    if not 0 <= battery <= 100 or not 0 <= humidity <= 100 or not -40 <= temperature <= 65:
        raise ValueError("invalid_value")
    return (pid, battery, humidity, temperature)


def _candidates(data, now, allowed_macs, gateway):
    if not _valid_relay_page(data, now):
        return [], []
    ts, devices = data["ts"], data["devices"]
    found = []
    rejected = []
    for item in devices:
        if not isinstance(item, dict) or len(item) != 1:
            continue
        mac, record = next(iter(item.items()))
        if not isinstance(mac, str) or mac.lower() not in allowed_macs:
            continue
        if not isinstance(record, dict):
            continue
        seen = record.get("last_seen")
        sdata = record.get("sdata")
        if (type(seen) is not int or seen < 0 or seen > ts + 5
                or seen > now + 5 or not isinstance(sdata, dict)):
            continue
        if "fcd2" not in sdata:
            continue
        encoded = sdata["fcd2"]
        try:
            pid, battery, humidity, temp = parse_bthome(encoded)
        except ValueError:
            rejected.append({"mac": mac.lower(), "received": seen})
            continue
        # Preserve the age on the gateway's own checked clock independently
        # of the host reference; clock skew must not make old data recent.
        found.append({"mac": mac.lower(), "received": seen, "page_age": ts - seen,
                      "pid": pid, "battery": battery, "humidity": humidity,
                      "temp": temp, "gateway": gateway})
    return found, rejected


def _valid_mac(value):
    return (isinstance(value, str) and bool(MAC_PATTERN.fullmatch(value))
            and value.lower() != "00:00:00:00:00:00"
            and not (int(value[:2], 16) & 1))


def _valid_relay_page(data, now):
    """The existing strict decoder already validates packets; check page first."""
    return (isinstance(data, dict) and type(data.get("ts")) is int
            and abs(data["ts"] - now) <= MAX_CLOCK_SKEW_SECONDS
            and type(data.get("count")) is int
            and type(data.get("total")) is int
            and type(data.get("offset")) is int and data["offset"] == 0
            and isinstance(data.get("devices"), list)
            and data["count"] == data["total"] == len(data["devices"])
            and 0 <= data["count"] <= 30)


def _entry(room, outdoor, receipts, rejections, gateway_names, now):
    sorted_receipts = sorted(receipts, key=lambda item: item["received"], reverse=True)
    newest = sorted_receipts[0] if sorted_receipts else None
    latest = [item for item in sorted_receipts
              if newest and item["received"] == newest["received"]]
    values = {(item["battery"], item["humidity"], item["temp"]) for item in latest}
    known_pids = {item["pid"] for item in latest if item["pid"] is not None}
    conflict = len(values) > 1 or len(known_pids) > 1
    rejected_latest = bool(rejections and (not newest or max(
        item["received"] for item in rejections) >= newest["received"]))
    # For equal receipt times use the conservative age across both clock
    # references and every tied page, regardless of gateway ordering.
    # A future receipt on either reference is contradictory.
    ages = [age for item in latest
            for age in (now - item["received"], item["page_age"])]
    age = max(ages) if ages and min(ages) >= 0 else None
    recent = bool(newest and not conflict and not rejected_latest
                  and age is not None and age <= MAX_AGE_SECONDS)
    if conflict:
        status = "conflict"
    elif rejected_latest:
        status = "decode_rejected"
    elif not newest:
        status = "not_seen"
    elif recent and room is not None and not outdoor and not (-30 <= newest["temp"] <= 55):
        # Match the existing room-climate plausibility guard.
        status = "invalid_value"
        recent = False
    elif recent:
        status = "recent"
    else:
        status = "stale"

    # Identifiers remain in the supplied private snapshot.
    # Only positional aliases are returned, without persistent handles.
    return {
        "assigned": room is not None,
        "room": room,
        "type": "BTHome-Klimasensor · Modell ungeprüft",
        "status": status,
        "temperature_c": newest["temp"] if recent else None,
        "humidity_percent": newest["humidity"] if recent else None,
        "battery_percent": newest["battery"] if recent else None,
        "gateway": gateway_names.get(newest["gateway"]) if newest and not conflict and not rejected_latest else None,
        "gateway_age_seconds": age if newest and not conflict and not rejected_latest else None,
        "decode_rejected_receipts": len(rejections),
        "identity_verified": False,
        "physical_sample_time_verified": False,
    }


def gateway_state(valid, total):
    """Classify gateway availability, not sensor health or coverage."""
    if type(valid) is not int or type(total) is not int or not 1 <= total <= 5 or not 0 <= valid <= total:
        raise ValueError("invalid gateway counts")
    return "gateways_unavailable" if valid == 0 else "ok" if valid == total else "partial"


def inventory_snapshot(pages, sensors, *, now):
    """Analyze captured pages at an explicit historical reference time.

    Sensor slots are supplied by position; no device addresses or network
    locations are returned. The caller must establish the capture's origin.
    """
    if type(now) is not int or not 0 <= now <= 253402300799:
        raise ValueError("as_of")
    if not isinstance(pages, list) or not 1 <= len(pages) <= 5:
        raise ValueError("pages")
    if not isinstance(sensors, list) or len(sensors) > 30:
        raise ValueError("sensors")
    mapped = {}
    for i, sensor in enumerate(sensors, 1):
        if (not isinstance(sensor, dict) or set(sensor) != {"mac", "outdoor"}
                or not _valid_mac(sensor["mac"]) or type(sensor["outdoor"]) is not bool):
            raise ValueError("sensor")
        mac = sensor["mac"].lower()
        if mac in mapped:
            raise ValueError("duplicate_sensor")
        mapped[mac] = ("Sensor " + str(i), sensor["outdoor"])

    groups = {}
    rejected_groups = {}
    gateways = {i: "Gateway " + str(i + 1) for i in range(len(pages))}
    valid_gateways = 0
    for gateway, data in enumerate(pages):
        if not _valid_relay_page(data, now):
            continue
        valid_gateways += 1
        macs = set()
        for item in data["devices"]:
            if not isinstance(item, dict) or len(item) != 1:
                continue
            mac = next(iter(item))
            if _valid_mac(mac):
                macs.add(mac.lower())
        accepted, rejected = _candidates(data, now, macs, gateway)
        for item in accepted:
            groups.setdefault(item["mac"], []).append(item)
        for item in rejected:
            rejected_groups.setdefault(item["mac"], []).append(item)

    entries = [_entry(room, outdoor, groups.get(mac, []), rejected_groups.get(mac, []), gateways, now)
               for mac, (room, outdoor) in mapped.items()]
    unknown = sorted(mac for mac in groups if mac not in mapped)
    for mac in unknown[:MAX_UNASSIGNED]:
        entries.append(_entry(None, False, groups[mac], rejected_groups.get(mac, []), gateways, now))
    return {
        "state": gateway_state(valid_gateways, len(pages)),
        "source": "shelly_local_ble_relay_snapshot",
        "as_of": now,
        "gateway_count": len(pages),
        "gateways_valid": valid_gateways,
        "decode_rejected_receipts": sum(len(items) for items in rejected_groups.values()),
        "assigned_count": len(mapped),
        "unassigned_count": len(unknown),
        "unassigned_truncated": len(unknown) > MAX_UNASSIGNED,
        "devices": entries,
        "discovery_scope": "captured_already_registered_relay_only",
        "physical_sample_time_verified": False,
    }


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read a private saved JoHome relay snapshot")
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.snapshot.is_symlink() or not stat.S_ISREG(args.snapshot.stat().st_mode):
            raise ValueError("input_type")
        with args.snapshot.open("rb") as stream:
            raw = stream.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            raise ValueError("input_size")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
        if not isinstance(data, dict) or set(data) != {"as_of", "pages", "sensors"}:
            raise ValueError("input_schema")
        result = inventory_snapshot(data["pages"], data["sensors"], now=data["as_of"])
    except (OSError, ValueError, RecursionError):
        print(json.dumps({"state": "input_unavailable", "devices": []}))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["gateways_valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
