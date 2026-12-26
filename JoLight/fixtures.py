from __future__ import annotations
from dataclasses import dataclass
from typing import Dict, Iterable
import json
import os
import hashlib

from .models import ShowIntent
from .generic_profiles import load_generic_profiles


def _u8(x: float | int) -> int:
    return max(0, min(255, int(round(x))))


def _scale(x: float, lo: int = 0, hi: int = 255) -> int:
    x = max(0.0, min(1.0, float(x)))
    return _u8(lo + x * (hi - lo))


def _scale16(x: float) -> tuple[int, int]:
    """Normalized 0..1 position to coarse/fine DMX bytes."""
    x = max(0.0, min(1.0, float(x)))
    v = max(0, min(65535, int(round(x * 65535.0))))
    return (v >> 8) & 0xFF, v & 0xFF


def _nearest_spot_color(rgb: tuple[int, int, int]) -> int:
    presets = [
        ((255, 255, 255), 4), ((255, 0, 0), 14), ((255, 255, 0), 24),
        ((0, 0, 255), 34), ((0, 255, 0), 44), ((255, 120, 0), 54),
        ((255, 0, 180), 64), ((0, 255, 255), 74),
    ]
    r, g, b = rgb
    return min(presets, key=lambda p: (p[0][0]-r)**2 + (p[0][1]-g)**2 + (p[0][2]-b)**2)[1]


def _nearest_superfly_color(rgb: tuple[int, int, int]) -> int:
    # Mid-points of the manufacturer 5ch colour ranges.
    presets = [
        ((0, 0, 0), 2), ((255, 0, 0), 13), ((0, 255, 0), 28),
        ((0, 0, 255), 43), ((255, 255, 255), 58),
        ((255, 255, 0), 73), ((255, 0, 255), 88), ((255, 255, 255), 103),
        ((0, 255, 255), 118), ((180, 255, 180), 133), ((180, 180, 255), 148),
        ((255, 180, 180), 163), ((255, 220, 150), 178), ((180, 255, 220), 193),
        ((255, 255, 255), 208),
    ]
    r, g, b = rgb
    return min(presets, key=lambda p: (p[0][0]-r)**2 + (p[0][1]-g)**2 + (p[0][2]-b)**2)[1]


@dataclass(frozen=True, slots=True)
class FixturePatch:
    name: str
    profile: str
    address: int
    enabled: bool = True
    invert_pan: bool = False
    invert_tilt: bool = False
    side: str = "center"
    zone: str = "main"
    roles: tuple[str, ...] = ("partylicht",)
    universe: int = 1
    home_pan: float = 0.5
    home_tilt: float = 0.5
    device_instance_id: str | None = None

    @property
    def stable_instance_id(self) -> str:
        if self.device_instance_id and self.device_instance_id.strip():
            return self.device_instance_id.strip()
        seed = f"legacy-fixture:{self.profile}:{self.name}".encode("utf-8")
        return "legacy-" + hashlib.sha256(seed).hexdigest()[:24]


class FixtureProfile:
    key: str = "base"
    name: str = "Base"
    channels: int = 0
    capabilities: frozenset[str] = frozenset()
    # Physical motion ranges let Vision Lab choose camera probes by real angle
    # instead of using misleading fixed percentages.
    pan_degrees: float = 360.0
    tilt_degrees: float = 180.0

    def render(self, intent: ShowIntent, t: float, phase: float, patch: FixturePatch) -> list[int]:
        raise NotImplementedError


