from __future__ import annotations
from dataclasses import dataclass, replace
from typing import Dict, Iterable

from .models import ShowIntent


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(x)))


@dataclass(frozen=True, slots=True)
class RoleRule:
    intensity_scale: float = 1.0
    movement_scale: float = 1.0
    speed_scale: float = 1.0
    strobe_scale: float = 1.0
    accent_scale: float = 1.0
    haze_scale: float = 1.0
    music_reactivity: float = 1.0
    allow_movement: bool = True
    allow_strobe: bool = True
    allow_haze: bool = True
    fixed_intensity: float | None = None
    position: str | None = None


# Roles describe WHY a fixture exists. They deliberately do not describe its hardware.
BASE_ROLE_RULES: Dict[str, RoleRule] = {
    "partylicht": RoleRule(),
    "effektlicht": RoleRule(strobe_scale=0.85, accent_scale=1.15),
    "raumlicht": RoleRule(intensity_scale=0.65, movement_scale=0.15, speed_scale=0.25,
                          strobe_scale=0.0, accent_scale=0.20, music_reactivity=0.20,
                          allow_strobe=False, position="room_wash"),
    "tischlicht": RoleRule(intensity_scale=0.55, movement_scale=0.0, speed_scale=0.0,
                           strobe_scale=0.0, accent_scale=0.0, music_reactivity=0.05,
                           allow_movement=False, allow_strobe=False, position="static"),
    "gebaeudelicht": RoleRule(intensity_scale=0.70, movement_scale=0.0, speed_scale=0.0,
                              strobe_scale=0.0, accent_scale=0.05, music_reactivity=0.08,
                              allow_movement=False, allow_strobe=False, position="static"),
    "buehnenlicht": RoleRule(intensity_scale=0.80, movement_scale=0.12, speed_scale=0.18,
                             strobe_scale=0.0, accent_scale=0.20, music_reactivity=0.15,
                             allow_strobe=False, position="stage"),
    "akzentlicht": RoleRule(intensity_scale=0.65, movement_scale=0.0, speed_scale=0.0,
                            strobe_scale=0.0, accent_scale=0.15, music_reactivity=0.12,
                            allow_movement=False, allow_strobe=False, position="static"),
    "atmosphaere": RoleRule(intensity_scale=0.0, movement_scale=0.0, speed_scale=0.0,
                            strobe_scale=0.0, accent_scale=0.0, music_reactivity=0.0,
                            allow_movement=False, allow_strobe=False, allow_haze=True),
    "arbeitslicht": RoleRule(fixed_intensity=1.0, movement_scale=0.0, speed_scale=0.0,
                             strobe_scale=0.0, accent_scale=0.0, music_reactivity=0.0,
                             allow_movement=False, allow_strobe=False, position="static"),
}

