# SPDX-License-Identifier: EUPL-1.2
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Tuple

RGB = Tuple[int, int, int]

@dataclass(slots=True)
class AudioFeatures:
    timestamp: float = 0.0
    rms: float = 0.0
    peak: float = 0.0
    energy: float = 0.0
    bass: float = 0.0
    mid: float = 0.0
    high: float = 0.0
    spectral_flux: float = 0.0
    beat: bool = False
    bpm: float = 0.0
    beat_confidence: float = 0.0
    section: str = "unknown"
    structure_confidence: float = 0.0
    bar_index: int = 0
    beat_in_bar: int = 0
    # Explicit rhythm source: None means no trusted downbeat decision.
    rhythm_observed: bool = False
    downbeat: bool | None = None
    rhythm_degraded: bool = False  # Fresh audio, unavailable rhythm source.

@dataclass(slots=True)
class ShowIntent:
    """Semantic lighting request. No DMX channel numbers belong here."""
    mode: str = "Auto"
    scene: str = "Auto"
    section: str = "unknown"
    recipe: str = ""
    primary: RGB = (255, 120, 0)
    secondary: RGB = (0, 80, 255)
    intensity: float = 0.5
    movement: float = 0.35
    movement_speed: float = 0.20
    strobe: float = 0.0
    accent: float = 0.0
    haze: float = 0.0
    saturation: float = 1.0
    position: str = "slow_fan"
    # Optional fixture-specific targets injected by SpatialPlanner. They stay semantic/normalized;
    # fixture profiles remain responsible for translating them to DMX.
    target_pan: float | None = None
    target_tilt: float | None = None
    target_xy: tuple[float, float] | None = None
    target_original_xy: tuple[float, float] | None = None
    obstacle_avoided: bool = False
    obstacle_name: str = ""
    notes: str = ""

@dataclass(slots=True)
class EngineState:
    blackout: bool = False
    master_intensity: float = 1.0
    haze_enabled: bool = False
    haze_max: float = 0.20
    output_enabled: bool = False
    # A deliberately separate gate from output_enabled. DMX can be armed/configured
    # without the lighting brain being allowed to generate or send show frames.
    show_active: bool = False
    fixture_count: int = 0
    last_dmx: bytes = field(default_factory=lambda: bytes(512))
