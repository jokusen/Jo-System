from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ObjectTemplate:
    key: str
    label: str
    description: str
    width: float
    depth: float
    height: float
    z: float = 0.0
    color: str = "#77777f"
    group: str = "Sonstiges"
    beam_blocking: bool = True


OBJECT_TEMPLATES: dict[str, ObjectTemplate] = {
    "truss": ObjectTemplate("truss", "Traverse", "Licht-/Rigging-Traverse", 3.0, 0.22, 0.22, 2.6, "#9a9aa2", "Rigging", True),
    "stage": ObjectTemplate("stage", "Bühne / Podest", "Bühnen- oder DJ-Podest", 3.0, 1.4, 0.35, 0.0, "#54545e", "Bühne", True),
    "table_round": ObjectTemplate("table_round", "Rundtisch", "Runder Gäste-/Stehtisch", 1.5, 1.5, 0.78, 0.0, "#8b735d", "Mobiliar", True),
    "table_rect": ObjectTemplate("table_rect", "Rechtecktisch", "Rechteckiger Tisch", 1.8, 0.8, 0.78, 0.0, "#8b735d", "Mobiliar", True),
    "speaker": ObjectTemplate("speaker", "Lautsprecher", "Topteil, Subwoofer oder Monitor", 0.55, 0.48, 0.9, 0.0, "#34343b", "Audio", True),
    "dj_booth": ObjectTemplate("dj_booth", "DJ-Pult", "DJ-/Steuerpult oder Front", 1.8, 0.65, 1.0, 0.0, "#44444c", "Bühne", True),
    "wall": ObjectTemplate("wall", "Wand", "Freie Wand / Raumteiler", 2.5, 0.12, 2.6, 0.0, "#73737c", "Architektur", True),
    "door": ObjectTemplate("door", "Tür", "Tür-/Durchgangsmarkierung", 1.0, 0.12, 2.05, 0.0, "#6b5140", "Architektur", True),
    "column": ObjectTemplate("column", "Säule", "Säule oder Pfeiler", 0.45, 0.45, 2.7, 0.0, "#777780", "Architektur", True),
    "box": ObjectTemplate("box", "Freier Quader", "Beliebiges Hindernis oder Deko-Objekt", 1.0, 1.0, 1.0, 0.0, "#666672", "Sonstiges", True),
}


def template(key: str) -> ObjectTemplate:
    return OBJECT_TEMPLATES.get(str(key), OBJECT_TEMPLATES["box"])


def unique_object_id(existing: set[str], prefix: str = "obj") -> str:
    i = 1
    while f"{prefix}{i}" in existing:
        i += 1
    return f"{prefix}{i}"


def unique_object_name(existing: set[str], base: str) -> str:
    if base not in existing:
        return base
    i = 2
    while f"{base} {i}" in existing:
        i += 1
    return f"{base} {i}"


def new_object(key: str, existing_ids: set[str], existing_names: set[str], room_width: float, room_depth: float) -> dict:
    t = template(key)
    oid = unique_object_id(existing_ids)
    name = unique_object_name(existing_names, t.label)
    return {
        "id": oid,
        "name": name,
        "type": t.key,
        "x": round(room_width / 2.0, 3),
        "y": round(room_depth / 2.0, 3),
        "z": t.z,
        "width": t.width,
        "depth": t.depth,
        "height": t.height,
        "rotation_deg": 0.0,
        "color": t.color,
        "group": t.group,
        "beam_blocking": t.beam_blocking,
    }
