from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FixtureSelection:
    include: str = "all"
    exclude_profiles: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CameraRequirements:
    required_roles: tuple[str, ...]
    allow_degraded: bool = False


@dataclass(frozen=True, slots=True)
class OutputRequirements:
    backend: str
    universe: int
    require_central_output: bool = True


@dataclass(frozen=True, slots=True)
class SafetyRequirements:
    safe_dimmer_percent: int
    initial_pan_tilt_offset_deg: int


@dataclass(frozen=True, slots=True)
class TestSelection:
    identity: bool = True
    dimmer: bool = True
    colors: bool = True
    movement: bool = True
    effects: bool = True
    groups: bool = True
    autonomous_learning: bool = True


@dataclass(frozen=True, slots=True)
class TestProfile:
    schema: str
    profile_id: str
    version: int
    fixtures: FixtureSelection
    cameras: CameraRequirements
    output: OutputRequirements
    safety: SafetyRequirements
    power_backend: str
    tests: TestSelection


