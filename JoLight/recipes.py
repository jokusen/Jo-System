from __future__ import annotations
from dataclasses import dataclass, replace
from typing import Iterable
import json, os

from .models import ShowIntent


def _clamp(v: float, lo: float=0.0, hi: float=1.0) -> float:
    return max(lo, min(hi, float(v)))


def _rgb(v) -> tuple[int,int,int]:
    if not isinstance(v,(list,tuple)) or len(v)!=3:
        raise ValueError(f"RGB preset must contain 3 values, got {v!r}")
    return tuple(max(0,min(255,int(x))) for x in v)

@dataclass(frozen=True, slots=True)
class ColorPreset:
    name: str
    primary: tuple[int,int,int]
    secondary: tuple[int,int,int]
    saturation: float=1.0

@dataclass(frozen=True, slots=True)
class PositionPreset:
    name: str
    pattern: str

@dataclass(frozen=True, slots=True)
class Recipe:
    name: str
    scene: str
    sections: tuple[str,...]
    target_roles: tuple[str,...]
    color: str|None=None
    position: str|None=None
    intensity_scale: float=1.0
    movement_scale: float=1.0
    speed_scale: float=1.0
    accent_scale: float=1.0
    strobe_scale: float=1.0
    haze_scale: float=1.0
    priority: int=0

    def matches(self, scene: str, section: str, roles: Iterable[str]) -> bool:
        rs={r.lower() for r in roles}
        if self.scene.lower()!=scene.lower(): return False
        if self.sections and "*" not in self.sections and section.lower() not in {s.lower() for s in self.sections}: return False
        return not self.target_roles or "*" in self.target_roles or bool(rs & {r.lower() for r in self.target_roles})

class RecipeLibrary:
    def __init__(self, colors: dict[str,ColorPreset], positions: dict[str,PositionPreset], recipes: list[Recipe]):
        self.colors=colors; self.positions=positions; self.recipes=recipes

    @classmethod
    def from_root(cls, root: str, *, include_overlay: bool = True) -> "RecipeLibrary":
        ppath=os.path.join(root,"presets","library.json")
        rpath=os.path.join(root,"recipes","library.json")
        with open(ppath,"r",encoding="utf-8") as f: p=json.load(f)
        with open(rpath,"r",encoding="utf-8") as f: r=json.load(f)
        colors={k:ColorPreset(k,_rgb(v["primary"]),_rgb(v.get("secondary",v["primary"])),float(v.get("saturation",1.0))) for k,v in p.get("colors",{}).items()}
        positions={k:PositionPreset(k,str(v["pattern"])) for k,v in p.get("positions",{}).items()}
        recipes=[]
        for raw in r.get("recipes",[]):
            recipes.append(Recipe(
                name=str(raw["name"]), scene=str(raw["scene"]),
                sections=tuple(str(x) for x in raw.get("sections",["*"])),
                target_roles=tuple(str(x) for x in raw.get("target_roles",["*"])),
                color=raw.get("color"), position=raw.get("position"),
                intensity_scale=float(raw.get("intensity_scale",1.0)),
                movement_scale=float(raw.get("movement_scale",1.0)),
                speed_scale=float(raw.get("speed_scale",1.0)),
                accent_scale=float(raw.get("accent_scale",1.0)),
                strobe_scale=float(raw.get("strobe_scale",1.0)),
                haze_scale=float(raw.get("haze_scale",1.0)), priority=int(raw.get("priority",0))))
        if not include_overlay:
            return cls(colors, positions, recipes)
        # Optional learned overlay. Hand-written recipes remain the immutable base.
        learned_path=os.environ.get("JOLIGHT_RECIPE_OVERLAY") or os.path.join(root,"config","learned_recipes.json")
        try:
            with open(learned_path,"r",encoding="utf-8") as f:
                learned=json.load(f)
            overrides=learned.get("overrides",{}) if isinstance(learned,dict) else {}
            allowed={"color","position","intensity_scale","movement_scale","speed_scale",
                     "accent_scale","strobe_scale","haze_scale"}
            updated=[]
            for rec in recipes:
                raw=overrides.get(rec.name) if isinstance(overrides,dict) else None
                if not isinstance(raw,dict):
                    updated.append(rec); continue
                changes={}
                for key,val in raw.items():
                    if key not in allowed: continue
                    if key in {"color","position"}: changes[key]=str(val) if val is not None else None
                    else: changes[key]=float(val)
                if changes.get("color") and changes["color"] not in colors: changes.pop("color",None)
                if changes.get("position") and changes["position"] not in positions: changes.pop("position",None)
                updated.append(replace(rec,**changes) if changes else rec)
            recipes=updated
        except Exception:
            pass
        return cls(colors,positions,recipes)

    def select(self, scene: str, section: str, roles: Iterable[str]) -> Recipe|None:
        roles=tuple(roles)
        matches=[r for r in self.recipes if r.matches(scene,section,roles)]
        if not matches: return None
        # exact section beats wildcard, higher priority wins thereafter
        def rank(r: Recipe):
            exact = 1 if r.sections and "*" not in r.sections else 0
            role_specific = 1 if r.target_roles and "*" not in r.target_roles else 0
            return (exact,role_specific,r.priority)
        return max(matches,key=rank)

class RecipeEngine:
    """Applies semantic show recipes after role resolution, before fixture/DMX translation."""
    def __init__(self, library: RecipeLibrary): self.library=library

    @classmethod
    def from_root(cls, root: str) -> "RecipeEngine": return cls(RecipeLibrary.from_root(root))

    def resolve(self, intent: ShowIntent, roles: Iterable[str]) -> ShowIntent:
        recipe=self.library.select(intent.scene, intent.section, roles)
        if recipe is None: return intent
        primary,secondary,saturation=intent.primary,intent.secondary,intent.saturation
        if recipe.color:
            cp=self.library.colors.get(recipe.color)
            if cp:
                primary,secondary,saturation=cp.primary,cp.secondary,cp.saturation
        position=intent.position
        if recipe.position:
            pp=self.library.positions.get(recipe.position)
            if pp: position=pp.pattern
        return replace(intent,
            primary=primary,secondary=secondary,saturation=saturation,
            intensity=_clamp(intent.intensity*recipe.intensity_scale),
            movement=_clamp(intent.movement*recipe.movement_scale),
            movement_speed=_clamp(intent.movement_speed*recipe.speed_scale),
            accent=_clamp(intent.accent*recipe.accent_scale),
            strobe=_clamp(intent.strobe*recipe.strobe_scale),
            haze=_clamp(intent.haze*recipe.haze_scale),
            position=position,recipe=recipe.name)
