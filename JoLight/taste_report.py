"""Offline report of explicitly supplied JoLight preference data."""
from __future__ import annotations
import argparse
from collections import Counter
from html import escape
import json
import math
import os
from pathlib import Path
import stat
from typing import Any

from .taste import MAX_EVENTS, SEMANTIC_FIELDS, NUMERIC_FIELDS, score_events

MAX_INPUT = 2 * 1024 * 1024
REFERENCE = Path(__file__).resolve().parent / "examples/recipe_reference/recipes/library.json"

LABELS={
    'like_overall':'Gesamtlook gefällt','dislike_overall':'Gesamtlook gefällt nicht','too_much':'Zu viel / zu hektisch',
    'movement_like':'Bewegung gefällt','movement_too_much':'Bewegung zu hektisch','color_like':'Farben gefallen',
    'color_dislike':'Farben gefallen nicht','strobe_too_much':'Strobe zu viel','brightness_too_high':'Zu hell',
    'brightness_too_low':'Zu dunkel','keep_look':'Look behalten',
}

def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _read_json(path):
    path = Path(path)
    def identity(info):
        return (info.st_dev,info.st_ino,info.st_mode,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    before=path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("input type")
    with path.open("rb") as stream:
        if identity(os.fstat(stream.fileno()))!=identity(before):
            raise ValueError("input changed before read")
        raw = stream.read(MAX_INPUT + 1)
        if identity(os.fstat(stream.fileno()))!=identity(before) or identity(path.lstat())!=identity(before):
            raise ValueError("input changed during read")
    if len(raw) > MAX_INPUT:
        raise ValueError("input size")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)


def _label(value):
    return isinstance(value, str) and 0 < len(value) <= 160 and not any(ord(ch) < 32 for ch in value)


def _semantic_fields(row):
    if not isinstance(row, dict):
        raise ValueError("recipe fields")
    out = {}
    for key in SEMANTIC_FIELDS:
        if key not in row:
            continue
        val = row[key]
        if key in NUMERIC_FIELDS:
            if type(val) not in (int, float) or not 0 <= val <= 10 or not math.isfinite(val):
                raise ValueError("recipe scale")
        elif val is not None and not _label(val):
            raise ValueError("recipe preset")
        out[key] = val
    return out


def load_feedback(taste_path):
    """Read one bounded, validated semantic snapshot; never return notes or raw event data."""
    raw = _read_json(taste_path)
    if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] != 1:
        raise ValueError("feedback schema")
    events = raw.get("events")
    if not isinstance(events, list) or len(events) > MAX_EVENTS:
        raise ValueError("feedback events")
    checked = []
    kinds, scenes, recipes = Counter(), Counter(), Counter()
    for event in events:
        if (not isinstance(event, dict) or not isinstance(event.get("kind"), str)
                or event["kind"] not in LABELS or not _label(event.get("scene"))):
            raise ValueError("feedback event")
        snapshots = event.get("recipes")
        if not isinstance(snapshots, dict) or len(snapshots) > 128:
            raise ValueError("feedback recipes")
        filtered = {}
        for name, row in snapshots.items():
            if not _label(name):
                raise ValueError("recipe name")
            fields = _semantic_fields(row)
            if set(fields) != set(SEMANTIC_FIELDS):
                raise ValueError("incomplete feedback snapshot")
            filtered[name] = fields
            recipes[name] += 1
        kinds[event["kind"]] += 1
        scenes[event["scene"]] += 1
        checked.append({"kind": event["kind"], "recipes": filtered})

    return checked,kinds,scenes,recipes


def build_report(taste_path, recipe_path=REFERENCE, overlay_path=None) -> dict[str,Any]:
    checked,kinds,scenes,recipes=load_feedback(taste_path)
    raw = _read_json(recipe_path)
    if not isinstance(raw, dict) or not isinstance(raw.get("recipes"), list) or len(raw["recipes"]) > 256:
        raise ValueError("recipe library")
    bases = {}
    for row in raw["recipes"]:
        if not isinstance(row, dict) or not _label(row.get("name")) or row["name"] in bases:
            raise ValueError("recipe name")
        bases[row["name"]] = _semantic_fields(row)
    overrides = {}
    if overlay_path is not None:
        raw = _read_json(overlay_path)
        if not isinstance(raw, dict) or not isinstance(raw.get("overrides"), dict):
            raise ValueError("recipe overlay")
        for name, row in raw["overrides"].items():
            if name not in bases or not isinstance(row, dict) or not set(row) <= set(SEMANTIC_FIELDS):
                raise ValueError("recipe overlay fields")
            overrides[name] = _semantic_fields(row)

    score, detail = score_events(checked, bases, overrides)
    return {"events":len(checked), "kinds":dict(kinds), "scenes":dict(scenes),
            "recipes":dict(recipes), "current_taste_score":score, "detail":detail}


def write_html(report: dict[str,Any], path: str | Path) -> str:
    def rows(d, label):
        if not d: return '<tr><td colspan="2">Noch keine Daten</td></tr>'
        return ''.join(f'<tr><td>{escape(str(LABELS.get(k,k) if label else k))}</td><td>{int(v)}</td></tr>' for k,v in sorted(d.items(),key=lambda x:(-x[1],x[0])))
    score=report.get('current_taste_score')
    score_text='noch nicht berechenbar' if score is None else f'{score:.1f} / 100'
    matched = int(report['detail']['matched'])
    snapshot_count = sum(report['recipes'].values())
    doc=f'''<!doctype html><html lang="de"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'"><title>JoLight AI v1.9 Taste Lab</title>
<style>body{{font:14px Segoe UI,Arial;background:#111;color:#eee;margin:28px;max-width:1100px}}section,.hero{{background:#1b1b1b;padding:16px;margin:16px 0;border-radius:12px}}.hero{{background:#1d2a36}}table{{border-collapse:collapse;width:100%}}td,th{{padding:9px;border-bottom:1px solid #333;text-align:left}}code{{color:#9ad}}</style>
<body><h1>JoLight AI v1.9 – Taste Lab</h1><div class="hero"><b>{int(report.get('events',0))} persönliche Bewertungen</b><br>Preference-Score der vorgelegten Recipe-Variante: <b>{score_text}</b><br>{matched} von {snapshot_count} Recipe-Bewertungen in den Score eingeflossen</div>
<section><h2>Was wurde bewertet?</h2><table><tr><th>Feedback</th><th>Anzahl</th></tr>{rows(report.get('kinds',{}),True)}</table></section>
<section><h2>Szenen</h2><table><tr><th>Szene</th><th>Anzahl</th></tr>{rows(report.get('scenes',{}),False)}</table></section>
<section><h2>Betroffene Recipes</h2><table><tr><th>Recipe</th><th>Anzahl</th></tr>{rows(report.get('recipes',{}),False)}</table></section>
<section><h2>Datenschutz / Sicherheit</h2><p>Der Bericht enthält aggregierte Geschmacksbewertungen, keine Notizen oder Quellpfade. Keine Hardwareprüfung, kein aktiver Show-Nachweis und keine Änderung von Recipes oder Geräten.</p></section></body></html>'''
    with Path(path).open('x',encoding='utf-8') as f:f.write(doc)
    return str(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create a local HTML report from a saved preference file")
    parser.add_argument("feedback", type=Path)
    parser.add_argument("--recipes", type=Path, default=REFERENCE)
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = build_report(args.feedback, args.recipes, args.overlay)
        write_html(report, args.output)
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        print("Taste report unavailable; no existing output overwritten.")
        return 2
    print("Created local taste report; no show or recipe modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
