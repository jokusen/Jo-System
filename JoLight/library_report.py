"""Static JoLight recipe and fixture library report.

Combines the existing recipe_report and fixture_report display logic.
Default input is the shipped reference library, not installed or live
configurations. No output rendering, profile registration or QXF import.
"""
from __future__ import annotations

import argparse
from html import escape
import json
from pathlib import Path
import sys

from .recipes import RecipeLibrary
from .fixtures import SpotOne11, WashQ14, CrownFX22, SuperflyXS5, Hz200

_EXAMPLES = Path(__file__).resolve().parent / "examples"
_REFERENCE = _EXAMPLES / "recipe_reference"
_DISABLED = _EXAMPLES / "fixture_reference" / "EXAMPLE_generic_rgbw_par.json"


def _text(value):
    return escape(str(value))


def _number(value):
    if type(value) not in (int, float) or not -1e15 <= value <= 1e15:
        return "ungültig"
    return f"{value:.2f}"


def _swatch(rgb):
    if not isinstance(rgb,(list,tuple)) or len(rgb)!=3 or any(
            type(c) is not int or not 0 <= c <= 255 for c in rgb):
        return "ungültig"
    code = "#%02x%02x%02x" % tuple(rgb)
    return f'<span class="sw" style="background:{code}" aria-label="{code}"></span><code>{code}</code>'


