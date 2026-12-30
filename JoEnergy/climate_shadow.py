#!/usr/bin/env python3
# SPDX-License-Identifier: EUPL-1.2
"""JoEnergy climate shadow-mode (simulation only).

Pure, side-effect-free temperature feedback model. NO serial/socket/MQTT
connection, NO control/actuator API, NO LG registers written.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from statistics import median
import math


@dataclass(frozen=True)
class Room:
    sensor_id: str
    room: str
    temperature_c: float
    target_c: float
    observed_at: datetime
    weight: float = 1.0


def _number(value, low, high):
    return type(value) in (float,int) and low <= value <= high and math.isfinite(value)


def _utc(value):
    if not isinstance(value,datetime) or value.utcoffset() is None:
        raise ValueError("Timezone-aware observation required")
    return value.astimezone(timezone.utc)



def shadow_recommendation(
    rooms: list[Room], *, now: datetime,
    previous_curve_shift_k: float = 0.0,
    last_adjustment_at: datetime | None = None,
    outdoor_c: float | None = None,
    lg_outdoor_c: float | None = None,
) -> dict:
    """Recommend *nothing but a number and explanation*, never a Modbus command."""
    result = {
        "mode": "SHADOW_ONLY", "control_enabled": False,
        "hypothetical_only": True, "hardware_access": False,
        "outdoor_comparison_available": False,
        "recommended_curve_shift_k": None,
        "change_k": 0.0, "valid_sensors": [],
        "rejected_sensors": [], "weighted_room_error_k": None,
        "reason": "",
    }
    if not _number(previous_curve_shift_k,-2,2):
        result["reason"] = "Current curve offset outside safe simulation range."
        return result
    result["recommended_curve_shift_k"] = round(previous_curve_shift_k,2)
    try:
        now = _utc(now)
    except (TypeError,ValueError,OverflowError):
        result["reason"] = "Observation time is unknown."
        return result
    if type(rooms) not in (list,tuple):
        result["reason"] = "Explicit room observations required."
        return result
    usable = []
    for sensor in rooms:
        try:
            age = (now - _utc(sensor.observed_at)).total_seconds()
            valid = (type(sensor) is Room and type(sensor.sensor_id) is str and sensor.sensor_id.strip()
                     and type(sensor.room) is str and sensor.room.strip()
                     and _number(sensor.temperature_c,-10,40) and -10 < sensor.temperature_c < 40
                     and _number(sensor.target_c,5,30) and _number(sensor.weight,0,3)
                     and sensor.weight>0 and -30 <= age <= 90 * 60)
        except (AttributeError,TypeError,ValueError,OverflowError):
            valid = False
        if valid:
            usable.append(sensor)
        else:
            identity=getattr(sensor,"sensor_id",None)
            result["rejected_sensors"].append(identity if type(identity) is str else None)
    if len(usable) < 2:
        result["reason"] = "Not enough independent current room sensors (minimum 2)."
        return result
    if len({x.sensor_id.strip().casefold() for x in usable}) != len(usable):
        result["reason"] = "Duplicate sensor ID; require independent sensors."
        return result
    if len({x.room.strip().casefold() for x in usable}) != len(usable):
        result["reason"] = "Duplicate room observation; require independent rooms."
        return result
    # Compare target-error offsets, NOT absolute room temperature (bedrooms
    # normally have a different target than living rooms).
    errors = [x.target_c - x.temperature_c for x in usable]
    mid = median(errors)
    filtered = [(s,e) for s,e in zip(usable,errors) if abs(e-mid)<=2.5]
    result["rejected_sensors"].extend(
        s.sensor_id for s,e in zip(usable,errors) if abs(e-mid)>2.5
    )
    result["valid_sensors"] = [s.sensor_id for s,e in filtered]
    if len(filtered) < 2:
        result["reason"] = "Room sensors disagree too strongly."
        return result
    if (outdoor_c is None) != (lg_outdoor_c is None):
        result["reason"] = "Outdoor comparison incomplete; no adjustment."
        return result
    if outdoor_c is not None and lg_outdoor_c is not None:
        if not (_number(outdoor_c,-35,50) and _number(lg_outdoor_c,-35,50)):
            result["reason"] = "Outdoor temperature outside believable range."
            return result
        result["outdoor_comparison_available"] = True
        if abs(outdoor_c - lg_outdoor_c) > 5:
            result["reason"] = "Outdoor sensors disagree by over 5 K; no adjustment."
            return result
    weighted_error = sum(e*s.weight for s,e in filtered) / sum(s.weight for s,e in filtered)
    result["weighted_room_error_k"] = round(weighted_error, 2)
    try:
        age_since_adjustment = (now-_utc(last_adjustment_at)).total_seconds()
    except (TypeError,ValueError,OverflowError):
        age_since_adjustment = -1
    if age_since_adjustment < 3600:
        result["reason"] = "Observation-only phase / at least one hour between suggested changes."
        return result
    # Treat roundoff at the decimal deadband edge as inside the band.
    deadband = 0.3 + 1e-12
    if weighted_error > deadband:
        wanted = min(2.0, previous_curve_shift_k + 0.5)
    elif weighted_error < -deadband:
        wanted = max(-2.0, previous_curve_shift_k - 0.5)
    else:
        wanted = previous_curve_shift_k
    result["change_k"] = round(wanted-previous_curve_shift_k, 2)
    result["recommended_curve_shift_k"] = round(wanted, 2)
    result["reason"] = ("Room error in deadband; keep LG curve" if result["change_k"]==0
                        else "Only a limited hypothetical LG curve offset; no output to LG")
    return result


if __name__ == "__main__":
    from json import dumps
    now = datetime.now(timezone.utc)
    # DEMO ONLY: never presented as measurements in JoEnergy.
    rooms = [Room("demo_living", "Wohnzimmer DEMO", 20.3, 21.0, now-timedelta(minutes=5), 2),
             Room("demo_bedroom", "Schlafzimmer DEMO", 18.2, 18.5, now-timedelta(minutes=5))]
    print(dumps(shadow_recommendation(rooms,now=now,previous_curve_shift_k=0,
                       last_adjustment_at=now-timedelta(hours=2), outdoor_c=12,lg_outdoor_c=11.5),
                ensure_ascii=False,indent=2,allow_nan=False))
