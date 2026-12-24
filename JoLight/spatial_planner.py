from __future__ import annotations

from dataclasses import replace
import math

from .models import ShowIntent
from .spatial import RoomModel, SpatialFixture
from .avoidance import find_clear_target


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(v)))


class SpatialPlanner:
    """Translate semantic position names into fixture-specific normalized pan/tilt targets.

    This intentionally sits *above* fixture DMX mappings. A show asks for a spatial pattern
    (for example ``slow_fan`` or ``cross_sweep``); the planner chooses a point in a room zone;
    the fixture profile only translates the resulting normalized pan/tilt into DMX.

    The current inverse calibration is virtual and linear. It is deliberately replaceable by a
    measured calibration model later without changing scenes, teacher rules or show recipes.
    """

    def __init__(self, room: RoomModel):
        self.room = room

    def _zone(self, patch: SpatialFixture):
        pose = self.room.fixtures.get(patch.name)
        if pose is None:
            return None, None
        zone = self.room.zones.get(pose.target_zone) or self.room.zones.get("room")
        return pose, zone

    def _target_zone(self, intent: ShowIntent, assigned_zone):
        pattern = (intent.position or "static").lower()
        if pattern == "stage":
            return self.room.zones.get("stage") or assigned_zone
        if pattern == "room_wash":
            return self.room.zones.get("room") or assigned_zone
        return assigned_zone

    @staticmethod
    def _side_sign(side: str) -> float:
        side = (side or "center").lower()
        if side == "left":
            return -1.0
        if side == "right":
            return 1.0
        return 0.0

    def semantic_target(self, intent: ShowIntent, patch: SpatialFixture, phase: float) -> tuple[float, float] | None:
        pose, zone = self._zone(patch)
        if pose is None or zone is None:
            return None

        zone = self._target_zone(intent, zone)
        cx, cy = zone.center
        side = self._side_sign(patch.side)
        pattern = (intent.position or "static").lower()
        amount = _clamp(intent.movement, 0.0, 1.0)

        # Keep a small safety margin to avoid riding exact room/zone edges.
        xmargin = min(0.25, zone.width * 0.08)
        ymargin = min(0.25, zone.depth * 0.08)
        xmin, xmax = zone.x + xmargin, zone.x + zone.width - xmargin
        ymin, ymax = zone.y + ymargin, zone.y + zone.depth - ymargin

        if pattern in ("static", "dancefloor_center", "zone_center"):
            x, y = cx, cy
        elif pattern == "stage":
            x, y = cx, cy
        elif pattern == "room_wash":
            rz = zone
            rcx, rcy = rz.center
            # Broad, very slow room coverage; left/right fixtures bias to their own half.
            x = rcx + side * rz.width * 0.16 + math.sin(phase * 0.45 + side * 0.7) * rz.width * 0.08 * amount
            y = rcy + math.sin(phase * 0.31 + 0.8) * rz.depth * 0.10 * amount
        elif pattern == "fan_out":
            # A mostly static fan whose width grows with movement amount.
            x = cx + side * zone.width * (0.18 + 0.18 * amount)
            y = cy + zone.depth * 0.08
        elif pattern == "cross":
            # Left fixture points right, right points left. Center fixtures stay centered.
            x = cx - side * zone.width * (0.20 + 0.15 * amount)
            y = cy
        elif pattern == "cross_sweep":
            # Crossing beam with a slow sweep around the opposite half.
            base = -side * zone.width * (0.18 + 0.12 * amount)
            sweep = math.sin(phase * 0.78 + (1.2 if side > 0 else 0.0)) * zone.width * 0.16 * amount
            x = cx + base + sweep
            y = cy + math.sin(phase * 0.47 + 0.5) * zone.depth * 0.12 * amount
        elif pattern == "orbit_slow":
            # Useful as a generic future recipe: an ellipse inside the assigned zone.
            x = cx + math.sin(phase * 0.55 + side * 0.6) * zone.width * 0.30 * amount
            y = cy + math.cos(phase * 0.43 + side * 0.6) * zone.depth * 0.24 * amount
        else:  # slow_fan and unknown patterns deliberately fall back to the safest moving look.
            base = side * zone.width * (0.14 + 0.10 * amount)
            sweep = math.sin(phase * 0.52 + side * 0.55) * zone.width * 0.13 * amount
            x = cx + base + sweep
            y = cy + math.sin(phase * 0.33 + (0.9 if side > 0 else 0.2)) * zone.depth * 0.10 * amount

        return (_clamp(x, xmin, xmax), _clamp(y, ymin, ymax))

    def normalized_target(self, patch: SpatialFixture, point: tuple[float, float]) -> tuple[float, float] | None:
        pose, zone = self._zone(patch)
        if pose is None or zone is None:
            return None
        cx, cy = zone.center
        # pan_span_m / tilt_span_m are the linear room calibration.  The separate
        # gains control how much of the mechanically available movement JoLight uses
        # during shows without corrupting the room geometry itself.
        pan = pose.pan_center + ((point[0] - cx) / max(0.001, pose.pan_span_m)) * max(0.1, pose.pan_gain)
        tilt = pose.tilt_center + ((point[1] - cy) / max(0.001, pose.tilt_span_m)) * max(0.1, pose.tilt_gain)
        return (_clamp(pan, 0.04, 0.96), _clamp(tilt, 0.04, 0.96))

    def apply(self, intent: ShowIntent, patch: SpatialFixture, phase: float) -> ShowIntent:
        point = self.semantic_target(intent, patch, phase)
        if point is None:
            return intent
        original=point
        pose,zone=self._zone(patch)
        zone=self._target_zone(intent, zone)
        hit=None; avoided=False
        if pose is not None and zone is not None and pose.kind in ("moving_spot","moving_wash"):
            point,hit,avoided=find_clear_target(self.room,(pose.x,pose.y,pose.z),point,zone,max_radius=min(1.6,max(zone.width,zone.depth)*.38))
        norm = self.normalized_target(patch, point)
        if norm is None:
            return intent
        return replace(intent, target_pan=norm[0], target_tilt=norm[1], target_xy=point,
                       target_original_xy=original, obstacle_avoided=avoided, obstacle_name=hit.object_name if hit else "")
