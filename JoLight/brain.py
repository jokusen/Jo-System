# SPDX-License-Identifier: EUPL-1.2
from __future__ import annotations
import json
import os
import time
from dataclasses import dataclass

from .models import AudioFeatures, ShowIntent
from .structure import MusicStructureTracker
from .teacher import TeacherLibrary

PALETTES = {
    "Dinner": [((255, 150, 20), (30, 120, 20)), ((255, 185, 70), (20, 90, 35)),
               ((235, 140, 35), (100, 60, 15))],
    "Party": [((255, 0, 120), (0, 100, 255)), ((0, 220, 255), (180, 0, 255)),
              ((255, 60, 0), (0, 100, 255)), ((0, 255, 80), (0, 80, 255))],
    "Rock": [((255, 35, 0), (20, 20, 255)), ((255, 80, 0), (160, 0, 0)),
             ((255, 0, 0), (255, 180, 20)), ((90, 0, 180), (255, 30, 0))],
    "Arbeitslicht": [((255, 255, 255), (255, 255, 255))],
}


@dataclass
class PreferenceLearner:
    path: str
    activity_scale: dict[str, float]

    @classmethod
    def load(cls, path: str) -> "PreferenceLearner":
        defaults = {"Dinner": 1.0, "Party": 1.0, "Rock": 1.0, "Auto": 1.0}
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            for k in defaults:
                if k in raw:
                    defaults[k] = float(raw[k])
        except Exception:
            pass
        return cls(path=path, activity_scale=defaults)

    def feedback(self, mode: str, positive: bool) -> float:
        cur = self.activity_scale.get(mode, 1.0)
        cur += 0.05 if positive else -0.05
        cur = max(0.65, min(1.35, cur))
        self.activity_scale[mode] = cur
        try:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.activity_scale, f, indent=2)
        except Exception:
            pass
        return cur


