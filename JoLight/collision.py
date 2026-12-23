from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable


@dataclass(frozen=True, slots=True)
class BeamHit:
    object_id: str
    object_name: str
    object_type: str
    point: tuple[float, float, float]
    distance_m: float
    fraction: float
    behavior: str = "obstacle"


def _rotate_xy(x: float, y: float, deg: float) -> tuple[float, float]:
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)
    return (x * ca - y * sa, x * sa + y * ca)


def _to_local(point: tuple[float, float, float], obj) -> tuple[float, float, float]:
    # Translate to object center, then undo Z rotation.
    dx = point[0] - float(obj.x)
    dy = point[1] - float(obj.y)
    lx, ly = _rotate_xy(dx, dy, -float(getattr(obj, 'rotation_deg', 0.0)))
    return (lx, ly, point[2] - float(obj.z))


def _segment_box_hit_fraction(p0, p1, obj, origin_ignore_m: float = 0.16) -> float | None:
    """Liang-Barsky/slab test against an oriented box (rotation around Z only).

    Returns segment fraction t in [0,1]. Objects containing the ray origin are ignored,
    which prevents a truss holding a fixture from falsely blocking that fixture itself.
    """
    a = _to_local(p0, obj)
    b = _to_local(p1, obj)
    w = max(0.02, float(obj.width)); d = max(0.02, float(obj.depth)); h = max(0.02, float(obj.height))
    mins = (-w/2.0, -d/2.0, 0.0)
    maxs = ( w/2.0,  d/2.0, h)

    # If the fixture starts in/on the object (e.g. mounted inside a truss volume), ignore it.
    eps = origin_ignore_m
    if (mins[0]-eps <= a[0] <= maxs[0]+eps and mins[1]-eps <= a[1] <= maxs[1]+eps and mins[2]-eps <= a[2] <= maxs[2]+eps):
        return None

    direction = (b[0]-a[0], b[1]-a[1], b[2]-a[2])
    tmin, tmax = 0.0, 1.0
    for i in range(3):
        if abs(direction[i]) < 1e-12:
            if a[i] < mins[i] or a[i] > maxs[i]:
                return None
            continue
        inv = 1.0 / direction[i]
        t1 = (mins[i] - a[i]) * inv
        t2 = (maxs[i] - a[i]) * inv
        if t1 > t2: t1, t2 = t2, t1
        tmin = max(tmin, t1); tmax = min(tmax, t2)
        if tmin > tmax:
            return None
    if tmin <= 1e-6 or tmin >= 0.999999:
        return None
    return tmin


def first_beam_hit(room, origin: tuple[float,float,float], target: tuple[float,float,float], *, ignore_ids: Iterable[str] = ()) -> BeamHit | None:
    ignored = {str(x) for x in ignore_ids}
    best: BeamHit | None = None
    length = math.dist(origin, target)
    if length <= 1e-8:
        return None
    for obj in room.objects.values():
        behavior=str(getattr(obj,'light_behavior','obstacle' if getattr(obj,'beam_blocking',True) else 'ignore')).lower()
        if str(obj.id) in ignored or not bool(getattr(obj, 'beam_blocking', True)) or behavior in ('ignore','target','target_surface','zielflaeche'):
            continue
        t = _segment_box_hit_fraction(origin, target, obj)
        if t is None:
            continue
        point = tuple(origin[i] + (target[i]-origin[i])*t for i in range(3))
        hit = BeamHit(str(obj.id), str(obj.name), str(obj.type), point, length*t, t, behavior)
        if best is None or hit.fraction < best.fraction:
            best = hit
    return best


def beam_visibility(room, origin, target) -> dict:
    hit = first_beam_hit(room, origin, target)
    return {
        'blocked': hit is not None,
        'hit_object_id': hit.object_id if hit else None,
        'hit_object_name': hit.object_name if hit else None,
        'hit_object_type': hit.object_type if hit else None,
        'hit_point': list(hit.point) if hit else None,
        'hit_distance_m': hit.distance_m if hit else None,
        'visible_fraction': hit.fraction if hit else 1.0,
    }
