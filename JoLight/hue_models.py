"""Dependency-free Hue metadata shared by inventory and image analysis."""
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class HueLight:
    light_id: str
    name: str
    reachable: bool
    light_type: str = ""
    model_id: str = ""
    manufacturer: str = ""
    supports_color: bool = False
    supports_temperature: bool = False
