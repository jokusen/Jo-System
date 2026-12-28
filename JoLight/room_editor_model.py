"""Detached room-editor operations from JoLight's virtual venue; no live writes."""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict, dataclass, fields, replace
import json
import math
from pathlib import Path
import re
import sys

from .spatial import RoomModel, Zone, FixturePose, VenueObject
from .venue_objects import OBJECT_TEMPLATES, new_object
from .setup_model import _unique_pairs, _reject_constant
from .scan_import import load_scan, apply_scan


def _number(value, low=-100000, high=100000):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise ValueError("invalid room number")
    return float(value)


def _text(value):
    if (not isinstance(value, str) or not value or value.strip() != value
            or len(value) > 160 or not value.isprintable()):
        raise ValueError("invalid room text")
    return value


def _typed(cls, row):
    """Check fields before using the existing immutable geometry types."""
    if not isinstance(row, dict):
        raise ValueError("expected geometry object")
    schema = {f.name: f.type for f in fields(cls)}
    if set(row) - set(schema):
        raise ValueError("unknown geometry field")
    values = {}
    for key, value in row.items():
        kind = schema[key]
        if kind == "str":
            values[key] = _text(value)
        elif kind == "float":
            values[key] = _number(value)
        elif kind == "bool" and type(value) is bool:
            values[key] = value
        else:
            raise ValueError("wrong geometry field type")
    try:
        return cls(**values)
    except TypeError as exc:
        raise ValueError("incomplete geometry object") from exc


def _entries(raw, key, cls, identity):
    rows = raw.get(key, [])
    if not isinstance(rows, list) or len(rows) > 512:
        raise ValueError("invalid geometry rows")
    result = {}
    for row in rows:
        item = _typed(cls, row)
        name = getattr(item, identity)
        if name in result:
            raise ValueError("duplicate geometry identity")
        result[name] = item
    return result


def parse_room(raw):
    """Strict snapshot format compatible with RoomModel.load for known fields."""
    if not isinstance(raw, dict) or set(raw) - {"room", "zones", "fixtures", "objects"}:
        raise ValueError("expected detached room snapshot")
    room = raw.get("room")
    if not isinstance(room, dict) or set(room) != {"name", "width", "depth", "height"}:
        raise ValueError("invalid room dimensions")
    model = RoomModel(_text(room["name"]), *(_number(room[k], 1, 1000) for k in ("width", "depth", "height")),
                      _entries(raw, "zones", Zone, "name"),
                      _entries(raw, "fixtures", FixturePose, "name"),
                      _entries(raw, "objects", VenueObject, "id"))
    main = model.zones.get("room")
    if main is None or (main.x, main.y, main.width, main.depth) != (0, 0, model.width, model.depth):
        raise ValueError("explicit full-room main zone required")
    for zone in model.zones.values():
        if (zone.width <= 0 or zone.depth <= 0 or zone.x < 0 or zone.y < 0
                or zone.x + zone.width > model.width + 1e-8
                or zone.y + zone.depth > model.depth + 1e-8):
            raise ValueError("zone outside the room")
    for pose in model.fixtures.values():
        if (pose.target_zone not in model.zones or not 0 <= pose.x <= model.width
                or not 0 <= pose.y <= model.depth or not 0 <= pose.z <= model.height + 2
                or not 0 <= pose.pan_center <= 1 or not 0 <= pose.tilt_center <= 1
                or pose.pan_span_m <= 0 or pose.tilt_span_m <= 0 or pose.beam_radius_m < 0
                or not .1 <= pose.pan_gain <= 4 or not .1 <= pose.tilt_gain <= 4):
            raise ValueError("invalid fixture pose")
    names = set()
    for obj in model.objects.values():
        if (obj.name in names or not 0 <= obj.x <= model.width or not 0 <= obj.y <= model.depth
                or not 0 <= obj.z <= model.height + 3 or min(obj.width,obj.depth,obj.height) < .02
                or not re.fullmatch(r"#[0-9a-fA-F]{6}",obj.color)):
            raise ValueError("invalid room object")
        names.add(obj.name)
    return model


def _snapshot(room):
    return {"room": {k: getattr(room,k) for k in ("name","width","depth","height")},
            "zones": [asdict(x) for x in room.zones.values()],
            "fixtures": [asdict(x) for x in room.fixtures.values()],
            "objects": [asdict(x) for x in room.objects.values()]}


