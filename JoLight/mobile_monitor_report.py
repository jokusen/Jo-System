"""Offline adaptation of JoLight's existing Vision-Lab mobile dashboard.

Uses an explicitly supplied copy of MobileMonitorState.snapshot(). Never
starts the original HTTP server, requests a frame, or accesses live settings.
"""
from __future__ import annotations

import argparse
from html import escape
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

MAX_BYTES = 65536
TEXT_KEYS = ("status", "mode", "fixture", "remaining", "hue", "last_error")
COUNT_KEYS = ("cycle", "completed_runs", "accepted_runs", "diagnostic_runs",
              "locator_failures")


def _number(value: Any, maximum: float) -> float | None:
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        return None
    return float(value) if math.isfinite(value) else None


def project_snapshot(raw: dict[str, Any], *, as_of: float,
                     max_age: float = 30) -> dict[str, Any]:
    """Retain the original dashboard fields and distinguish missing from zero."""
    if not isinstance(raw, dict):
        raise ValueError("Snapshot must be an object")
    now = _number(as_of, 253402300799)
    bound = _number(max_age, 86400)
    if now is None or bound is None or bound == 0:
        raise ValueError("Invalid reference time or maximum age")
    report = {key: raw[key] if isinstance(raw.get(key), str)
              and len(raw[key]) <= 4096 else None for key in TEXT_KEYS}
    report.update({key: raw[key] if type(raw.get(key)) is int
                   and 0 <= raw[key] <= 10**12 else None for key in COUNT_KEYS})
    report["running"] = raw["running"] if type(raw.get("running")) is bool else None
    report["frame_available"] = (raw["frame_available"]
                                 if type(raw.get("frame_available")) is bool else None)
    report["progress_percent"] = _number(raw.get("progress_percent"), 100)
    stamp = _number(raw.get("updated_at"), 253402300799)
    report["updated_at"] = stamp
    age = None if stamp is None else now - stamp
    report["age_seconds"] = age if age is not None and age >= 0 else None
    report["freshness"] = ("unknown" if age is None else "future" if age < 0
                           else "stale" if age >= bound else "fresh")
    report["camera_image_verified"] = False
    return report


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_: str) -> None:
    raise ValueError("Non-finite JSON value")


def read_snapshot(path: Path) -> dict[str, Any]:
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Snapshot exceeds 64 KiB")
    raw = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_pairs,
                     parse_constant=_invalid_constant)
    if not isinstance(raw, dict):
        raise ValueError("Snapshot must be an object")
    return raw


def _shown(value: Any) -> str:
    if value is None:
        return "Nicht gemeldet"
    if type(value) is bool:
        return "Ja" if value else "Nein"
    return escape(str(value)) if value != "" else "—"


def render_html(report: dict[str, Any]) -> str:
    """Static variant of the original mobile dashboard; no live refresh."""
    labels = {"fresh": "Zeitstempel im erwarteten Zeitraum", "stale": "Veraltet",
              "future": "Zeitstempel liegt in der Zukunft", "unknown": "Zeit unbekannt"}
    progress = report["progress_percent"]
    bar = (f'<div class="bar"><i style="width:{progress:.2f}%"></i></div>'
           if type(progress) in (float, int) and 0 <= progress <= 100 else "")
    metrics = "".join(
        f'<div class="metric"><b>{_shown(report[key])}</b><span class="label">{label}</span></div>'
        for key, label in (("cycle", "Zyklus"), ("completed_runs", "Läufe"),
                           ("accepted_runs", "Qualität (akzeptierte Läufe)"),
                           ("diagnostic_runs", "Diagnosen"), ("locator_failures", "Locator-Fehler")))
    return f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JoLight Testmonitor</title><style>
:root{{color-scheme:dark}}body{{font-family:system-ui,sans-serif;margin:0;background:#111;color:#eee}}main{{max-width:820px;margin:auto;padding:14px}}
h1{{font-size:1.35rem;margin:.2rem 0 .3rem}}.sub{{color:#aaa;margin-bottom:12px}}.card{{background:#1d1d1d;border:1px solid #333;border-radius:12px;padding:12px;margin:10px 0;overflow-wrap:anywhere}}
.grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}}
.metric{{background:#282828;border-radius:8px;padding:9px;overflow-wrap:anywhere}}.metric b{{display:block;font-size:1.15rem}}.label{{color:#aaa;font-size:.82rem}}
.bar{{height:10px;background:#333;border-radius:8px;overflow:hidden}}.bar i{{display:block;height:100%;background:#25c985}}.error{{color:#ff9e9e;white-space:pre-wrap}}
@media(min-width:620px){{.grid{{grid-template-columns:repeat(4,minmax(0,1fr))}}}}</style></head>
<body><main><h1>JoLight Testmonitor</h1><div class="sub">Gespeicherte private Momentaufnahme · Nur Lesen · Keine Live-Verbindung</div>
<div class="card"><strong>{labels[report["freshness"]]}</strong>
<p>Quellzeit (Unix-Sekunden): {_shown(report["updated_at"])} · Alter (s): {_shown(report["age_seconds"])}</p>
<p>Kein Kamerabild in diesem Bericht. Quellmeldung Bild vorhanden: {_shown(report["frame_available"])}; Bild und Aufnahmezeit nicht geprüft.</p></div>
<div class="card"><strong>{_shown(report["status"])}</strong><p>Quelle meldet Lauf aktiv: {_shown(report["running"])}</p>
<p>{_shown(report["mode"])} | {_shown(report["fixture"])}</p>{bar}
<p>Fortschritt (%): {_shown(progress)} · Restzeit: {_shown(report["remaining"])}</p></div>
<div class="grid">{metrics}</div>
<div class="card"><div class="label">Hue-Grundlicht</div><div>{_shown(report["hue"])}</div>
<p class="error">Letzter Fehler: {_shown(report["last_error"])}</p></div></main></body></html>"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--as-of", type=float, help="Referenzzeit als Unix-Sekunden (Standard: jetzt)")
    parser.add_argument("--max-age", type=float, default=30)
    args = parser.parse_args(argv)
    try:
        report = project_snapshot(read_snapshot(args.snapshot),
                                  as_of=time.time() if args.as_of is None else args.as_of,
                                  max_age=args.max_age)
        print(render_html(report))
    except (OSError, ValueError, RecursionError):
        print("Momentaufnahme konnte nicht sicher gelesen oder ausgewertet werden.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