class SpotOne11(FixtureProfile):
    key = "spotone_11"
    name = "PURElight MUVY SpotOne 11ch"
    channels = 11
    capabilities = frozenset({"dimmer", "position.pan", "position.tilt", "color.wheel", "gobo", "strobe"})
    pan_degrees = 540.0
    tilt_degrees = 230.0

    def render(self, intent, t, phase, patch):
        import math
        amp = 0.05 + 0.24 * intent.movement
        if intent.target_pan is not None and intent.target_tilt is not None:
            pan, tilt = intent.target_pan, intent.target_tilt
        elif intent.position == "static":
            pan, tilt = 0.50, 0.52
        elif intent.position == "room_wash":
            pan, tilt = (0.43 if patch.side == "left" else 0.57), 0.36
        elif intent.position == "cross_sweep":
            pan = 0.5 + amp * math.sin(phase + (3.14159 if patch.side == "right" else 0.0))
            tilt = 0.52 + amp * 0.33 * math.sin(phase * 0.61 + 0.4)
        else:  # legacy fallback if no room/spatial planner is configured
            pan = 0.5 + amp * math.sin(phase + (0.8 if patch.side == "right" else 0.0))
            tilt = 0.52 + (amp * 0.42) * math.sin(phase * 0.55 + (1.6 if patch.side == "right" else 0.3))
        if patch.invert_pan: pan = 1.0 - pan
        if patch.invert_tilt: tilt = 1.0 - tilt
        color = _nearest_spot_color(intent.primary if patch.side != "right" else intent.secondary)
        strobe = _scale(intent.strobe, 10, 100) if intent.strobe > 0.04 else 0
        dimmer = _scale(intent.intensity)
        # The user's tested 11ch mode: 1 Pan, 2 Pan Fine, 3 Tilt, 4 Tilt Fine.
        # Move Run remains semantic speed; 0 = fast and 255 = slow on this profile.
        move_speed = _scale(1.0 - intent.movement_speed)
        gobo = 0 if intent.accent < 0.55 else 20
        # Auto/Sound and Reset are hard-disabled in generated scenes.
        pan_c, pan_f = _scale16(pan); tilt_c, tilt_f = _scale16(tilt)
        return [pan_c, pan_f, tilt_c, tilt_f, color, gobo, strobe, dimmer, move_speed, 0, 0]


class WashQ14(FixtureProfile):
    key = "washq_14"
    name = "PURElight MUVY WashQ 14ch"
    channels = 14
    capabilities = frozenset({"dimmer", "position.pan", "position.tilt", "color.rgbw", "strobe"})
    pan_degrees = 540.0
    tilt_degrees = 180.0

    def render(self, intent, t, phase, patch):
        import math
        amp = 0.04 + 0.20 * intent.movement
        if intent.target_pan is not None and intent.target_tilt is not None:
            pan, tilt = intent.target_pan, intent.target_tilt
        elif intent.position == "static":
            pan, tilt = 0.5, 0.5
        elif intent.position == "room_wash":
            pan, tilt = (0.38 if patch.side == "left" else 0.62), 0.34
        else:
            pan = 0.5 + amp * math.sin(phase * 0.80 + (2.0 if patch.side == "right" else 0.0))
            tilt = 0.55 + amp * 0.42 * math.sin(phase * 0.58 + (1.2 if patch.side == "right" else 0.2))
        if patch.invert_pan: pan = 1.0 - pan
        if patch.invert_tilt: tilt = 1.0 - tilt
        # Manufacturer table: ch5 regulates pan/tilt speed. Keep it conservative.
        xy_speed = _scale(intent.movement_speed)
        if intent.strobe > 0.04:
            dim_strobe = _scale(intent.strobe, 135, 185)
        else:
            # Manufacturer 14ch table: 8..134 = master dimmer.
            dim_strobe = _scale(intent.intensity, 8, 134)
        rgb = intent.primary if patch.side != "right" else intent.secondary
        r, g, b = [_u8(v) for v in rgb]
        white = _scale(max(0.0, 0.32 - intent.saturation * 0.25) * intent.intensity)
        pan_c, pan_f = _scale16(pan); tilt_c, tilt_f = _scale16(tilt)
        return [pan_c, pan_f, tilt_c, tilt_f, xy_speed, dim_strobe,
                r, g, b, white, 0, 0, 0, 0]


class CrownFX22(FixtureProfile):
    key = "crownfx_22"
    name = "Stairville Crown FX 22ch"
    channels = 22
    capabilities = frozenset({"color.rgbuv.zones", "color.rgb.cob", "strobe.zones", "strobe.ring"})

    def render(self, intent, t, phase, patch):
        # Manual 22ch: 3 x (RGBUV + zone strobe), RGB COB + COB strobe,
        # strobe ring, auto program, program speed/sound. Auto channels stay zero.
        a, b = intent.primary, intent.secondary
        colors = [a, b, a if patch.side != "right" else b]
        out: list[int] = []
        lit = intent.intensity > 0.0
        zone_strobe = _scale(intent.strobe, 6, 90) if lit and intent.strobe > 0.05 else 0
        for c in colors:
            r, g, bl = c
            uv = _scale(max(0.0, intent.accent - 0.60) * 0.45 * intent.intensity)
            out.extend([_u8(r * intent.intensity), _u8(g * intent.intensity),
                        _u8(bl * intent.intensity), uv, zone_strobe])
        c = b if patch.side != "right" else a
        out.extend([_u8(c[0] * intent.intensity), _u8(c[1] * intent.intensity),
                    _u8(c[2] * intent.intensity)])
        out.append(zone_strobe)  # COB strobe ch19
        out.append(15 if lit and intent.accent > 0.82 else 0)  # ring steady pulse ch20; 6..20 = on
        out.extend([0, 0])  # ch21/22 auto/sound hard-disabled
        return out


