from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, fields as dataclass_fields
import json
import os
import tempfile
import time
from typing import Any, Iterable

from .recipes import RecipeLibrary, Recipe

SCHEMA_VERSION = 1
MAX_EVENTS = 500

NUMERIC_FIELDS = ("intensity_scale", "movement_scale", "speed_scale", "accent_scale", "strobe_scale", "haze_scale")
SEMANTIC_FIELDS = ("color", "position") + NUMERIC_FIELDS


def default_taste_path() -> str:
    root = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "JoLightAI")
    return os.path.join(root, "taste.json")


def _read(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return deepcopy(default)


def _write(path: str, value: Any) -> None:
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".taste-",suffix=".tmp",dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(value,f,indent=2,ensure_ascii=False,allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _recipe_semantics(recipe: Recipe) -> dict[str, Any]:
    return {k: getattr(recipe, k) for k in SEMANTIC_FIELDS}


class TasteStore:
    """Persistent, explainable user-preference events.

    The file contains semantic recipe snapshots only. There are no DMX addresses/channel
    values here, so taste learning cannot alter fixture safety or patching.
    """
    def __init__(self, path: str | None = None, root: str | None = None):
        self.path = path or default_taste_path()
        self.root = root
        self.data = self._load()

    def _load(self) -> dict[str, Any]:
        raw = _read(self.path, {"version": SCHEMA_VERSION, "events": []})
        if not isinstance(raw, dict): raw = {"version": SCHEMA_VERSION, "events": []}
        if not isinstance(raw.get("events"), list): raw["events"] = []
        raw["version"] = SCHEMA_VERSION
        return raw

    @property
    def events(self) -> list[dict[str, Any]]:
        return list(self.data.get("events", []))

    def count(self) -> int:
        return len(self.data.get("events", []))

    def clear(self) -> None:
        self.data = {"version": SCHEMA_VERSION, "events": []}
        _write(self.path, self.data)

    def add_event(self, kind: str, scene: str, section: str, recipe_names: Iterable[str],
                  note: str = "", *, recipe_library: RecipeLibrary | None = None) -> dict[str, Any]:
        valid = {
            "like_overall", "dislike_overall", "too_much",
            "movement_like", "movement_too_much",
            "color_like", "color_dislike",
            "strobe_too_much", "brightness_too_high", "brightness_too_low",
            "keep_look",
        }
        if kind not in valid:
            raise ValueError(f"Unknown taste event: {kind}")
        snapshots: dict[str, dict[str, Any]] = {}
        lib = recipe_library
        if lib is not None and not isinstance(lib,RecipeLibrary):
            raise TypeError("explicit RecipeLibrary required")
        if lib is None and self.root:
            try:
                lib=RecipeLibrary.from_root(self.root)
            except Exception:
                pass
        if lib is not None:
            rec_map = {r.name: r for r in lib.recipes}
            for name in sorted(set(str(x) for x in recipe_names if x)):
                rec=rec_map.get(name)
                if rec:
                    snapshots[name]=_recipe_semantics(rec)
        event = {
            "timestamp": time.time(), "kind": kind,
            "scene": str(scene or "Auto"), "section": str(section or "unknown"),
            "recipes": snapshots, "note": str(note or "")[:240],
        }
        events = self.data.setdefault("events", [])
        events.append(event)
        if len(events) > MAX_EVENTS:
            del events[:-MAX_EVENTS]
        _write(self.path, self.data)
        return event


def _merged_recipe(base: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(base)
    if isinstance(override, dict):
        for k, v in override.items():
            if k in SEMANTIC_FIELDS: out[k] = v
    return out


def _similarity(field: str, candidate: Any, reference: Any) -> float:
    if field in ("color", "position"):
        return 1.0 if candidate == reference else 0.0
    spans = {
        "intensity_scale": .70, "movement_scale": .95, "speed_scale": .80,
        "accent_scale": 1.10, "strobe_scale": .85, "haze_scale": 1.10,
    }
    try:
        return max(0.0, 1.0 - abs(float(candidate)-float(reference))/spans[field])
    except Exception:
        return .5


def _direction_score(candidate: float, reference: float, direction: str, span: float) -> float:
    # Same value = neutral 0.5. A meaningful move in the requested direction tends to 1.
    d = (reference-candidate) if direction == "lower" else (candidate-reference)
    return max(0.0, min(1.0, .5 + d / max(.01, span)))


def taste_score(root: str, overrides: dict[str, Any], taste_path: str | None = None) -> tuple[float | None, dict[str, Any]]:
    store = TasteStore(taste_path or default_taste_path(), root=root)
    events = store.events
    if not events:
        return None, {"events": 0, "matched": 0, "score": None}
    try:
        with open(os.path.join(root, "recipes", "library.json"), "r", encoding="utf-8") as f:
            raw = json.load(f)
        bases = {str(r["name"]): r for r in raw.get("recipes", []) if isinstance(r, dict) and r.get("name")}
    except Exception:
        bases = {}

    return score_events(events, bases, overrides)


def score_events(events, bases, overrides) -> tuple[float | None, dict[str, Any]]:
    """Score explicit semantic snapshots; apply the same defaults as Recipe."""
    defaults = {f.name: f.default for f in dataclass_fields(Recipe) if f.name in SEMANTIC_FIELDS}
    bases = {name: defaults | base for name, base in bases.items()}
    scores: list[float] = []
    details: list[dict[str, Any]] = []
    for ev in events:
        kind = ev.get("kind")
        snapshots = ev.get("recipes") or {}
        for name, ref in snapshots.items():
            base = bases.get(name)
            if not base or not isinstance(ref, dict): continue
            cand = _merged_recipe(base, overrides.get(name))
            score = None
            if kind in ("like_overall", "keep_look"):
                fields = ("color","position","intensity_scale","movement_scale","speed_scale","accent_scale","strobe_scale")
                vals = [_similarity(f, cand.get(f, base.get(f)), ref.get(f, base.get(f))) for f in fields]
                score = sum(vals)/len(vals)
                if kind == "keep_look":
                    score = .65*_similarity("color", cand.get("color"), ref.get("color")) + .35*_similarity("position", cand.get("position"), ref.get("position"))
            elif kind == "dislike_overall":
                fields = ("color","position","intensity_scale","movement_scale","speed_scale","accent_scale","strobe_scale")
                sim = sum(_similarity(f,cand.get(f),ref.get(f)) for f in fields)/len(fields)
                score = 1.0-sim
            elif kind in ("too_much", "movement_too_much"):
                move = _direction_score(float(cand.get("movement_scale",1)), float(ref.get("movement_scale",1)), "lower", .35)
                speed = _direction_score(float(cand.get("speed_scale",1)), float(ref.get("speed_scale",1)), "lower", .30)
                accent = _direction_score(float(cand.get("accent_scale",1)), float(ref.get("accent_scale",1)), "lower", .40)
                score = .45*move+.40*speed+.15*accent
            elif kind == "movement_like":
                score = .35*_similarity("position",cand.get("position"),ref.get("position")) + .35*_similarity("movement_scale",cand.get("movement_scale"),ref.get("movement_scale")) + .30*_similarity("speed_scale",cand.get("speed_scale"),ref.get("speed_scale"))
            elif kind == "color_like":
                score = _similarity("color",cand.get("color"),ref.get("color"))
            elif kind == "color_dislike":
                score = 1.0-_similarity("color",cand.get("color"),ref.get("color"))
            elif kind == "strobe_too_much":
                score = _direction_score(float(cand.get("strobe_scale",1)),float(ref.get("strobe_scale",1)),"lower",.30)
            elif kind == "brightness_too_high":
                score = _direction_score(float(cand.get("intensity_scale",1)),float(ref.get("intensity_scale",1)),"lower",.25)
            elif kind == "brightness_too_low":
                score = _direction_score(float(cand.get("intensity_scale",1)),float(ref.get("intensity_scale",1)),"higher",.25)
            if score is not None:
                score=max(0.0,min(1.0,float(score)))
                scores.append(score)
                details.append({"kind":kind,"recipe":name,"score":round(score*100,1)})
    if not scores:
        return None, {"events":len(events),"matched":0,"score":None}
    value = round(sum(scores)/len(scores)*100.0,4)
    return value, {"events":len(events),"matched":len(scores),"score":value,"details":details[-30:]}
