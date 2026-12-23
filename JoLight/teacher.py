from __future__ import annotations

from dataclasses import dataclass
import json
import os
from typing import Any


FALLBACK_PROFILES: dict[str, dict[str, Any]] = {
    "Dinner": {"look_hold_bars": 16, "strobe_duty_max_pct": 0.0, "motion_max_per_frame": .010,
               "color_changes_per_min": [0.0, 5.0], "movement_mean_range": [0.0, .28],
               "intensity_mean_range": [.18, .62], "real_music_movement_range": [0.0,.08], "real_music_intensity_range": [.08,.30], "accent_duty_max_pct": 6.0, "section_rules": {}},
    "Rock": {"look_hold_bars": 8, "strobe_duty_max_pct": 4.0, "motion_max_per_frame": .016,
             "color_changes_per_min": [1.0, 10.0], "movement_mean_range": [.18, .72],
             "intensity_mean_range": [.38, .92], "real_music_movement_range": [.05,.24], "real_music_intensity_range": [.28,.65], "accent_duty_max_pct": 14.0, "section_rules": {}},
    "Party": {"look_hold_bars": 8, "strobe_duty_max_pct": 5.0, "motion_max_per_frame": .018,
              "color_changes_per_min": [2.0, 14.0], "movement_mean_range": [.20, .80],
              "intensity_mean_range": [.42, .98], "real_music_movement_range": [.08,.30], "real_music_intensity_range": [.32,.75], "accent_duty_max_pct": 18.0, "section_rules": {}},
    "Arbeitslicht": {"look_hold_bars": 128, "strobe_duty_max_pct": 0.0, "motion_max_per_frame": .001,
                     "color_changes_per_min": [0.0, 0.0], "movement_mean_range": [0.0, .02],
                     "intensity_mean_range": [.55, 1.0], "real_music_movement_range": [0.0,.02], "real_music_intensity_range": [.55,1.0], "accent_duty_max_pct": 0.0, "section_rules": {}},
}


@dataclass(frozen=True, slots=True)
class TeacherProfile:
    mode: str
    data: dict[str, Any]

    @property
    def look_hold_bars(self) -> int:
        return max(1, int(self.data.get("look_hold_bars", 8)))

    def section_rule(self, section: str) -> dict[str, float]:
        raw = (self.data.get("section_rules") or {}).get(section, {})
        return {str(k): float(v) for k, v in raw.items()}


class TeacherLibrary:
    def __init__(self, path: str | None = None):
        self.path = path
        self.raw: dict[str, Any] = {"profiles": FALLBACK_PROFILES, "global": {"beats_per_bar": 4}}
        if path:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict) and isinstance(loaded.get("profiles"), dict):
                    self.raw = loaded
            except Exception:
                pass

    @classmethod
    def from_root(cls, root: str | None) -> "TeacherLibrary":
        return cls(os.path.join(root, "teacher", "library.json") if root else None)

    def profile(self, mode: str) -> TeacherProfile:
        profiles = self.raw.get("profiles") or FALLBACK_PROFILES
        data = profiles.get(mode) or FALLBACK_PROFILES.get(mode) or FALLBACK_PROFILES["Party"]
        return TeacherProfile(mode, dict(data))

    @property
    def beats_per_bar(self) -> int:
        return max(1, int((self.raw.get("global") or {}).get("beats_per_bar", 4)))

    @property
    def sources(self) -> list[dict[str, str]]:
        return list(self.raw.get("sources") or [])
