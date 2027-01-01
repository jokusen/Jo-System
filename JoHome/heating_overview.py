"""Read-only heating panel from existing JoEnergy and local/cloud Shelly reports.

The original room-target and LG register overview now accepts explicit private
slot mappings. No live queries, device configuration or actuator interface.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import stat

from JoEnergy.heating_snapshot import evaluate, reference, timestamp, unique_pairs, invalid_constant
from JoHome.shelly_inventory import MAX_AGE_SECONDS, gateway_state
from JoHome.shelly_cloud_status import CLOUD_STATUS_MAX_AGE_SECONDS


def _numeric(value, lo=-1e9, hi=1e9):
    # Bound before float conversion; very large integers must not overflow.
    if type(value) not in (int, float) or not lo <= value <= hi:
        return None
    return float(value) if math.isfinite(value) else None


def _label(value, limit=95):
    return value[:limit] if isinstance(value, str) else ""


def _registers(data):
    output = []
    for r in data["registers"]:
        value = r["value"]
        display = _label(value, 65) if isinstance(value, str) else value if type(value) is bool else _numeric(value)
        output.append({
            "unit": r["unit"], "fc": r["fc"], "address0":r["address0"],
            "reference": reference(r["fc"], r["address0"]),
            "label": _label(r["label"]), "value": display, "units": _label(r["units"], 16),
            "fresh": r["fresh"], "age_seconds": r["age_seconds"],
            "observed_at": r["observed_at"], "quality": r["quality"],
            "raw": r["raw"], "source": _label(r["source"]),
        })
    return output


def _lg_value(rows, fc, address0, heating_unit, *, text=False):
    found = [r for r in rows if r["unit"] == heating_unit and r["fc"] == fc and r["address0"] == address0 and r["fresh"]]
    if len(found) != 1:
        return None
    value = found[0]["value"]
    return value if (isinstance(value, str) if text else type(value) in (int,float)) else None


def _slot(value, maximum):
    if not isinstance(value, str) or not re.fullmatch(r"Sensor [1-9][0-9]?", value):
        raise ValueError("invalid sensor slot")
    if int(value.split()[1]) > maximum:
        raise ValueError("invalid sensor slot")
    return value


def _index_report(report, source, now):
    if report is None:
        return {}, None, "missing", None
    if not isinstance(report, dict):
        raise ValueError("invalid climate report")
    local = source == "local"
    expected = {"shelly_local_ble_relay", "shelly_local_ble_relay_snapshot"} if local else {"shelly_cloud_copy"}
    if report.get("source") not in expected:
        raise ValueError("wrong climate source")
    at = _numeric(report.get("as_of"), 0, 253402300799)
    if at is None or at > now:
        raise ValueError("future or invalid climate reference")
    rows = report.get("devices" if local else "readings")
    if not isinstance(rows, list) or len(rows) > (50 if local else 4):
        raise ValueError("invalid climate rows")
    state = report.get("state")
    allowed = {"ok", "partial", "gateways_unavailable"} if local else {"ok"}
    if state not in allowed:
        raise ValueError("invalid climate state")
    if local and ("gateway_count" in report or "gateways_valid" in report):
        actual = gateway_state(report.get("gateways_valid"), report.get("gateway_count"))
        # Historical saved inventories used ok for any nonzero valid count.
        if (state == "ok" and actual == "partial"
                and report["source"] == "shelly_local_ble_relay_snapshot"):
            state = actual
        elif state != actual:
            raise ValueError("contradictory gateway state")
    index = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid climate row")
        if local:
            if row.get("assigned") is not True:
                continue
            slot = _slot(row.get("room"), 30)
        else:
            slot = _slot(row.get("sensor"), 4)
        if slot in index:
            raise ValueError("duplicate climate slot")
        index[slot] = row
    if state == "gateways_unavailable":
        index = {}
    return index, now-at, state, at


def _sample(index, elapsed, slot, target, *, local, reference_at):
    row = index.get(slot) if slot is not None else None
    result = {"temperature_c":None, "difference_k":None, "reported_age_seconds":None,
              "status":"not_mapped" if slot is None else "missing",
              "physical_sample_time_verified":False}
    if row is None:
        return result
    expected_status = "status" if local else "status_quality"
    status = row.get(expected_status)
    valid = status == "recent" if local else (status == "recent_unverified" and
             row.get("online") is True and row.get("status_recent") is True)
    age_key = "gateway_age_seconds" if local else "cloud_status_age_seconds"
    age = _numeric(row.get(age_key), 0, 253402300799)
    if not local and age is not None:
        try:
            actual_age = reference_at - timestamp(row.get("cloud_status_updated_at")).timestamp()
        except (ValueError,TypeError,OverflowError,OSError):
            actual_age = None
        if actual_age is None or actual_age < 0 or abs(actual_age-age) > 0.0011:
            age = None
        else:
            age = actual_age
    if age is not None:
        age += elapsed
        result["reported_age_seconds"] = round(age, 3)
    if not valid:
        result["status"] = "unavailable"
        return result
    if age is None or age > (MAX_AGE_SECONDS if local else CLOUD_STATUS_MAX_AGE_SECONDS):
        result["status"] = "stale_or_unknown"
        return result
    current = _numeric(row.get("temperature_c"), -40 if target is None else -30, 65 if target is None else 55)
    if current is None:
        result["status"] = "invalid_value"
        return result
    result.update(temperature_c=current, difference_k=round(target-current, 2) if target is not None else None,
                  status="recent_unverified")
    return result


def _rooms(targets, local, cloud, outdoor):
    if not isinstance(targets, list) or len(targets)>30:
        raise ValueError("invalid room list")
    result = []
    labels, local_slots, cloud_slots = set(), set(), set()
    for entry in targets:
        if not isinstance(entry, dict) or set(entry) != {"name","target_c","local_slot","cloud_slot"}:
            raise ValueError("invalid room mapping")
        label = entry["name"]
        if not isinstance(label,str) or not label.strip() or len(label)>95 or label.strip().casefold() in labels:
            raise ValueError("duplicate or invalid room label")
        labels.add(label.strip().casefold())
        target = _numeric(entry["target_c"], 0, 50)
        if entry["target_c"] is not None and target is None:
            raise ValueError("invalid target")
        slots = []
        for field, already_used, maximum in (("local_slot",local_slots,30),("cloud_slot",cloud_slots,4)):
            key = entry[field]
            if key is not None:
                key = _slot(key,maximum)
                if key in already_used:
                    raise ValueError("sensor assigned twice")
                already_used.add(key)
            slots.append(key)
        local_row = _sample(local[0],local[1],slots[0],target,local=True,reference_at=local[3])
        cloud_row = _sample(cloud[0],cloud[1],slots[1],target,local=False,reference_at=cloud[3])
        lv,cv = local_row["temperature_c"],cloud_row["temperature_c"]
        result.append({"name":label.strip(), "target_c":target, "local":local_row, "cloud":cloud_row,
                       "local_minus_cloud_k":round(lv-cv,2) if lv is not None and cv is not None else None,
                       "local_minus_lg_outdoor_k":round(lv-outdoor,2) if target is None and lv is not None and outdoor is not None else None,
                       "cloud_minus_lg_outdoor_k":round(cv-outdoor,2) if target is None and cv is not None and outdoor is not None else None,
                       "synchronized_samples_verified":False})
    return result


def _room_coverage(rooms):
    """Point-in-time coverage of explicitly configured room slots, not gateways."""
    counts = dict(total=len(rooms), local_mapped=0, cloud_mapped=0,
                  local_recent=0, cloud_recent=0, both_recent=0,
                  local_only=0, cloud_only=0, neither=0)
    for row in rooms:
        local, cloud = row["local"], row["cloud"]
        counts["local_mapped"] += local["status"] != "not_mapped"
        counts["cloud_mapped"] += cloud["status"] != "not_mapped"
        lv, cv = local["temperature_c"] is not None, cloud["temperature_c"] is not None
        counts["local_recent"] += lv
        counts["cloud_recent"] += cv
        counts["both_recent" if lv and cv else "local_only" if lv else
               "cloud_only" if cv else "neither"] += 1
    return counts


def heating_panel(data):
    """Combine the existing register decoder and explicit supplied reader reports.

    All ages are rebased onto the chosen reference; room mappings are supplied by
    the caller and do not establish device identity or calibration.
    """
    required = {"as_of","registers","heating_unit","meter_unit","rooms","local","cloud"}
    if not isinstance(data, dict) or set(data) != required:
        raise ValueError("invalid input")
    now = timestamp(data["as_of"]).timestamp()
    if not 0 <= now <= 253402300799:
        raise ValueError("invalid reference")
    heating = evaluate(data["registers"],data["as_of"],heating_unit=data["heating_unit"],meter_unit=data["meter_unit"])
    registers = _registers(heating)
    unit = data["heating_unit"]
    local = _index_report(data["local"],"local",now)
    cloud = _index_report(data["cloud"],"cloud",now)
    lg = {"mode":_lg_value(registers,3,0,unit,text=True),
          "heating_target_c":_lg_value(registers,3,2,unit),
          "current_curve_shift_k":_lg_value(registers,3,4,unit),
          "flow_c":_lg_value(registers,4,3,unit),
          "return_c":_lg_value(registers,4,2,unit),
          "outdoor_c":_lg_value(registers,4,12,unit)}
    rooms = _rooms(data["rooms"],local,cloud,lg["outdoor_c"])
    return {
        "mode":"READ_ONLY_SHADOW", "as_of":heating["as_of"],
        "control_enabled":False, "device_identity_verified":False,
        "physical_sample_time_verified":False,
        "room_source":{"local":local[2],"cloud":cloud[2]},
        "lg":lg, "rooms":rooms, "room_coverage":_room_coverage(rooms),
        "register_count":len(registers), "registers":registers,
        "recommended_curve":{"status":"observe_only","recommended_shift_k":None,
            "reason":"Empfangs- und Anbieterzeiten sind keine Sensor-Abtastzeiten; "
                     "Vergleichswerte belegen weder Kalibrierung noch Heizbedarf."},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    args = parser.parse_args()
    try:
        if args.snapshot.is_symlink() or not stat.S_ISREG(args.snapshot.stat().st_mode):
            raise ValueError("regular input file required")
        with args.snapshot.open("rb") as stream:
            raw=stream.read(5*1024*1024+1)
        if len(raw)>5*1024*1024:
            raise ValueError("input too large")
        data=json.loads(raw,object_pairs_hook=unique_pairs,parse_constant=invalid_constant)
        print(json.dumps(heating_panel(data),ensure_ascii=False,allow_nan=False,indent=2))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError) as exc:
        parser.exit(2,f"Snapshot nicht ausgewertet: {exc}\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
