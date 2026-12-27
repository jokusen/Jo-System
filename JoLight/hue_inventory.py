"""JoLight Hue v1 inventory and cached-state diagnostics, for saved replies only.

No network, credential handling, pairing, writes, or restore operations.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
from typing import Any, Iterable

from .ambient_analysis import HueLight

MAX_BYTES = 1024 * 1024
MAX_ITEMS = 512


@dataclass(frozen=True, slots=True)
class HueRoom:
    group_id: str
    name: str
    group_type: str
    light_ids: tuple[str, ...] = ()


def _mapping(value: Any) -> dict:
    if not isinstance(value, dict) or len(value) > MAX_ITEMS:
        raise ValueError("Invalid Hue object")
    return value


def _id(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,9}|0", value):
        raise ValueError("Invalid Hue ID")
    return value


def _label(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 256:
        raise ValueError("Invalid Hue metadata")
    return value


def parse_lights(raw: Any) -> list[HueLight]:
    """Parse copied GET /lights; never infer reachability from its absence."""
    lights = []
    for light_id, item in _mapping(raw).items():
        _id(light_id)
        value = _mapping(item)
        state = _mapping(value.get("state"))
        if type(state.get("reachable")) is not bool:
            raise ValueError("Reachability not reported as boolean")
        light_type = _label(value.get("type", ""))
        lights.append(HueLight(
            light_id=light_id, name=_label(value.get("name", "")) or f"Hue {light_id}",
            reachable=state["reachable"], light_type=light_type,
            model_id=_label(value.get("modelid", "")),
            manufacturer=_label(value.get("manufacturername", "")),
            supports_color=("hue" in state or "xy" in state or light_type.casefold() in {"color light", "extended color light"}),
            supports_temperature=("ct" in state or "temperature" in light_type.lower()),
        ))
    return sorted(lights, key=lambda item: (item.name.lower(), item.light_id))


def parse_rooms(raw: Any) -> list[HueRoom]:
    """Parse copied GET /groups, excluding aggregate light groups."""
    rooms = []
    for group_id, item in _mapping(raw).items():
        _id(group_id)
        value = _mapping(item)
        group_type = _label(value.get("type", ""))
        if group_type.casefold() not in {"room", "zone"}:
            continue
        members = value.get("lights")
        if not isinstance(members, list) or len(members) > MAX_ITEMS:
            raise ValueError("Invalid room membership")
        light_ids = tuple(_id(member) for member in members)
        if len(set(light_ids)) != len(light_ids):
            raise ValueError("Duplicate room member")
        rooms.append(HueRoom(group_id, _label(value.get("name", "")) or f"Room {group_id}",
                             group_type, light_ids))
    return sorted(rooms, key=lambda item: (item.name.casefold(), item.group_id))


def preferred_room(rooms: Iterable[HueRoom], room_id: str = "", room_name: str = "") -> HueRoom | None:
    """Resolve an explicit ID or unique label; no fallback from a missing explicit selection."""
    candidates = list(rooms)
    if room_id:
        matches = [room for room in candidates if room.group_id == _id(room_id)]
    elif room_name:
        label = _label(room_name).strip().casefold()
        matches = [room for room in candidates if room.name.strip().casefold() == label]
    else:
        matches = candidates
    return matches[0] if len(matches) == 1 else None


def summarize_hue_snapshot(snapshot: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Summarize reported states, not actual lamp output or restore success."""
    states = []
    for key, value in _mapping(snapshot).items():
        _id(key)
        state = _mapping(value)
        if "on" in state and type(state["on"]) is not bool:
            raise ValueError("Invalid cached on state")
        if "bri" in state and (type(state["bri"]) is not int or not 0 <= state["bri"] <= 254):
            raise ValueError("Invalid cached brightness")
        states.append(state)
    on_states = [state for state in states if state.get("on") is True]
    off = sum(state.get("on") is False for state in states)
    brightness = [round(state["bri"] * 100.0 / 254.0, 1)
                  for state in on_states if "bri" in state]
    return {
        "lights": len(states),
        "lights_on": len(on_states),
        "lights_off": off,
        "lights_unknown": len(states) - len(on_states) - off,
        "on_brightness_known": len(brightness),
        "on_brightness_percent_min": min(brightness) if brightness else None,
        "on_brightness_percent_max": max(brightness) if brightness else None,
    }


def inventory_report(raw: Any) -> dict[str, Any]:
    data = _mapping(raw)
    if not {"lights", "groups"} <= data.keys() or data.keys() - {"lights", "groups", "room_id", "room_name"}:
        raise ValueError("Invalid inventory fields")
    lights = parse_lights(data["lights"])
    rooms = parse_rooms(data["groups"])
    room = preferred_room(rooms, _label(data.get("room_id", "")), _label(data.get("room_name", "")))
    by_id = {light.light_id: light for light in lights}
    selected = [by_id[key] for key in room.light_ids if key in by_id] if room else []
    snapshot = {key: value["state"] for key, value in data["lights"].items()}
    report = summarize_hue_snapshot(snapshot)
    return {
        "schema": "jolight-hue-inventory-v1",
        **report,
        "reachable": sum(light.reachable for light in lights),
        "reported_color_support": sum(light.supports_color for light in lights),
        "reported_temperature_support": sum(light.supports_temperature for light in lights),
        "rooms": len(rooms),
        "room_resolved": room is not None,
        "selected_reported_lights": len(selected) if room else None,
        "selected_missing_lights": len(room.light_ids) - len(selected) if room else None,
        "selected_reachable_lights": sum(light.reachable for light in selected) if room else None,
        "physical_measurement_verified": False,
        "live_bridge_verified": False,
        "hardware_control": False,
    }


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("Invalid JSON constant")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="Local private JSON with saved lights and groups replies")
    args = parser.parse_args(argv)
    try:
        if not args.snapshot.is_file():
            raise ValueError("Not a regular file")
        with args.snapshot.open("rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Snapshot too large")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_constant)
        print(json.dumps(inventory_report(data), allow_nan=False, sort_keys=True))
    except (OSError, ValueError, RecursionError):
        print("Invalid or unavailable Hue inventory snapshot", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