def _clamp_pose(room, p):
    return replace(p, x=max(0,min(room.width,p.x)), y=max(0,min(room.depth,p.y)),
                   z=max(0,min(room.height+2,p.z)))


def _clamp_object(room, o):
    return replace(o, x=max(0,min(room.width,o.x)), y=max(0,min(room.depth,o.y)),
                   z=max(0,min(room.height+3,o.z)))


def _snap(v, step):
    return v if step is None else round(v / _number(step,.001,100)) * step


@dataclass(frozen=True, slots=True)
class ScanPreview:
    format: str
    dimensions: tuple[float, float, float]
    objects: int
    original: str
    candidate: str


class RoomEditorModel:
    """Edit a detached geometric model with the original 40-step undo history."""

    def __init__(self, room: RoomModel):
        self._room = parse_room(_snapshot(room))
        self._undo = []
        self._redo = []

    @property
    def room(self):
        return deepcopy(self._room)

    def snapshot(self):
        return _snapshot(self._room)

    def _commit(self, candidate):
        valid = parse_room(_snapshot(candidate))
        if valid == self._room:
            return
        self._undo.append(self._room)
        del self._undo[:-40]
        self._redo.clear()
        self._room = valid

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(self._room)
        self._room = self._undo.pop()
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(self._room)
        self._room = self._redo.pop()
        return True

    def preview_scan(self, path, *, up_axis="Y", voxel=.4, adopt_room_size=False):
        """Adapt the original scan dialog to a detached, append-only preview."""
        if type(adopt_room_size) is not bool:
            raise ValueError("invalid room-size choice")
        scan = load_scan(str(path), up_axis=up_axis, voxel=voxel)
        if not scan.objects or len(scan.objects) > 512 - len(self._room.objects):
            raise ValueError("no scan objects or room object limit exceeded")
        before = self.snapshot()
        # The original importer removes objects by group when replacing a scan.
        # Detached snapshots have no generated-object flag; never infer deletion.
        raw = apply_scan(before, scan, replace_previous=False, adopt_room_size=False)
        raw.pop("scan_sources", None)
        names = {row["name"] for row in before["objects"]}
        allowed = {f.name for f in fields(VenueObject)}
        for index in range(len(before["objects"]), len(raw["objects"])):
            obj = {k:v for k,v in raw["objects"][index].items() if k in allowed}
            base = _text(obj["name"])
            name, n = base, 2
            while name in names:
                suffix = f" ({n})"
                name = base[:160-len(suffix)] + suffix
                n += 1
            obj["name"] = name
            names.add(name)
            raw["objects"][index] = obj
        if adopt_room_size:
            values = tuple(_number(max(minimum, value), 1, 1000)
                           for minimum,value in zip((1,1,2),(scan.width,scan.depth,scan.height)))
            raw["room"].update(zip(("width","depth","height"), values))
            for zone in raw["zones"]:
                if zone["name"] == "room":
                    zone.update(width=values[0], depth=values[1])
        if scan.format in ("obj", "ply"):
            # Voxel centers are at cell midpoints, not measured extrema.
            # Fit only generated columns at the edge, never existing objects.
            for obj in raw["objects"][len(before["objects"]):]:
                for axis, size, extent in (("x","width",scan.width),("y","depth",scan.depth)):
                    room_limit = raw["room"][size]
                    if extent <= room_limit:
                        limit = max(.02, extent)
                        obj[size] = min(obj[size],limit)
                        half = obj[size]/2
                        obj[axis] = max(half,min(limit-half,obj[axis]))
        # Do not silently clamp or move existing fixtures/zones on import.
        valid = parse_room(raw)
        return ScanPreview(scan.format,(scan.width,scan.depth,scan.height),len(scan.objects),
                           json.dumps(before,allow_nan=False),
                           json.dumps(_snapshot(valid),allow_nan=False))

    def import_scan(self, preview):
        if not isinstance(preview, ScanPreview) or preview.original != json.dumps(self.snapshot(),allow_nan=False):
            raise ValueError("scan preview is stale; preview again")
        self._commit(parse_room(json.loads(preview.candidate)))

    def resize(self, width, depth, height):
        r = self.room
        r.width,r.depth,r.height = (_number(x,1,1000) for x in (width,depth,height))
        zones = {}
        for name,z in r.zones.items():
            x=max(0,min(r.width-.1,z.x))
            y=max(0,min(r.depth-.1,z.y))
            zones[name]=replace(z,x=x,y=y,width=max(.1,min(z.width,r.width-x)),
                                depth=max(.1,min(z.depth,r.depth-y)))
        zones["room"]=replace(zones["room"],x=0,y=0,width=r.width,depth=r.depth)
        r.zones=zones
        r.fixtures={name:_clamp_pose(r,p) for name,p in r.fixtures.items()}
        r.objects={oid:_clamp_object(r,o) for oid,o in r.objects.items()}
        self._commit(r)

    def edit_geometry(self, kind, identity, **changes):
        """Apply one validated inspector edit; preserve identities and other fields."""
        r = self.room
        options = {
            "fixture": (r.fixtures, {"x","y","z","beam_radius_m","target_zone"}),
            "object": (r.objects, {"name","group","x","y","z","width","depth","height",
                                   "rotation_deg","light_behavior"}),
            "zone": (r.zones, {"label","x","y","width","depth"}),
        }
        if kind not in options:
            raise ValueError("unknown geometry kind")
        rows, allowed = options[kind]
        if identity not in rows or set(changes)-allowed:
            raise ValueError("unknown geometry identity or property")
        if kind == "zone" and identity == "room" and set(changes)-{"label"}:
            raise ValueError("main zone dimensions follow the room")
        current = rows[identity]
        if "rotation_deg" in changes:
            changes["rotation_deg"] = _number(changes["rotation_deg"]) % 360
        if "light_behavior" in changes:
            behavior = changes["light_behavior"]
            if behavior != current.light_behavior:
                if behavior not in ("target","ignore","obstacle"):
                    raise ValueError("unknown light behavior")
                changes["beam_blocking"] = behavior != "ignore"
        rows[identity] = replace(current, **changes)
        self._commit(r)

    def room_wizard(self, width, depth, height, stage_depth, dance_margin, *, distribute=False):
        """Original stage/dancefloor layout with an atomic detached edit."""
        width,depth,height = (_number(x,2,1000) for x in (width,depth,height))
        stage = max(.5,min(depth*.45,_number(stage_depth,0,1000)))
        margin = max(.25,min(width*.42,_number(dance_margin,0,1000)))
        if type(distribute) is not bool:
            raise ValueError("invalid distribution choice")
        staged = RoomEditorModel(self.room)
        staged.resize(width,depth,height)
        r = staged.room
        r.zones["stage"] = Zone("stage","Bühne / DJ",max(.25,width*.08),.15,
                               max(.5,width*.84),stage)
        dance_y = min(depth-.6,stage+.45)
        r.zones["dancefloor"] = Zone("dancefloor","Tanzfläche",margin,dance_y,
                                    max(.5,width-2*margin),max(.5,depth-dance_y-.35))
        staged._commit(r)
        if distribute:
            staged.auto_arrange(list(r.fixtures))
        self._commit(staged.room)

    def add_zone(self):
        r=self.room
        i=1
        while f"zone{i}" in r.zones:
            i+=1
        name=f"zone{i}"
        r.zones[name]=Zone(name,f"Zone {i}",r.width*.25,r.depth*.25,r.width*.5,r.depth*.5)
        self._commit(r)
        return name

    def delete_zone(self,name):
        r=self.room
        if name=="room" or name not in r.zones:
            raise ValueError("unknown or protected main zone")
        del r.zones[name]
        r.fixtures={k:replace(p,target_zone="room") if p.target_zone==name else p
                    for k,p in r.fixtures.items()}
        self._commit(r)

    def _new_object(self,r,key):
        if key not in OBJECT_TEMPLATES:
            raise ValueError("unknown object template")
        raw=new_object(key,set(r.objects),{x.name for x in r.objects.values()},r.width,r.depth)
        if key in ("stage","truss","dj_booth"):
            raw["y"]=min(r.depth*.16,1.0)
        if key=="truss":
            raw["z"]=min(max(2.2,r.height-.55),r.height)
        raw["light_behavior"]="obstacle" if raw["beam_blocking"] else "ignore"
        return VenueObject(**raw)

    def add_object_type(self,key):
        r=self.room
        obj=_clamp_object(r,self._new_object(r,key))
        r.objects[obj.id]=obj
        self._commit(r)
        return obj.id

    def duplicate_object(self,oid,step=.25):
        r=self.room
        if oid not in r.objects:
            raise ValueError("unknown object")
        source=r.objects[oid]
        base=self._new_object(r,source.type if source.type in OBJECT_TEMPLATES else "box")
        # Preserve *all* geometry and optical behavior instead of resetting group
        # and beam blocking when copying a customized object.
        obj=replace(source,id=base.id,name=base.name,
                    x=_snap(source.x+.35,step),y=_snap(source.y+.35,step))
        r.objects[obj.id]=_clamp_object(r,obj)
        self._commit(r)
        return obj.id

    def delete_object(self,oid):
        r=self.room
        if oid not in r.objects:
            raise ValueError("unknown object")
        del r.objects[oid]
        self._commit(r)

    def object_to_floor(self,oid):
        r=self.room
        if oid not in r.objects:
            raise ValueError("unknown object")
        r.objects[oid]=replace(r.objects[oid],z=0)
        self._commit(r)

    def rotate_object_90(self,oid):
        r=self.room
        if oid not in r.objects:
            raise ValueError("unknown object")
        obj=r.objects[oid]
        r.objects[oid]=replace(obj,rotation_deg=(obj.rotation_deg+90)%360)
        self._commit(r)

    def moved_room(self, kind, identity, x, y, step=.25):
        """Return a detached position preview; keep height and optical fields."""
        r = self.room
        x, y = _snap(_number(x), step), _snap(_number(y), step)
        if kind == "fixture" and identity in r.fixtures:
            r.fixtures[identity] = _clamp_pose(r, replace(r.fixtures[identity], x=x, y=y))
        elif kind == "object" and identity in r.objects:
            r.objects[identity] = _clamp_object(r, replace(r.objects[identity], x=x, y=y))
        else:
            raise ValueError("unknown movable item")
        return r

    def move_entity(self, kind, identity, x, y, step=.25):
        self._commit(self.moved_room(kind, identity, x, y, step))

    def center_fixture(self,name,zone_name,step=.25):
        r=self.room
        if name not in r.fixtures or zone_name not in r.zones:
            raise ValueError("unknown fixture or zone")
        z=r.zones[zone_name]
        r.fixtures[name]=_clamp_pose(r,replace(r.fixtures[name],target_zone=zone_name,
                                              x=_snap(z.center[0],step),y=_snap(z.center[1],step)))
        self._commit(r)

    def auto_arrange(self,names):
        r=self.room
        if (not isinstance(names,(list,tuple)) or any(not isinstance(n,str) or n not in r.fixtures for n in names)
                or len(set(names))!=len(names)):
            raise ValueError("unknown or duplicate fixture selection")
        movable=[name for name in names if r.fixtures[name].kind!="haze"]
        if not movable:
            return []
        margin=min(1.,r.width*.12)
        y=min(.6,r.depth*.12)
        z=min(r.height-.3,2.6)
        for i,name in enumerate(movable):
            frac=(i+1)/(len(movable)+1)
            p=r.fixtures[name]
            r.fixtures[name]=replace(p,x=margin+(r.width-2*margin)*frac,y=y,z=z)
        self._commit(r)
        return movable


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("room",type=Path)
    parser.add_argument("--resize",nargs=3,type=float,metavar=("WIDTH","DEPTH","HEIGHT"))
    parser.add_argument("--add-object",choices=tuple(OBJECT_TEMPLATES),action="append",default=[])
    parser.add_argument("--arrange",nargs="+",help="Explicit virtual fixture names")
    args=parser.parse_args(argv)
    try:
        with args.room.open("rb") as f:
            data=f.read(1024*1024+1)
        if len(data)>1024*1024 or len(args.add_object)>512:
            raise ValueError("room input too large")
        raw=json.loads(data,object_pairs_hook=_unique_pairs,parse_constant=_reject_constant)
        editor=RoomEditorModel(parse_room(raw))
        if args.resize:
            editor.resize(*args.resize)
        for key in args.add_object:
            editor.add_object_type(key)
        if args.arrange is not None:
            editor.auto_arrange(args.arrange)
        print(json.dumps(editor.snapshot(),ensure_ascii=False,indent=2,allow_nan=False))
        return 0
    except (OSError,ValueError,UnicodeError,RecursionError):
        print("Invalid or unavailable detached room snapshot.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