def _table(headers, rows, caption):
    head = "".join(f'<th scope="col">{escape(h)}</th>' for h in headers)
    return (f'<div class="table-wrap"><table><caption>{escape(caption)}</caption>'
            f'<thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def _row(cells):
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def render_library_report(library, profiles, *, reference=False, disabled_example=None):
    """Render an explicit in-memory library; no implicit global lookups."""
    rows = []
    for r in sorted(library.recipes, key=lambda x:(x.scene,x.sections,x.priority,x.name)):
        color = library.colors.get(r.color) if r.color else None
        pos = library.positions.get(r.position) if r.position else None
        color_cell = (_swatch(color.primary) + "<br>" + _swatch(color.secondary)
                      + "<br>" + _text(r.color) if color else
                      _text(r.color) + " (nicht gefunden)" if r.color else "—")
        pos_cell = (_text(r.position) + "<br>" + _text(pos.pattern) if pos else
                    _text(r.position) + " (nicht gefunden)" if r.position else "—")
        rows.append(_row([
            "<b>"+_text(r.name)+"</b>", _text(r.scene), _text(", ".join(r.sections) or "alle"),
            _text(", ".join(r.target_roles) or "alle"), color_cell, pos_cell,
            *[_number(getattr(r, field)) for field in ("intensity_scale","movement_scale",
                "speed_scale","accent_scale","strobe_scale","haze_scale")],
            _text(r.priority),
        ]))
    recipe_table = _table(["Rezept","Szene","Abschnitt","Rollen","Farbe","Position",
                           "Intensität","Bewegung","Tempo","Akzent","Strobe","Haze","Priorität"],
                          rows, "Semantische Rezeptparameter (Faktoren, keine DMX-Werte)")
    colors = _table(["Preset","Primär","Sekundär","Sättigung"],
        [_row([_text(name),_swatch(p.primary),_swatch(p.secondary),_number(p.saturation)])
         for name,p in sorted(library.colors.items())], "Farbpresets")
    positions = _table(["Preset","Muster"],
        [_row([_text(name),_text(p.pattern)]) for name,p in sorted(library.positions.items())], "Positionspresets")
    rows = []
    for key,p in sorted(profiles.items(), key=lambda kv:(kv[1].name.lower(),kv[0])):
        warnings = list(getattr(p,"warnings",[]))
        src = getattr(p,"source",{})
        fmt = src.get("format","built-in") if isinstance(src,dict) else "unbekannt"
        rows.append(_row(["<b>"+_text(p.name)+"</b><br><code>"+_text(key)+"</code>",
                          _text(p.channels),_text(", ".join(sorted(p.capabilities)) or "—"),
                          _text(fmt),"<br>".join(_text(w) for w in warnings) or "—"]))
    fixtures = _table(["Profil","Kanäle","Fähigkeiten","Format","Hinweise"], rows,
                      "Deklarierte Softwareprofile, keine installierte Patch-Liste")
    example = ""
    if disabled_example is not None:
        if disabled_example.get("enabled") is not False:
            raise ValueError("reference example must be disabled")
        mapping = _table(["Kanal","Name","Art","Konfigurierter Rückfallwert"],
            [_row([_text(c["number"]),_text(c.get("name") or "—"),_text(c["kind"]),
                   _text(c["safe_value"]) if "safe_value" in c else "Standard 0"]) for c in disabled_example["mapping"]],
            "Deklarierte Kanäle der deaktivierten Referenz (nicht geprüft)")
        example = ('<section><h2>Deaktivierte Beispieldefinition: '
                   + _text(disabled_example["name"]) + '</h2><p>'
                   + _text(disabled_example["channels"]) + ' Kanäle; nur Vorschau, nicht registriert.</p>'
                   + mapping + '</section>')
    profile_label = "eingebaute Profile" if reference else "übergebene Profile"
    mode = "Mitgelieferte Basisbibliothek ohne gelernte Overrides." if reference else "Explizit übergebene Bibliothek."
    return f'''<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>JoLight – Bibliotheksübersicht</title>
<style>
*{{box-sizing:border-box}}body{{font:14px/1.5 Segoe UI,Arial,sans-serif;background:#11151b;color:#eee;margin:24px}}
main{{max-width:1600px;margin:auto}}h1{{margin-bottom:4px}}p{{color:#c3ccd5}}
section{{background:#1b222a;padding:16px;margin:18px 0;border-radius:10px}}
.table-wrap{{overflow-x:auto;margin-bottom:16px}}table{{border-collapse:collapse;width:100%}}
th,td{{padding:8px;border-bottom:1px solid #39424b;text-align:left;vertical-align:top}}
th{{background:#27323d}}caption{{text-align:left;color:#c3ccd5;padding:6px 0;font-weight:bold}}
.sw{{display:inline-block;width:18px;height:18px;border:1px solid #88939c;border-radius:3px;vertical-align:middle;margin-right:5px}}
code{{color:#acd8f0}}td{{overflow-wrap:anywhere}}.hero{{border-left:4px solid #69bca4;padding:12px 18px;background:#1f3033}}
</style></head><body><main>
<h1>JoLight – Presets, Rezepte und Fixtureprofile</h1>
<p class="hero">{len(library.recipes)} Rezepte · {len(library.colors)} Farben · {len(library.positions)} Positionen · {len(profiles)} {profile_label}</p>
<p>{mode} Angaben sind deklarierte Softwareparameter, nicht als Hardwarefreigabe zu verwenden.
Keine Steuerung, kein angeschlossenes Gerät und keine aktive Konfiguration geprüft.</p>
<section><h2>Rezepte</h2>{recipe_table}</section>
<section><h2>Presets</h2>{colors}{positions}</section>
<section><h2>Fixtureprofile</h2>{fixtures}</section>{example}
</main></body></html>'''


def reference_report():
    library = RecipeLibrary.from_root(str(_REFERENCE), include_overlay=False)
    profiles = {cls.key:cls() for cls in (SpotOne11,WashQ14,CrownFX22,SuperflyXS5,Hz200)}
    data = json.loads(_DISABLED.read_text(encoding="utf-8"))
    return render_library_report(library,profiles,reference=True,disabled_example=data)


def write_library_report(path):
    """Write a new reference HTML report in an existing trusted directory."""
    contents = reference_report()
    target = Path(path)
    with target.open("x", encoding="utf-8") as stream:
        stream.write(contents)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        write_library_report(args.output)
    except (OSError,ValueError,TypeError,KeyError):
        print("Bibliotheksbericht konnte nicht neu erstellt werden.",file=sys.stderr)
        return 2
    print("Lokaler JoLight-Bibliotheksbericht erstellt.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
