"""Offline adaptation of JoLight's SetupDocument; never writes active configuration."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import sys

from .file_identity import bind_regular_file, is_regular, unchanged_regular_file
from .fixtures import (FixturePatch, SpotOne11, WashQ14, CrownFX22, SuperflyXS5,
                       Hz200, validate_patch)

DEFAULT_ROLES = ('partylicht', 'effektlicht', 'raumlicht', 'tischlicht',
                 'gebaeudelicht', 'buehnenlicht', 'akzentlicht', 'atmosphaere', 'arbeitslicht')
ROLE_LABELS = {
    'partylicht': 'Partylicht', 'effektlicht': 'Effektlicht', 'raumlicht': 'Raumlicht',
    'tischlicht': 'Tischlicht', 'gebaeudelicht': 'Gebäudelicht', 'buehnenlicht': 'Bühnenlicht',
    'akzentlicht': 'Akzentlicht', 'atmosphaere': 'Atmosphäre / Hazer', 'arbeitslicht': 'Arbeitslicht',
}


def role_label(role: str) -> str:
    return ROLE_LABELS.get(role.lower(), role)


def profile_kind(profile) -> str:
    caps = set(profile.capabilities)
    if 'haze' in caps:
        return 'haze'
    if 'position.pan' in caps or 'position.tilt' in caps:
        return 'moving_spot' if 'gobo' in caps or 'color.wheel' in caps else 'moving_wash'
    if any(c.startswith('color') for c in caps):
        return 'effect'
    return 'fixture'


def _label(value):
    if (not isinstance(value, str) or not value or value != value.strip()
            or len(value) > 160 or not value.isprintable()):
        raise ValueError("invalid name or label")
    return value


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("invalid integer")
    return value


def _number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise ValueError("invalid number")
    return float(value)


def _bool(value):
    if type(value) is not bool:
        raise ValueError("invalid boolean")
    return value


def _rows(raw, key):
    if not isinstance(raw, dict):
        raise ValueError("expected document object")
    rows = raw.get(key, [])
    if not isinstance(rows, list) or len(rows) > 512 or any(not isinstance(x, dict) for x in rows):
        raise ValueError("invalid document rows")
    return rows


class SetupDocument:
    """Detached patch/pose planning with the bundled profiles, never an installer."""

    def __init__(self, patch_raw: dict, room_raw: dict):
        self._profiles = {cls.key: cls() for cls in (SpotOne11, WashQ14, CrownFX22, SuperflyXS5, Hz200)}
        if not isinstance(patch_raw, dict) or "fixtures" not in patch_raw:
            raise ValueError("missing patch fixtures")
        self._fixtures = deepcopy(_rows(patch_raw, "fixtures"))
        self._poses = {}
        for row in _rows(room_raw, "fixtures"):
            name = _label(row.get("name"))
            if name in self._poses:
                raise ValueError("duplicate room fixture")
            self._poses[name] = self._pose(row)
        names = [_label(z.get("name")) for z in _rows(room_raw, "zones")]
        if len(set(names)) != len(names):
            raise ValueError("duplicate zone")
        self._zones = tuple(names or ["room"])
        self.validate()

    @staticmethod
    def _pose(row):
        if not isinstance(row, dict):
            raise ValueError("invalid pose")
        result = {k: _label(row.get(k, default)) for k, default in
                  (("name", None), ("kind", "fixture"), ("target_zone", "room"))}
        for key in ("x", "y", "z"):
            result[key] = _number(row.get(key, 0 if key == "z" else None), -10000, 10000)
        for key, default, low, high in (
            ("pan_center", .5, 0, 1), ("tilt_center", .5, 0, 1),
            ("pan_span_m", 8, .001, 10000), ("tilt_span_m", 7, .001, 10000),
            ("beam_radius_m", .3, 0, 10000), ("pan_gain", 1, .1, 4), ("tilt_gain", 1, .1, 4),
        ):
            result[key] = _number(row.get(key, default), low, high)
        return result

    @property
    def zones(self):
        return list(self._zones)

    def profile_rows(self):
        return [{'key': key, 'name': p.name, 'channels': p.channels,
                 'capabilities': sorted(p.capabilities), 'kind': profile_kind(p)}
                for key, p in sorted(self._profiles.items(), key=lambda kv: kv[1].name.lower())]

    def _patches(self, rows):
        patches = []
        names = set()
        identities = set()
        for item in rows:
            name = _label(item.get('name'))
            if name in names:
                raise ValueError("duplicate fixture name")
            names.add(name)
            pk = _label(item.get('profile'))
            if pk not in self._profiles:
                raise ValueError("unknown bundled profile")
            roles = item.get('roles', ['partylicht'])
            roles = [roles] if isinstance(roles, str) else roles
            if not isinstance(roles, list) or not roles or len(roles) > 32:
                raise ValueError("invalid roles")
            instance = item.get("device_instance_id")
            if instance is not None and (not isinstance(instance, str) or not instance.strip()
                                         or len(instance) > 160 or not instance.isprintable()):
                raise ValueError("invalid device instance")
            p = FixturePatch(
                name=name, profile=pk, address=_integer(item.get('address'), 1, 512),
                enabled=_bool(item.get('enabled', True)),
                invert_pan=_bool(item.get('invert_pan', False)),
                invert_tilt=_bool(item.get('invert_tilt', False)),
                side=_label(item.get('side', 'center')), zone=_label(item.get('zone', 'main')),
                roles=tuple(_label(r).lower() for r in roles),
                universe=_integer(item.get('universe', 1), 1, 1),
                home_pan=_number(item.get('home_pan', .5), 0, 1),
                home_tilt=_number(item.get('home_tilt', .5), 0, 1),
                device_instance_id=instance,
            )
            # One detached plan must not bind distinct fixtures to the same
            # learning/evidence identity, even when one is currently disabled.
            if p.stable_instance_id in identities:
                raise ValueError("duplicate fixture instance identity")
            identities.add(p.stable_instance_id)
            if p.address + self._profiles[pk].channels - 1 > 512:
                raise ValueError("fixture exceeds channel 512")
            patches.append(p)
        validate_patch(patches, profiles=self._profiles)
        return patches

    def validate(self):
        self._patches(self._fixtures)

    def validated_patches(self):
        """Return detached immutable fixture records for offline renderers."""
        return tuple(self._patches(self._fixtures))

    def next_free_address(self, profile_key, universe=1, ignore_name=None):
        _integer(universe, 1, 1)
        if profile_key not in self._profiles:
            raise ValueError("unknown bundled profile")
        if ignore_name is not None and not any(p['name'] == ignore_name for p in self._fixtures):
            raise ValueError("unknown ignored fixture")
        channels = self._profiles[profile_key].channels
        used = []
        for p in self._patches(self._fixtures):
            if not p.enabled or p.universe != universe or p.name == ignore_name:
                continue
            used.append((p.address, p.address + self._profiles[p.profile].channels - 1))
        for start in range(1, 514 - channels):
            end = start + channels - 1
            if all(end < a or start > b for a, b in used):
                return start
        raise ValueError("no free DMX range in this universe")

    def upsert_fixture(self, item, old_name=None, pose=None):
        """Apply a validated edit in memory, leaving old state intact on failure."""
        if not isinstance(item, dict):
            raise ValueError("invalid fixture")
        name = _label(item.get('name'))
        rows = deepcopy(self._fixtures)
        poses = deepcopy(self._poses)
        if old_name is None:
            if name in poses:
                raise ValueError("existing pose requires explicit reconciliation")
            rows.append(deepcopy(item))
        else:
            matches = [i for i, row in enumerate(rows) if row['name'] == old_name]
            if len(matches) != 1:
                raise ValueError("unknown old fixture")
            if name != old_name and name in poses:
                raise ValueError("rename conflicts with existing pose")
            rows[matches[0]] = deepcopy(item)
            if name != old_name and old_name in poses:
                poses[name] = poses.pop(old_name)
                poses[name]['name'] = name
        if pose is not None:
            parsed_pose = self._pose(pose)
            if parsed_pose['name'] != name:
                raise ValueError("pose name differs from fixture")
            poses[name] = parsed_pose
        if len(rows) > 512:
            raise ValueError("too many fixtures")
        self._patches(rows)
        self._fixtures, self._poses = rows, poses

    def report(self):
        fixtures = []
        for p in self._patches(self._fixtures):
            profile = self._profiles[p.profile]
            fixtures.append({"name": p.name, "profile": p.profile, "address": p.address,
                             "end_address": p.address + profile.channels - 1, "enabled": p.enabled,
                             "universe": p.universe, "roles": list(p.roles),
                             "side": p.side, "zone": p.zone,
                             "home_pan": p.home_pan, "home_tilt": p.home_tilt,
                             "invert_pan": p.invert_pan, "invert_tilt": p.invert_tilt,
                             "role_labels": [role_label(r) for r in p.roles],
                             "kind": profile_kind(profile), "pose": deepcopy(self._poses.get(p.name))})
        names = {p["name"] for p in fixtures}
        return {"schema": "jolight-setup-preview/v1", "physical_setup_verified": False,
                "configuration_written": False, "fixtures": fixtures,
                "profiles": self.profile_rows(), "zones": self.zones,
                "missing_poses": [p["name"] for p in fixtures if p["pose"] is None],
                "unmatched_poses": sorted(set(self._poses) - names),
                "unknown_target_zones": sorted(name for name, pose in self._poses.items()
                                               if pose["target_zone"] not in self._zones)}


def select_virtual_setup(setup):
    """Validate a detached virtual setup for Music Lab and Virtual Venue."""
    from .simulator import example_setup
    from .room_editor_model import parse_room
    from .fixtures import PROFILES
    if setup is None:
        patch, room = example_setup()
        scope = "fictional_reference"
    else:
        if not isinstance(setup, dict) or set(setup) != {"patch", "room"}:
            raise ValueError("expected detached patch and room")
        document = SetupDocument(setup["patch"], setup["room"])
        patch = document.validated_patches()
        room = parse_room(setup["room"])
        scope = "local_copy"
    active = [p for p in patch if p.enabled]
    lights = [p for p in active if not ({"haze", "fan"} & set(PROFILES[p.profile].capabilities))]
    moving = [p for p in lights if {"position.pan", "position.tilt"} &
              set(PROFILES[p.profile].capabilities)]
    if not lights:
        raise ValueError("no enabled light fixtures")
    if any(p.name not in room.fixtures for p in moving):
        raise ValueError("enabled moving fixture missing room pose")
    # Hazer/fan is manual-only. Do not include those fixtures in virtual renders.
    return lights, room, scope, dict(lights=len(lights), moving=len(moving),
                                     manual_excluded=len(active)-len(lights),
                                     disabled=len(patch)-len(active))


def load_setup_copy(path):
    """Read one explicitly specified regular setup snapshot, never active defaults."""
    path = Path(path)
    before = path.lstat()
    limit = 1024*1024
    if not is_regular(before) or not 0 < before.st_size <= limit:
        raise ValueError("regular bounded setup copy required")
    with path.open("rb") as stream:
        opened=bind_regular_file(path,before,stream)
        data = stream.read(limit+1)
        if len(data) > limit or not unchanged_regular_file(path,before,stream,opened):
            raise ValueError("setup copy changed during read")
    raw = json.loads(data, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
    if not isinstance(raw,dict):
        raise ValueError("explicit setup object required")
    select_virtual_setup(raw)
    return raw


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("invalid JSON number")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    args = parser.parse_args(argv)
    try:
        # Explicit trusted local file only; no implicit setup discovery.
        with args.snapshot.open('rb') as f:
            data = f.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError("snapshot too large")
        raw = json.loads(data, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
        if not isinstance(raw, dict) or set(raw) - {'patch', 'room', 'suggest_profile'} or not {'patch', 'room'} <= set(raw):
            raise ValueError("expected patch and room")
        document = SetupDocument(raw['patch'], raw['room'])
        result = document.report()
        if 'suggest_profile' in raw:
            result['next_free_address'] = document.next_free_address(_label(raw['suggest_profile']))
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    except (OSError, ValueError, UnicodeError, RecursionError):
        print("Invalid or unavailable setup preview input.", file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
