"""Offline visualization of two documented, unverified heating-curve points.

Adapted from JoHome's historical heating-curves view. Preview shifts are
arithmetic illustrations, not settings, recommendations or live reads.
"""
from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal
import json
import math
from pathlib import Path
import stat

from JoEnergy.heating_snapshot import unique_pairs, invalid_constant


def _number(value, lo, hi):
    if type(value) not in (int, float) or not lo <= value <= hi or not math.isfinite(value):
        raise ValueError("Ungültiger Zahlenwert")
    return float(value)


def _reference(reference):
    if not isinstance(reference, dict) or set(reference) != {"status", "recorded_on", "points"}:
        raise ValueError("Historische Referenz erforderlich")
    if reference["status"] != "historical_menu_record_unverified":
        raise ValueError("Keine dokumentierte historische Referenz")
    day = reference["recorded_on"]
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("Datum YYYY-MM-DD erforderlich")
    rows = reference["points"]
    if not isinstance(rows, list) or len(rows) != 2:
        raise ValueError("Genau zwei Eckpunkte erforderlich")
    points = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"outdoor_c", "flow_target_c"}:
            raise ValueError("Ungültiger Eckpunkt")
        points.append((_number(row["outdoor_c"], -100, 100),
                       _number(row["flow_target_c"], 0, 100)))
    # Compare decimal temperatures without binary subtraction rounding at 0.01 °C.
    if Decimal(str(points[1][0])) - Decimal(str(points[0][0])) < Decimal("0.01"):
        raise ValueError("Eckpunkte müssen aufsteigend und unterscheidbar sein")
    return day, points


def compare(reference, shift_k, outdoor_values):
    """Only interpolate between supplied endpoints; no assumed extrapolation."""
    day, endpoints = _reference(reference)
    shift = _number(shift_k, -10, 10)
    if not isinstance(outdoor_values, (list, tuple)) or len(outdoor_values) > 1000:
        raise ValueError("Maximal 1000 Vergleichspunkte")
    (x0, y0), (x1, y1) = endpoints
    points = []
    for raw in outdoor_values:
        out = _number(raw, -100, 100)
        historical = None
        if out == x0:
            historical = y0
        elif out == x1:
            historical = y1
        elif x0 < out < x1:
            # Original JoHome linear interpolation, limited to documented span.
            historical = y0 + (out-x0)*(y1-y0)/(x1-x0)
        points.append(dict(outdoor_c=out, historical_c=historical,
                           preview_c=None if historical is None else historical+shift))
    return dict(schema="johome-heating-curve-preview/v1", recorded_on=day,
                endpoints=endpoints, shift_k=shift, points=points,
                control_authorized=False, live_curve_verified=False)


def plot(report):
    """SVG with dynamic axes so no supplied endpoint or preview is clipped."""
    (x0, y0), (x1, y1) = report["endpoints"]
    shift = report["shift_k"]
    ymin = min(y0, y1, y0+shift, y1+shift)-2
    ymax = max(y0, y1, y0+shift, y1+shift)+2
    left, right, top, bottom = 65, 570, 25, 235
    def x(v):
        return left+(v-x0)/(x1-x0)*(right-left)
    def y(v):
        return bottom-(v-ymin)/(ymax-ymin)*(bottom-top)
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 290" role="img" aria-label="Historische Heizkurve und rechnerische Verschiebung">']
    for i in range(5):
        val = ymin + i*(ymax-ymin)/4
        yy = y(val)
        parts.append(f'<line x1="{left}" x2="{right}" y1="{yy:.4f}" y2="{yy:.4f}" stroke="#cbd5e1"/>')
        parts.append(f'<text x="{left-5}" y="{yy+4:.4f}" text-anchor="end">{val:.1f}°</text>')
    precision = 3 if x1-x0 < 0.02 else 2
    for val in (x0, (x0+x1)/2, x1):
        parts.append(f'<text x="{x(val):.4f}" y="255" text-anchor="middle">{val:.{precision}f}°</text>')
    for offset, stroke, dashed in ((0, "#146b55", ""), (shift, "#9a3412", ' stroke-dasharray="7 5"')):
        parts.append(f'<path d="M{x(x0):.4f} {y(y0+offset):.4f} L{x(x1):.4f} {y(y1+offset):.4f}" fill="none" stroke="{stroke}" stroke-width="3"{dashed}/>')
    parts.append('<text x="320" y="280" text-anchor="middle">Außentemperatur (°C)</text></svg>')
    return "".join(parts)


def render(reference, shift_k=0):
    _, endpoints = _reference(reference)
    a, b = endpoints[0][0], endpoints[1][0]
    values = sorted({a, b, -12, 0, 10, 20})
    report = compare(reference, shift_k, values)
    def fmt(v):
        return "nicht dokumentiert" if v is None else f"{v:.2f} °C"
    rows = "".join(f'<tr><th>{fmt(p["outdoor_c"])}</th><td>{fmt(p["historical_c"])}</td>'
                   f'<td>{fmt(p["preview_c"])}</td></tr>' for p in report["points"])
    return f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>JoHome – Heizkurvenvergleich</title>
<style>body{{font:16px system-ui;color:#142238;background:#f1f5f9;max-width:760px;margin:2rem auto;padding:0 1rem}}
section{{background:white;padding:1rem;border-radius:12px}}svg{{width:100%;height:auto}}
table{{width:100%;border-collapse:collapse;text-align:left}}td,th{{padding:8px;border-bottom:1px solid #dbe3eb}}</style></head>
<body><h1>JoHome – Heizkurvenvergleich</h1><section>
<p>Historisch dokumentierte, nicht live verifizierte Eckwerte vom {report["recorded_on"]}.</p>
<p>Durchgezogen (grün): lineare Interpolation der Eckwerte. Gestrichelt (braun): rein rechnerische Verschiebung {report["shift_k"]:+.2f} K.</p>
<p>Vertikale Achse: Vorlauf-Sollwert (°C). Außerhalb der dokumentierten Eckwerte keine Extrapolation.</p>
{plot(report)}
<table><thead><tr><th>Außentemperatur</th><th>Historisch interpoliert</th><th>Rechnerische Vorschau</th></tr></thead><tbody>{rows}</tbody></table>
<p>Keine Steuerung, keine Empfehlung, keine neue Messung. Die tatsächliche Heizkurve und Grenzwerte
des Herstellers können abweichen. Warmwasser und Abtauung sind nicht durch diese Interpolation beschrieben.</p>
</section></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--shift-k", type=float, default=0)
    args = parser.parse_args()
    try:
        if args.reference.is_symlink() or not stat.S_ISREG(args.reference.stat().st_mode):
            raise ValueError("Reguläre lokale Kopie erforderlich")
        with args.reference.open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError("Referenz zu groß")
        reference = json.loads(raw, object_pairs_hook=unique_pairs, parse_constant=invalid_constant)
        print(render(reference, args.shift_k))
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        parser.exit(2, "Ungültige Heizkurvenreferenz\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
