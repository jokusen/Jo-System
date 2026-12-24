"""Offline-only extraction of the original JoLight rendering kernel.

No sender, thread, device, operator authorization, or hardware state is involved.
"""
from __future__ import annotations
from dataclasses import dataclass, replace
import math
from .models import ShowIntent
from .fixtures import FixturePatch, PROFILES, validate_patch
from .recipes import RecipeEngine
from .scenes import SceneEngine
from .spatial import RoomModel
from .spatial_planner import SpatialPlanner


@dataclass
class PreviewState:
    master_intensity: float = 1.0
    blackout: bool = False  # Raw zero preview, not a physical blackout.


class OfflineFrameRenderer:
    def __init__(self, patches: list[FixturePatch], room: RoomModel | None = None,
                 recipes: RecipeEngine | None = None):
        self.patches = tuple(p for p in patches if p.enabled)
        validate_patch(self.patches)
        if any(p.universe != 1 for p in self.patches):
            raise ValueError("preview supports only universe 1")
        if len({p.name for p in self.patches}) != len(self.patches):
            raise ValueError("duplicate fixture names")
        self.scene_engine = SceneEngine()
        self.recipe_engine = recipes
        self.room = room
        self.spatial_planner = SpatialPlanner(room) if room is not None else None
        self.state = PreviewState()
        self.fps = 30.0
        self._last_render_time = None
        self._smooth_movement = None
        self._smooth_speed = None
        self.last_fixture_intents = {}
        self._smooth_targets = {}

    def render_frame(self, intent: ShowIntent, now: float) -> bytearray:
        dmx = bytearray(512)
        if self.state.blackout:
            return dmx

        # Global master is applied to each resolved fixture below.
        effective = ShowIntent(**{k: getattr(intent, k) for k in ShowIntent.__dataclass_fields__})
        effective.haze = 0.0  # Offline preview never requests haze.

        # Physical movement is intentionally smoothed. A break/drop may change music energy
        # instantly, but a real moving head should not jump to a new trajectory amplitude.
        if not math.isfinite(now) or (self._last_render_time is not None and now < self._last_render_time):
            raise ValueError('preview timestamps must be finite and nondecreasing')
        if self._last_render_time is None:
            self._smooth_movement = effective.movement
            self._smooth_speed = effective.movement_speed
            dt = 1.0 / self.fps
        else:
            dt = max(0.0, min(0.25, now - self._last_render_time))
            a_move = 1.0 - math.exp(-dt / 1.20)
            a_speed = 1.0 - math.exp(-dt / 1.50)
            self._smooth_movement += a_move * (effective.movement - self._smooth_movement)
            self._smooth_speed += a_speed * (effective.movement_speed - self._smooth_speed)
        self._last_render_time = now
        effective.movement = float(self._smooth_movement)
        effective.movement_speed = float(self._smooth_speed)
        phase = now * (0.08 + 0.48 * effective.movement_speed)
        for p in self.patches:
            if not p.enabled or p.universe != 1:
                continue  # v0.3 renderer currently emits one DMX universe; patch model already supports more.
            profile = PROFILES[p.profile]
            fixture_intent = self.scene_engine.resolve(effective, p.roles)
            if self.recipe_engine is not None:
                fixture_intent = self.recipe_engine.resolve(fixture_intent, p.roles)
            if self.spatial_planner is not None and ("position.pan" in profile.capabilities or "position.tilt" in profile.capabilities):
                fixture_intent = self.spatial_planner.apply(fixture_intent, p, phase)
                if fixture_intent.target_pan is not None and fixture_intent.target_tilt is not None:
                    target=(fixture_intent.target_pan,fixture_intent.target_tilt)
                    prev=self._smooth_targets.get(p.name,target)
                    # Smooth the *target* itself as well as motion amplitude. This prevents
                    # recipe/section transitions (break -> drop, fan -> cross) from creating
                    # an instantaneous mechanical jump.
                    a_target=1.0-math.exp(-dt/1.15)
                    sm=(prev[0]+a_target*(target[0]-prev[0]), prev[1]+a_target*(target[1]-prev[1]))
                    self._smooth_targets[p.name]=sm
                    fixture_intent=replace(fixture_intent,target_pan=sm[0],target_tilt=sm[1])
            fixture_intent = replace(fixture_intent, intensity=fixture_intent.intensity *
                                     max(0.0, min(1.0, self.state.master_intensity)))
            self.last_fixture_intents[p.name] = fixture_intent
            values = profile.render(fixture_intent, now, phase, p)
            if len(values) != profile.channels:
                raise RuntimeError(f"Profil {p.profile} lieferte {len(values)} statt {profile.channels} Kanäle")
            start = p.address - 1
            for i, value in enumerate(values):
                dmx[start + i] = max(0, min(255, int(value)))
        return dmx


def decode_fixture_state(p: FixturePatch, frame: bytes | bytearray) -> dict:
    """Translate rendered DMX back to a compact semantic state for simulation/preview."""
    if len(frame) != 512 or not p.enabled or p.universe != 1:
        raise ValueError('expected one complete virtual universe and an enabled fixture')
    validate_patch([p])
    prof = PROFILES[p.profile]
    vals = list(frame[p.address-1:p.address-1+prof.channels])
    base = {"raw": vals, "profile": p.profile, "fixture": p.name}
    if p.profile == "spotone_11":
        pan16=(vals[0]<<8)|vals[1]; tilt16=(vals[2]<<8)|vals[3]
        base.update(pan=pan16/65535.0, tilt=tilt16/65535.0, dimmer=vals[7]/255,
                    color=vals[4], gobo=vals[5], strobe=vals[6], auto=vals[9], reset=vals[10])
    elif p.profile == "washq_14":
        is_strobe = 135 <= vals[5] <= 239
        dimmer = 0.0 if vals[5] < 8 else min(1.0, (vals[5]-8)/(134-8)) if not is_strobe else 1.0
        pan16=(vals[0]<<8)|vals[1]; tilt16=(vals[2]<<8)|vals[3]
        base.update(pan=pan16/65535.0, tilt=tilt16/65535.0, dimmer=dimmer,
                    rgb=tuple(vals[6:10]), strobe=vals[5] if is_strobe else 0,
                    auto=vals[12], reset=vals[13])
    elif p.profile == "crownfx_22":
        rgb=(vals[0],vals[1],vals[2]); mx=max(rgb)
        chroma=(0,0,0) if mx == 0 else tuple(round(v/mx*10) for v in rgb)
        base.update(rgb=rgb, color_key=chroma, strobe=max(vals[4],vals[9],vals[14],vals[18]),
                    auto=vals[20], sound=vals[21])
    elif p.profile == "superfly_5":
        base.update(dimmer=vals[0]/255, color=vals[1], strobe=max(vals[2], vals[4]), rotation=vals[3])
    elif p.profile == "hz200_2":
        base.update(haze=vals[0]/255, fan=vals[1]/255)
    return base