def _load_teacher_tuning(root: str | None) -> dict[str, dict[str, float]]:
    defaults = {
        "Dinner": {"activity_scale": 1.0, "accent_seconds": 0.04, "strobe_scale": 1.0},
        "Rock": {"activity_scale": 1.0, "accent_seconds": 0.065, "strobe_scale": 1.0},
        "Party": {"activity_scale": 1.0, "accent_seconds": 0.075, "strobe_scale": 1.0},
        "Arbeitslicht": {"activity_scale": 1.0, "accent_seconds": 0.0, "strobe_scale": 0.0},
    }
    if not root:
        return defaults
    path = os.path.join(root, "config", "learned_teacher.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        for mode, vals in defaults.items():
            if isinstance(raw.get(mode), dict):
                for key in vals:
                    if key in raw[mode]:
                        vals[key] = float(raw[mode][key])
    except Exception:
        pass
    return defaults


class LightingBrain:
    """Teacher-guided semantic lighting brain.

    v0.6 is deliberately not a black-box ML model. It combines real-time music features,
    a conservative structure tracker, teacher style targets and user feedback. The simulator
    can score this behavior and the trainer can calibrate activity factors automatically.
    """
    def __init__(self, learning_path: str, teacher_root: str | None = None):
        self.mode = "Auto"
        self._beat_count = 0
        self._confirmed_bar_count = 0
        self._explicit_rhythm = False
        self._palette_index = 0
        self._last_change = 0.0
        self._accent_until = 0.0
        self._last_section = "steady"
        self._section_first_beat = False
        self.learner = PreferenceLearner.load(learning_path)
        self.teacher = TeacherLibrary.from_root(teacher_root)
        self.structure = MusicStructureTracker()
        self.tuning = _load_teacher_tuning(teacher_root)

    def set_mode(self, mode: str) -> None:
        if mode not in ("Auto", "Dinner", "Party", "Rock", "Arbeitslicht"):
            mode = "Auto"
        self.mode = mode

    def feedback(self, positive: bool) -> float:
        return self.learner.feedback(self.mode, positive)

    def on_track_changed(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else float(now)
        self._beat_count = 0
        self._confirmed_bar_count = 0
        self._explicit_rhythm = False
        self._palette_index += 1
        self._last_change = now
        self._accent_until = 0.0
        self._last_section = "steady"
        self._section_first_beat = False
        self.structure.reset(now)

    def _effective_mode(self, f: AudioFeatures) -> str:
        if self.mode != "Auto":
            return self.mode
        if f.energy < 0.28:
            return "Dinner"
        if f.bass > 0.56 and f.energy > 0.58:
            return "Party"
        return "Rock" if f.mid > f.high * 1.15 else "Party"

    def update(self, f: AudioFeatures, now: float | None = None) -> ShowIntent:
        now = time.monotonic() if now is None else float(now)
        effective = self._effective_mode(f)
        profile = self.teacher.profile(effective)
        section, structure_conf = self.structure.update(f, now)

        section_changed = section != self._last_section
        if section_changed:
            self._section_first_beat = True
            self._last_section = section

        degraded = f.rhythm_degraded is True
        if degraded:
            self._accent_until = 0.0
            self._confirmed_bar_count = 0
            self._beat_count = 0
            self._section_first_beat = False
        explicit_rhythm = f.rhythm_observed is True or degraded
        if explicit_rhythm != self._explicit_rhythm:
            self._confirmed_bar_count = 0
            self._beat_count = 0
            self._accent_until = 0.0
            self._explicit_rhythm = explicit_rhythm
        if explicit_rhythm and f.downbeat is None:
            self._confirmed_bar_count = 0
        trusted_downbeat = not degraded and explicit_rhythm and f.beat and f.downbeat is True
        drop_entry = bool(not degraded and f.beat and section == "drop" and self._section_first_beat)
        if f.beat and not degraded:
            self._beat_count += 1
            self._accent_until = now + float(self.tuning.get(effective, {}).get("accent_seconds", 0.08))
            hold_beats = max(4, profile.look_hold_bars * self.teacher.beats_per_bar)
            # Teacher rule: long looks aligned to musical bars, not every kick.
            if explicit_rhythm:
                if trusted_downbeat:
                    self._confirmed_bar_count += 1
                phrase_boundary = bool(trusted_downbeat and
                    self._confirmed_bar_count % max(1, profile.look_hold_bars) == 0)
            else:
                phrase_boundary = self._beat_count % hold_beats == 0
            # Structural transitions may intentionally start a fresh look on the next beat.
            structural_boundary = self._section_first_beat and section in ("break", "drop", "chorus", "outro")
            if phrase_boundary or structural_boundary:
                if now - self._last_change >= 3.0 or structural_boundary:
                    self._palette_index += 1
                    self._last_change = now
                self._section_first_beat = False

        palettes = PALETTES[effective]
        primary, secondary = palettes[self._palette_index % len(palettes)]
        accent = 1.0 if now < self._accent_until else 0.0
        strong_beat = bool(trusted_downbeat if explicit_rhythm else f.beat and (self._beat_count % 4 == 1))

        if effective == "Arbeitslicht":
            intensity, movement, move_speed, strobe, haze = 1.0, 0.0, 0.0, 0.0, 0.0
        elif effective == "Dinner":
            intensity = 0.28 + 0.38 * f.energy
            movement = 0.10 + 0.18 * f.energy
            move_speed = 0.05 + 0.10 * f.energy
            strobe = 0.0
            haze = 0.07
        elif effective == "Rock":
            intensity = 0.42 + 0.53 * f.energy
            movement = 0.28 + 0.50 * f.energy
            move_speed = 0.10 + 0.18 * f.energy
            strobe = (0.18 + 0.28 * f.high) if ((strong_beat or drop_entry) and f.energy > 0.72) else 0.0
            haze = 0.13 + 0.06 * f.energy
        else:
            intensity = 0.45 + 0.55 * f.energy
            movement = 0.30 + 0.58 * f.energy
            move_speed = 0.12 + 0.20 * f.energy
            strobe = (0.22 + 0.35 * f.high) if ((strong_beat or drop_entry) and f.energy > 0.68) else 0.0
            haze = 0.14 + 0.07 * f.energy

        # Teacher-guided section shaping. Breaks create negative space; drops restore contrast.
        rule = profile.section_rule(section)
        intensity *= rule.get("intensity_scale", 1.0)
        movement *= rule.get("movement_scale", 1.0)
        move_speed *= 0.82 if section in ("break", "build", "intro", "outro") else 1.0
        strobe *= rule.get("strobe_scale", 1.0)
        if section == "break":
            accent *= 0.25
            strobe = 0.0
        elif section == "build":
            strobe = 0.0
            accent *= 0.65
        elif section == "drop":
            accent = max(accent, 0.95 if f.beat else 0.0)

        user_activity = self.learner.activity_scale.get(self.mode, self.learner.activity_scale.get(effective, 1.0))
        teacher_activity = float(self.tuning.get(effective, {}).get("activity_scale", 1.0))
        activity = user_activity * teacher_activity
        movement *= activity
        move_speed *= activity
        strobe *= max(0.7, activity) * float(self.tuning.get(effective, {}).get("strobe_scale", 1.0))
        if effective == "Dinner":
            accent *= 0.20
        elif effective == "Arbeitslicht":
            # Worklight stays independent of section and beat accents.
            accent = 0.0

        if effective == "Rock":
            position = "cross_sweep" if section not in ("break", "intro", "outro") else "slow_fan"
        elif effective == "Party":
            position = "cross_sweep" if section in ("drop", "chorus") else "slow_fan"
        elif effective == "Arbeitslicht":
            position = "static"
        else:
            position = "slow_fan"

        if degraded:
            accent = strobe = 0.0

        return ShowIntent(
            mode=effective,
            scene=effective,
            section=section,
            primary=primary,
            secondary=secondary,
            intensity=max(0.0, min(1.0, intensity)),
            movement=max(0.0, min(1.0, movement)),
            movement_speed=max(0.0, min(1.0, move_speed)),
            strobe=max(0.0, min(0.65, strobe)),
            accent=max(0.0, min(1.0, accent)),
            haze=max(0.0, min(0.25, haze)),
            saturation=0.78 if effective == "Dinner" else 1.0,
            position=position,
            notes=(f"{effective} | section={section}({structure_conf:.2f}) | "
                   f"energy={f.energy:.2f} | bass={f.bass:.2f} | look={self._palette_index}")
        )
