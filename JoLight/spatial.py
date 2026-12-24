from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
from typing import Iterable, Protocol

from .collision import first_beam_hit


@dataclass(frozen=True, slots=True)
class Zone:
    name: str
    label: str
    x: float
    y: float
    width: float
    depth: float

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.width / 2.0, self.y + self.depth / 2.0)

    def contains(self, x: float, y: float, margin: float = 0.0) -> bool:
        return (self.x - margin <= x <= self.x + self.width + margin and
                self.y - margin <= y <= self.y + self.depth + margin)


@dataclass(frozen=True, slots=True)
class FixturePose:
    name: str
    kind: str
    x: float
    y: float
    z: float
    target_zone: str
    pan_center: float = 0.5
    tilt_center: float = 0.5
    pan_span_m: float = 8.0
    tilt_span_m: float = 7.0
    beam_radius_m: float = 0.3
    pan_gain: float = 1.0
    tilt_gain: float = 1.0


@dataclass(frozen=True, slots=True)
class VenueObject:
    id: str
    name: str
    type: str
    x: float
    y: float
    z: float
    width: float
    depth: float
    height: float
    rotation_deg: float = 0.0
    color: str = "#77777f"
    group: str = "Sonstiges"
    beam_blocking: bool = True
    light_behavior: str = "obstacle"


@dataclass(slots=True)
class RoomModel:
    name: str
    width: float
    depth: float
    height: float
    zones: dict[str, Zone]
    fixtures: dict[str, FixturePose]
    objects: dict[str, VenueObject] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str) -> "RoomModel":
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        rr = raw.get("room", {})
        zones = {}
        for item in raw.get("zones", []):
            z = Zone(str(item["name"]), str(item.get("label", item["name"])),
                     float(item["x"]), float(item["y"]), float(item["width"]), float(item["depth"]))
            zones[z.name] = z
        fixtures = {}
        for item in raw.get("fixtures", []):
            p = FixturePose(
                name=str(item["name"]), kind=str(item.get("kind", "fixture")),
                x=float(item["x"]), y=float(item["y"]), z=float(item.get("z", 0.0)),
                target_zone=str(item.get("target_zone", "room")),
                pan_center=float(item.get("pan_center", 0.5)), tilt_center=float(item.get("tilt_center", 0.5)),
                pan_span_m=float(item.get("pan_span_m", 8.0)), tilt_span_m=float(item.get("tilt_span_m", 7.0)),
                beam_radius_m=float(item.get("beam_radius_m", 0.3)),
                pan_gain=float(item.get("pan_gain", 1.0)), tilt_gain=float(item.get("tilt_gain", 1.0)),
            )
            fixtures[p.name] = p
        objects = {}
        for i, item in enumerate(raw.get("objects", []), 1):
            obj = VenueObject(
                id=str(item.get("id", f"obj{i}")), name=str(item.get("name", item.get("type", f"Objekt {i}"))),
                type=str(item.get("type", "box")), x=float(item.get("x", 0.0)), y=float(item.get("y", 0.0)),
                z=float(item.get("z", 0.0)), width=max(.02, float(item.get("width", 1.0))),
                depth=max(.02, float(item.get("depth", 1.0))), height=max(.02, float(item.get("height", 1.0))),
                rotation_deg=float(item.get("rotation_deg", 0.0)), color=str(item.get("color", "#77777f")),
                group=str(item.get("group", "Sonstiges")), beam_blocking=bool(item.get("beam_blocking", True)),
                light_behavior=str(item.get("light_behavior", "obstacle" if item.get("beam_blocking", True) else "ignore")),
            )
            objects[obj.id] = obj
        return cls(str(rr.get("name", "Room")), float(rr.get("width", 8.0)),
                   float(rr.get("depth", 6.0)), float(rr.get("height", 3.0)), zones, fixtures, objects)

    @classmethod
    def from_root(cls, root: str) -> "RoomModel":
        return cls.load(os.path.join(root, "config", "room.json"))

    def room_contains(self, x: float, y: float, margin: float = 0.0) -> bool:
        return -margin <= x <= self.width + margin and -margin <= y <= self.depth + margin



class NamedFixture(Protocol):
    @property
    def name(self) -> str: ...


class SpatialFixture(NamedFixture, Protocol):
    @property
    def side(self) -> str: ...


