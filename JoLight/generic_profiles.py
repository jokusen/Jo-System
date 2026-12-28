from __future__ import annotations
from dataclasses import dataclass, field
import json
import os
from typing import Iterable

from .models import ShowIntent


def _u8(x: float | int) -> int:
    return max(0, min(255, int(round(x))))


def _scale(x: float, lo: int = 0, hi: int = 255) -> int:
    x = max(0.0, min(1.0, float(x)))
    return _u8(lo + x * (hi - lo))


def _nearest_choice(rgb: tuple[int,int,int], choices: list[dict], fallback: int = 0) -> int:
    usable=[c for c in choices if isinstance(c.get('rgb'),list) and len(c['rgb'])>=3]
    if not usable:return fallback
    r,g,b=rgb
    c=min(usable,key=lambda x:(x['rgb'][0]-r)**2+(x['rgb'][1]-g)**2+(x['rgb'][2]-b)**2)
    return int((int(c.get('min',0))+int(c.get('max',c.get('min',0))))//2)


@dataclass(frozen=True, slots=True)
class GenericChannel:
    number: int
    kind: str
    name: str = ''
    minimum: int = 0
    maximum: int = 255
    safe_value: int = 0
    params: dict = field(default_factory=dict)


class GenericFixtureProfile:
    """Data-driven fixture profile used by JoLight's device library.

    Unknown or maintenance functions are deliberately rendered at their safe value. This
    lets imported fixtures participate conservatively before every exotic feature is mapped.
    """
    def __init__(self, key: str, name: str, channels: int, capabilities: Iterable[str], mapping: list[GenericChannel],
                 manufacturer: str = '', model: str = '', mode: str = '', fixture_type: str = 'Fixture',
                 source: dict | None = None, warnings: list[str] | None = None, metadata: dict | None = None):
        self.key = key; self.name = name; self.channels = int(channels)
        self.capabilities = frozenset(capabilities); self.mapping = tuple(mapping)
        self.manufacturer=manufacturer; self.model=model; self.mode=mode; self.fixture_type=fixture_type
        self.source=source or {}; self.warnings=warnings or []; self.metadata=metadata or {}
        self.pan_degrees=float(self.metadata.get('pan_degrees',360.0) or 360.0)
        self.tilt_degrees=float(self.metadata.get('tilt_degrees',180.0) or 180.0)

    def render(self, intent: ShowIntent, t: float, phase: float, patch) -> list[int]:
        import math
        out = [0] * self.channels
        rgb = intent.primary if patch.side != 'right' else intent.secondary
        amp = 0.05 + 0.22 * intent.movement
        if intent.target_pan is not None and intent.target_tilt is not None:
            pan,tilt=intent.target_pan,intent.target_tilt
        elif (intent.position or '').lower() == 'static':
            pan,tilt=0.5,0.5
        else:
            pan = 0.5 + amp * math.sin(phase)
            tilt = 0.55 + amp * 0.45 * math.sin(phase * 0.71 + 0.7)
        if patch.invert_pan: pan = 1.0 - pan
        if patch.invert_tilt: tilt = 1.0 - tilt
        # If the fixture has a separate master dimmer, RGB(W/A) channels carry
        # the requested colour at full chroma and the master applies intensity.
        # Multiplying both would square the intensity (e.g. 50% -> ~25%).
        has_master = any(c.kind.lower() in {'dimmer','dimmer_strobe'} for c in self.mapping)
        color_level = 1.0 if has_master else intent.intensity
        pan16=max(0,min(65535,int(round(max(0.0,min(1.0,pan))*65535.0))))
        tilt16=max(0,min(65535,int(round(max(0.0,min(1.0,tilt))*65535.0))))
        for ch in self.mapping:
            if not 1 <= ch.number <= self.channels: continue
            kind = ch.kind.lower(); val = ch.safe_value; par=ch.params or {}
            if kind == 'dimmer': val = _scale(intent.intensity, ch.minimum, ch.maximum)
            elif kind == 'red': val = _u8(rgb[0] * color_level)
            elif kind == 'green': val = _u8(rgb[1] * color_level)
            elif kind == 'blue': val = _u8(rgb[2] * color_level)
            elif kind == 'white': val = _scale(max(0.0, 0.30 - intent.saturation * 0.22) * color_level)
            elif kind == 'amber': val = _scale((rgb[0]/255.0) * max(0.0, 1-rgb[2]/255.0) * color_level)
            elif kind == 'uv': val = _scale(max(0.0,intent.accent-0.6)*0.35*color_level)
            elif kind == 'pan': val = (pan16 >> 8) & 0xFF if ch.minimum == 0 and ch.maximum == 255 else _scale(pan, ch.minimum, ch.maximum)
            elif kind == 'pan_fine': val = pan16 & 0xFF
            elif kind == 'tilt': val = (tilt16 >> 8) & 0xFF if ch.minimum == 0 and ch.maximum == 255 else _scale(tilt, ch.minimum, ch.maximum)
            elif kind == 'tilt_fine': val = tilt16 & 0xFF
            elif kind == 'move_speed_slowfast': val = _scale(1.0-intent.movement_speed,ch.minimum,ch.maximum)
            elif kind == 'move_speed_fastslow': val = _scale(intent.movement_speed,ch.minimum,ch.maximum)
            elif kind == 'strobe': val = _scale(intent.strobe, ch.minimum, ch.maximum) if intent.strobe > 0.02 else ch.safe_value
            elif kind == 'dimmer_strobe':
                if intent.strobe > 0.04:
                    val=_scale(intent.strobe,int(par.get('strobe_min',135)),int(par.get('strobe_max',239)))
                else:
                    val=_scale(intent.intensity,int(par.get('dimmer_min',0)),int(par.get('dimmer_max',255)))
            elif kind == 'color_wheel': val = _nearest_choice(rgb,list(par.get('choices',[])),ch.safe_value)
            elif kind == 'gobo_wheel': val = int(par.get('active_value',ch.safe_value)) if intent.accent >= 0.55 else int(par.get('open_value',ch.safe_value))
            elif kind == 'haze': val = _scale(intent.haze, ch.minimum, ch.maximum)
            elif kind == 'fan': val = 0 if intent.haze <= 0 else _scale(0.35 + 0.65 * intent.haze, ch.minimum, ch.maximum)
            elif kind == 'constant': val = ch.safe_value
            out[ch.number - 1] = _u8(val)
        return out


def load_generic_profiles(directory: str) -> dict[str, GenericFixtureProfile]:
    profiles: dict[str, GenericFixtureProfile] = {}
    if not os.path.isdir(directory): return profiles
    for filename in sorted(os.listdir(directory)):
        if not filename.lower().endswith('.json'): continue
        path = os.path.join(directory, filename)
        try:
            with open(path, 'r', encoding='utf-8') as f: raw = json.load(f)
            # Import previews are not device profiles, even if a flag was
            # inadvertently edited. A qualified active mapping is a separate artifact.
            schema=raw.get('schema','')
            if (raw.get('enabled',True) is not True
                    or raw.get('hardware_verified') is False
                    or (isinstance(schema,str) and schema.endswith('-preview/v1'))):
                continue
            mapping = [GenericChannel(
                number=int(c['number']), kind=str(c['kind']), name=str(c.get('name','')),
                minimum=int(c.get('minimum', 0)), maximum=int(c.get('maximum', 255)),
                safe_value=int(c.get('safe_value', 0)), params=dict(c.get('params',{})),
            ) for c in raw.get('mapping', [])]
            profile = GenericFixtureProfile(
                key=str(raw['key']), name=str(raw.get('name', raw['key'])), channels=int(raw['channels']),
                capabilities=raw.get('capabilities', []), mapping=mapping,
                manufacturer=str(raw.get('manufacturer','')),model=str(raw.get('model','')),mode=str(raw.get('mode','')),
                fixture_type=str(raw.get('fixture_type','Fixture')),source=dict(raw.get('source',{})),
                warnings=list(raw.get('warnings',[])),metadata=dict(raw.get('metadata',{})),
            )
            profiles[profile.key] = profile
        except Exception as exc:
            # A broken user profile must not prevent JoLight from starting. Surface it as a skipped file.
            continue
    return profiles