class SuperflyXS5(FixtureProfile):
    key = "superfly_5"
    name = "Cameo Superfly XS 5ch"
    channels = 5
    capabilities = frozenset({"dimmer", "color.wheel", "strobe", "rotation", "strobe.program"})

    def render(self, intent, t, phase, patch):
        dimmer = _scale(intent.intensity)
        color = _nearest_superfly_color(intent.primary if patch.side != "right" else intent.secondary)
        strobe = _scale(intent.strobe, 6, 75) if intent.strobe > 0.05 else 0
        rotation = _scale(intent.movement_speed, 128, 185) if intent.movement > 0.08 else 0
        # Manual: ch5 180..255 = strobe LEDs ON. Couple it only to the rarer
        # explicit strobe request, not to every ordinary beat accent.
        strobe_program = 180 if intent.strobe > 0.05 else 0
        return [dimmer, color, strobe, rotation, strobe_program]


class Hz200(FixtureProfile):
    key = "hz200_2"
    name = "Stairville Hz-200 2ch"
    channels = 2
    capabilities = frozenset({"haze", "fan"})

    def render(self, intent, t, phase, patch):
        haze = _scale(intent.haze)
        fan = 0 if haze == 0 else _scale(0.35 + 0.65 * intent.haze)
        return [haze, fan]


PROFILES: Dict[str, FixtureProfile] = {
    cls.key: cls() for cls in (SpotOne11, WashQ14, CrownFX22, SuperflyXS5, Hz200)
}


def load_profile_library(config_dir: str) -> None:
    """Load user/device JSON profiles into the global registry.

    Straightforward fixtures can therefore be added without editing Python source.
    """
    generic_dir = os.path.join(config_dir, "device_profiles")
    PROFILES.update(load_generic_profiles(generic_dir))


def load_patch(path: str) -> list[FixturePatch]:
    config_dir = os.path.dirname(path)
    load_profile_library(config_dir)
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    patches: list[FixturePatch] = []
    for item in raw.get("fixtures", []):
        roles = item.get("roles", ["partylicht"])
        if isinstance(roles, str):
            roles = [roles]
        patches.append(FixturePatch(
            name=str(item["name"]), profile=str(item["profile"]), address=int(item["address"]),
            enabled=bool(item.get("enabled", True)), invert_pan=bool(item.get("invert_pan", False)),
            invert_tilt=bool(item.get("invert_tilt", False)), side=str(item.get("side", "center")),
            zone=str(item.get("zone", "main")), roles=tuple(str(r).lower() for r in roles),
            universe=int(item.get("universe", 1)), home_pan=float(item.get("home_pan", 0.5)), home_tilt=float(item.get("home_tilt", 0.5)),
            device_instance_id=(str(item["device_instance_id"]) if item.get("device_instance_id") else None),
        ))
    validate_patch(patches)
    return patches


def validate_patch(patches: Iterable[FixturePatch], *, profiles=None) -> None:
    profiles = PROFILES if profiles is None else profiles
    used: dict[tuple[int, int], str] = {}
    for p in patches:
        if not p.enabled:
            continue
        if p.profile not in profiles:
            raise ValueError(f"Unbekanntes Fixture-Profil: {p.profile}")
        profile = profiles[p.profile]
        if not 1 <= p.address <= 512:
            raise ValueError(f"Ungültige DMX-Adresse für {p.name}: {p.address}")
        end = p.address + profile.channels - 1
        if end > 512:
            raise ValueError(f"{p.name} reicht über Kanal 512 hinaus ({p.address}-{end})")
        for ch in range(p.address, end + 1):
            key = (p.universe, ch)
            if key in used:
                raise ValueError(f"DMX-Überlappung U{p.universe} Kanal {ch}: {used[key]} / {p.name}")
            used[key] = p.name