# Scene-specific role changes. A role can be reused in many scenes.
SCENE_ROLE_OVERRIDES: Dict[str, Dict[str, RoleRule]] = {
    "Dinner": {
        "partylicht": RoleRule(intensity_scale=0.38, movement_scale=0.16, speed_scale=0.18,
                               strobe_scale=0.0, accent_scale=0.10, music_reactivity=0.15,
                               allow_strobe=False, position="slow_fan"),
        "effektlicht": RoleRule(intensity_scale=0.25, movement_scale=0.05, speed_scale=0.10,
                                strobe_scale=0.0, accent_scale=0.05, music_reactivity=0.10,
                                allow_strobe=False),
        "raumlicht": RoleRule(intensity_scale=0.78, movement_scale=0.05, speed_scale=0.08,
                              strobe_scale=0.0, accent_scale=0.0, music_reactivity=0.08,
                              allow_strobe=False, position="room_wash"),
        "tischlicht": RoleRule(fixed_intensity=0.65, movement_scale=0.0, speed_scale=0.0,
                               strobe_scale=0.0, accent_scale=0.0, music_reactivity=0.0,
                               allow_movement=False, allow_strobe=False, position="static"),
        "gebaeudelicht": RoleRule(fixed_intensity=0.55, movement_scale=0.0, speed_scale=0.0,
                                  strobe_scale=0.0, accent_scale=0.0, music_reactivity=0.0,
                                  allow_movement=False, allow_strobe=False, position="static"),
    },
    "Party": {
        "partylicht": RoleRule(intensity_scale=1.0, movement_scale=0.72, speed_scale=0.55,
                               strobe_scale=0.70, accent_scale=1.0, music_reactivity=1.0,
                               position="slow_fan"),
        "effektlicht": RoleRule(intensity_scale=0.95, movement_scale=0.60, speed_scale=0.55,
                                strobe_scale=0.75, accent_scale=1.05, music_reactivity=1.0),
        "raumlicht": RoleRule(intensity_scale=0.28, movement_scale=0.05, speed_scale=0.10,
                              strobe_scale=0.0, accent_scale=0.08, music_reactivity=0.08,
                              allow_strobe=False),
        "tischlicht": RoleRule(fixed_intensity=0.25, movement_scale=0.0, speed_scale=0.0,
                               strobe_scale=0.0, accent_scale=0.0, music_reactivity=0.0,
                               allow_movement=False, allow_strobe=False),
        "gebaeudelicht": RoleRule(intensity_scale=0.50, movement_scale=0.0, speed_scale=0.0,
                                  strobe_scale=0.0, accent_scale=0.04, music_reactivity=0.05,
                                  allow_movement=False, allow_strobe=False),
    },
    "Rock": {
        "partylicht": RoleRule(intensity_scale=0.95, movement_scale=0.60, speed_scale=0.42,
                               strobe_scale=0.55, accent_scale=0.90, music_reactivity=0.90,
                               position="cross_sweep"),
        "effektlicht": RoleRule(intensity_scale=0.92, movement_scale=0.50, speed_scale=0.40,
                                strobe_scale=0.60, accent_scale=1.0, music_reactivity=0.95),
        "raumlicht": RoleRule(intensity_scale=0.25, movement_scale=0.02, speed_scale=0.05,
                              strobe_scale=0.0, accent_scale=0.05, music_reactivity=0.05,
                              allow_strobe=False),
    },
    "Arbeitslicht": {
        "arbeitslicht": RoleRule(fixed_intensity=1.0, allow_movement=False, allow_strobe=False,
                                 movement_scale=0.0, speed_scale=0.0, strobe_scale=0.0,
                                 accent_scale=0.0, music_reactivity=0.0, position="static"),
        "partylicht": RoleRule(fixed_intensity=0.65, allow_movement=False, allow_strobe=False,
                               movement_scale=0.0, speed_scale=0.0, strobe_scale=0.0,
                               accent_scale=0.0, music_reactivity=0.0, position="static"),
        "raumlicht": RoleRule(fixed_intensity=1.0, allow_movement=False, allow_strobe=False,
                              movement_scale=0.0, speed_scale=0.0, strobe_scale=0.0,
                              accent_scale=0.0, music_reactivity=0.0, position="static"),
    },
}


class SceneEngine:
    """Maps global music intent to a fixture-specific intent through logical roles."""
    def resolve(self, base: ShowIntent, roles: Iterable[str]) -> ShowIntent:
        roles = tuple(r.lower() for r in roles) or ("partylicht",)
        scene = base.scene if base.scene != "Auto" else base.mode
        result = replace(base, scene=scene)

        # Apply each matching role. Later roles can specialize an earlier broad role.
        for role in roles:
            rule = SCENE_ROLE_OVERRIDES.get(scene, {}).get(role) or BASE_ROLE_RULES.get(role)
            if rule is None:
                continue
            result = self._apply(result, rule)
        return result

    @staticmethod
    def _apply(intent: ShowIntent, rule: RoleRule) -> ShowIntent:
        intensity = rule.fixed_intensity if rule.fixed_intensity is not None else intent.intensity * rule.intensity_scale
        return replace(
            intent,
            intensity=_clamp(intensity),
            movement=_clamp(intent.movement * rule.movement_scale) if rule.allow_movement else 0.0,
            movement_speed=_clamp(intent.movement_speed * rule.speed_scale) if rule.allow_movement else 0.0,
            strobe=_clamp(intent.strobe * rule.strobe_scale) if rule.allow_strobe else 0.0,
            accent=_clamp(intent.accent * rule.accent_scale),
            haze=_clamp(intent.haze * rule.haze_scale) if rule.allow_haze else 0.0,
            position=rule.position or intent.position,
        )