@dataclass(frozen=True, slots=True)
class FixtureRef:
    name: str
    side: str = "center"


def target_point(room: RoomModel, patch: NamedFixture, state: dict) -> tuple[float,float,float] | None:
    pose = room.fixtures.get(patch.name)
    if pose is None or "pan" not in state or "tilt" not in state:
        return None
    zone = room.zones.get(pose.target_zone) or room.zones.get("room")
    cx, cy = zone.center if zone else (room.width/2.0, room.depth/2.0)
    # Virtual calibration model: normalized pan/tilt deviations become meter offsets around a semantic target zone.
    # These spans are replaceable by real calibration later without changing show logic.
    # Inverse of SpatialPlanner.normalized_target(), including show-range gain.
    x = cx + (float(state["pan"]) - pose.pan_center) * pose.pan_span_m / max(0.1, pose.pan_gain)
    y = cy + (float(state["tilt"]) - pose.tilt_center) * pose.tilt_span_m / max(0.1, pose.tilt_gain)
    return (x, y, 0.0)


def distance2(a: tuple[float,float,float], b: tuple[float,float,float]) -> float:
    return math.hypot(a[0]-b[0], a[1]-b[1])


def spatial_metrics(room: RoomModel, patch: NamedFixture, states: Iterable[dict], fps: float) -> dict:
    pose = room.fixtures.get(patch.name)
    if pose is None:
        return {}
    points = [target_point(room, patch, st) for st in states]
    points = [p for p in points if p is not None]
    if not points:
        return {"spatial_kind": pose.kind, "target_zone": pose.target_zone}
    zone = room.zones.get(pose.target_zone) or room.zones.get("room")
    in_zone = sum(1 for p in points if zone and zone.contains(p[0],p[1]))
    in_room = sum(1 for p in points if room.room_contains(p[0],p[1]))
    steps=[distance2(a,b)*fps for a,b in zip(points,points[1:])]
    # Acceleration is evaluated after a short ~170 ms moving-average window. Without this,
    # normal 8-bit DMX quantisation appears as alternating stop/jump steps and produces
    # unrealistically huge accelerations that a real moving-head motor would mechanically smooth.
    win=max(3,int(round(fps*0.17)))
    smooth=[]
    # Partial windows have different effective timestamps and create fake
    # acceleration at startup. Compare only equally spaced full windows.
    for i in range(win-1,len(points)):
        chunk=points[i-win+1:i+1]
        smooth.append((sum(p[0] for p in chunk)/win,sum(p[1] for p in chunk)/win,0.0))
    smooth_speeds=[distance2(a,b)*fps for a,b in zip(smooth,smooth[1:])]
    accels=[abs(b-a)*fps for a,b in zip(smooth_speeds,smooth_speeds[1:])]
    path_length=sum(distance2(a,b) for a,b in zip(points,points[1:]))
    # 0.5m cells provide a simple footprint/coverage estimate, independent of GUI resolution.
    cells={(int(p[0]/.5), int(p[1]/.5)) for p in points if room.room_contains(p[0],p[1])}
    blocked=0; hit_names={}
    for pnt in points:
        hit=first_beam_hit(room,(pose.x,pose.y,pose.z),pnt)
        if hit:
            blocked += 1; hit_names[hit.object_name]=hit_names.get(hit.object_name,0)+1
    return {
        "spatial_kind": pose.kind,
        "target_zone": pose.target_zone,
        "target_zone_hit_pct": 100.0*in_zone/max(1,len(points)),
        "room_hit_pct": 100.0*in_room/max(1,len(points)),
        "room_escape_pct": 100.0*(len(points)-in_room)/max(1,len(points)),
        "target_speed_mean_m_s": sum(steps)/max(1,len(steps)),
        "target_speed_max_m_s": max(steps) if steps else 0.0,
        "target_accel_mean_m_s2": sum(accels)/max(1,len(accels)),
        "target_accel_max_m_s2": max(accels) if accels else 0.0,
        "target_accel_sample_count": len(accels),
        "target_path_length_m": path_length,
        "coverage_cells_0_5m": len(cells),
        "beam_blocked_pct": 100.0*blocked/max(1,len(points)),
        "beam_hit_objects": sorted(hit_names, key=hit_names.get, reverse=True),
        "target_bounds": [min(p[0] for p in points), max(p[0] for p in points),
                          min(p[1] for p in points), max(p[1] for p in points)],
    }


