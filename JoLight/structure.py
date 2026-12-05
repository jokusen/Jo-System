from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from .models import AudioFeatures


@dataclass(slots=True)
class StructureState:
    label: str = "steady"
    since: float = 0.0
    confidence: float = 0.0


class MusicStructureTracker:
    """Small real-time section heuristic with hysteresis.

    It is intentionally conservative. It does not claim to identify true verses/choruses;
    it only finds lighting-relevant states such as break, build, drop and steady.
    Explicit section labels from offline simulations can override it.
    """

    def __init__(self):
        self.energy = deque(maxlen=180)
        self.times = deque(maxlen=180)
        self.state = StructureState("steady", 0.0, 0.0)
        self._previous_energy = 0.0
        self._break_seen_until = 0.0
        self._drop_until = 0.0

    def reset(self, now: float = 0.0) -> None:
        self.energy.clear(); self.times.clear()
        self.state = StructureState("steady", now, 0.0)
        self._previous_energy = 0.0
        self._break_seen_until = 0.0
        self._drop_until = 0.0

    def update(self, f: AudioFeatures, now: float) -> tuple[str, float]:
        explicit = getattr(f, "section", "unknown") or "unknown"
        if explicit not in ("unknown", "auto", ""):
            if explicit != self.state.label:
                self.state = StructureState(explicit, now, 1.0)
            return explicit, 1.0

        e = max(0.0, min(1.0, float(f.energy)))
        self.energy.append(e); self.times.append(now)
        if len(self.energy) < 24:
            self._previous_energy = e
            return self.state.label, .20

        vals = list(self.energy)
        short = sum(vals[-18:]) / min(18, len(vals))
        long = sum(vals[-90:]) / min(90, len(vals))
        slope = short - (sum(vals[-36:-18]) / 18 if len(vals) >= 36 else long)

        candidate = "steady"; confidence = .45
        if now < self._drop_until:
            candidate, confidence = "drop", .88
        elif short < .30 and long > .40:
            candidate, confidence = "break", min(.95, .60 + (long-short))
            self._break_seen_until = now + 5.0
        elif now < self._break_seen_until and short > max(.62, long + .12):
            candidate, confidence = "drop", .92
            self._drop_until = now + 2.0
        elif slope > .075 and short > .42:
            candidate, confidence = "build", min(.90, .55 + slope * 2.0)
        elif short > .72:
            candidate, confidence = "chorus", .62
        elif short < .42:
            candidate, confidence = "verse", .55

        # Hysteresis: ordinary labels need to persist before switching. Break/drop are fast paths.
        hold = now - self.state.since
        fast = candidate in ("break", "drop")
        if candidate != self.state.label and (fast or hold >= 1.25):
            self.state = StructureState(candidate, now, confidence)
        else:
            self.state.confidence = confidence if candidate == self.state.label else self.state.confidence * .98
        self._previous_energy = e
        return self.state.label, self.state.confidence
