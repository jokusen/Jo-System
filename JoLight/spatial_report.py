"""Local top-down HTML report for an offline simulator JSON copy."""
from __future__ import annotations
import argparse
import html
import json
from pathlib import Path
import stat
import sys
from .spatial import RoomModel, Zone

MAX_INPUT = 8 * 1024 * 1024


def _number(value, low=0, high=1_000_000):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError("number outside report bounds")
    return float(value)


def _label(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 200:
        raise ValueError("invalid label")
    return html.escape(value)


def _point(value):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError("invalid point")
    return tuple(_number(x, -100000, 100000) for x in value)


def _rows(value, limit):
    if not isinstance(value, list) or len(value) > limit or any(not isinstance(x, dict) for x in value):
        raise ValueError("invalid report rows")
    return value


def _room(data):
    if not isinstance(data, dict):
        raise ValueError("invalid room")
    _label(data["name"])
    zones = {}
    for z in _rows(data["zones"], 128):
        _label(z["name"])
        _label(z["label"])
        if z["name"] in zones:
            raise ValueError("duplicate zone")
        zones[z["name"]] = Zone(z["name"], z["label"],
                                _number(z["x"], -100000, 100000),
                                _number(z["y"], -100000, 100000),
                                _number(z["width"], .01, 100000),
                                _number(z["depth"], .01, 100000))
    return RoomModel(data["name"], _number(data["width"], .01, 100000),
                     _number(data["depth"], .01, 100000),
                     _number(data["height"], .01, 100000), zones, {})


def _svg(room: RoomModel, snap: dict, width: int=520, height: int=380) -> str:
    pad=28
    scale=min((width-2*pad)/room.width,(height-2*pad)/room.depth)
    ox=(width-room.width*scale)/2; oy=(height-room.depth*scale)/2
    def p(x,y): return ox+x*scale, oy+y*scale
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img">',
           f'<rect width="{width}" height="{height}" fill="#101014"/>']
    x0,y0=p(0,0); x1,y1=p(room.width,room.depth)
    parts.append(f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{x1-x0:.1f}" height="{y1-y0:.1f}" fill="#19191f" stroke="#777" stroke-width="2"/>')
    for z in room.zones.values():
        a=p(z.x,z.y); b=p(z.x+z.width,z.y+z.depth)
        fill="#262631" if z.name=="dancefloor" else "#202027"
        parts.append(f'<rect x="{a[0]:.1f}" y="{a[1]:.1f}" width="{b[0]-a[0]:.1f}" height="{b[1]-a[1]:.1f}" fill="{fill}" stroke="#4d4d58"/>')
        parts.append(f'<text x="{(a[0]+b[0])/2:.1f}" y="{a[1]+15:.1f}" fill="#999" font-size="11" text-anchor="middle">{html.escape(z.label)}</text>')
    for fixture in _rows(snap["fixtures"], 128):
        fx,fy=p(*_point(fixture["fixture"])[:2])
        name=_label(fixture["name"])
        blocked=fixture["beam_blocked"]
        if type(blocked) is not bool:
            raise ValueError("invalid blockage")
        target=fixture["target"]
        hit=fixture["beam_hit_point"]
        hit_object=fixture["beam_hit_object"]
        if blocked:
            if target is None or hit is None or hit_object is None:
                raise ValueError("incomplete blockage")
            _point(target)
            hx,hy=p(*_point(hit)[:2])
            obj=_label(hit_object)
            parts.append(f'<line class="beam-blocked" x1="{fx:.1f}" y1="{fy:.1f}" x2="{hx:.1f}" y2="{hy:.1f}" stroke="#ff7272" stroke-width="3"><title>{name}: {obj}</title></line>')
            parts.append(f'<path class="hit-cross" d="M {hx-5:.1f} {hy-5:.1f} L {hx+5:.1f} {hy+5:.1f} M {hx-5:.1f} {hy+5:.1f} L {hx+5:.1f} {hy-5:.1f}" stroke="#ff7272" stroke-width="3"><title>{obj}</title></path>')
        elif hit is not None or hit_object is not None:
            raise ValueError("contradictory blockage")
        elif target is not None:
            tx,ty=p(*_point(target)[:2])
            r=max(4,_number(fixture["beam_radius_m"],0,100000)*scale)
            parts.append(f'<line x1="{fx:.1f}" y1="{fy:.1f}" x2="{tx:.1f}" y2="{ty:.1f}" stroke="#79c0ff" stroke-width="3" opacity=".85"><title>{name}</title></line>')
            parts.append(f'<circle cx="{tx:.1f}" cy="{ty:.1f}" r="{r:.1f}" fill="none" stroke="#79c0ff" stroke-width="2" opacity=".8"/>')
        # No target means no geometric beam claim. Neutral fixture marker only.
        parts.append(f'<rect x="{fx-5:.1f}" y="{fy-5:.1f}" width="10" height="10" fill="#aaa" stroke="#fff"><title>{name}</title></rect>')
    parts.append('</svg>')
    return ''.join(parts)


def render_report(report):
    """Render the saved preview-v2 geometry and metrics, not live verification."""
    if not isinstance(report, dict) or report.get("version") != "offline-preview-v2":
        raise ValueError("unsupported report schema")
    try:
        room=_room(report["room"])
        if type(report["overall_ok"]) is not bool:
            raise ValueError("missing report status")
        sections=[]
        results=_rows(report["results"], 32)
        if not results:
            raise ValueError("no scenarios")
        for result in results:
            cards=[]
            for snap in _rows(result["snapshots"], 128):
                cards.append('<div class="card"><h4>%s • %.1fs</h4>%s</div>' % (
                    _label(snap["section"]), _number(snap["time"],0,300), _svg(room,snap)))
            if not cards:
                cards.append("<p>Keine gespeicherten Momentaufnahmen.</p>")
            metrics=[]
            for m in _rows(result["fixtures"],128):
                if "target_zone_hit_pct" not in m:
                    continue
                count=m["target_accel_sample_count"]
                if type(count) is not int or not 0 <= count <= 1000000:
                    raise ValueError("invalid measurement count")
                accel=_number(m["target_accel_max_m_s2"])
                accel_text=f"{accel:.1f} m/s² ({count} Werte)" if count else "nicht gemessen"
                cells=m["coverage_cells_0_5m"]
                if type(cells) is not int or not 0 <= cells <= 1000000:
                    raise ValueError("invalid coverage")
                metrics.append('<tr><td>%s</td><td>%s</td><td>%.1f%%</td><td>%.1f%%</td><td>%.1f%%</td><td>%.2f m/s</td><td>%s</td><td>%d</td></tr>' % (
                    _label(m["name"]), _label(m["target_zone"]), _number(m["target_zone_hit_pct"],0,100),
                    _number(m["room_escape_pct"],0,100),_number(m["beam_blocked_pct"],0,100),
                    _number(m["target_speed_max_m_s"]),accel_text,cells))
            if not metrics:
                metrics.append('<tr><td colspan="8">Keine räumlichen Messwerte.</td></tr>')
            sections.append('<section><h2>%s <span>%.1f/100</span></h2><div class="table-wrap"><table><tr><th>Leuchte</th><th>Zielzone</th><th>Treffer</th><th>außerhalb Raum</th><th>blockiert</th><th>max. Zieltempo</th><th>max. Beschleunigung</th><th>0,5m-Zellen</th></tr>%s</table></div><div class="grid">%s</div></section>' % (
                _label(result["scenario"]["name"]), _number(result["teacher_score"],0,100), ''.join(metrics), ''.join(cards)))
    except (KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError("invalid report structure") from exc
    status="PASS" if report["overall_ok"] else "FAIL"
    return """<!doctype html><html lang="de"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
    <title>JoLight – Räumliche Simulatorvorschau</title>
    <style>body{font-family:Segoe UI,Arial,sans-serif;background:#0e0e12;color:#eee;margin:28px}section{background:#18181e;padding:18px;border-radius:12px;margin:16px 0}h2 span{float:right;color:#79c0ff}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,430px),1fr));gap:12px}.card{background:#111117;padding:10px;border-radius:10px}svg{width:100%;height:auto}.table-wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;margin-bottom:14px}th,td{padding:7px;border-bottom:1px solid #333;text-align:left}p{color:#bbb}.hit{color:#ff7272}.target{color:#79c0ff}</style></head>
    <body><h1>JoLight – Räumliche Simulatorvorschau</h1><p>Gespeichertes Simulationsergebnis: <strong>""" + status + "</strong> · " + _label(room.name) + """</p>
    <p>Top-down-Momentaufnahmen aus dem Offline-Simulator. <span class="target">Blau = virtuelles Ziel (kein gemeldeter Treffer)</span>;
    <span class="hit">Rot = gemeldetes Hindernis, Strahl endet am Trefferpunkt</span>. Grau ohne Ziel = keine Zielgeometrie.
    Keine tatsächlichen Lichtfarben, Objektgeometrien oder Personen im Bericht; keine photometrische Berechnung.
    Kennzahlen und PASS/FAIL stammen aus dem gespeicherten Bericht, werden hier nicht neu berechnet.
    Virtuelle Pan/Tilt-Ziele, keine physische Kalibrierung, Freigabe oder Sicherheitsprüfung.</p>""" + ''.join(sections) + '</body></html>'


def _unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key]=value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args=parser.parse_args(argv)
    try:
        if args.report.is_symlink() or not stat.S_ISREG(args.report.stat().st_mode):
            raise ValueError("regular report required")
        with args.report.open("rb") as source:
            raw=source.read(MAX_INPUT+1)
        if len(raw)>MAX_INPUT:
            raise ValueError("report too large")
        data=json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
        doc=render_report(data)
        with args.output.open("x", encoding="utf-8") as target:
            target.write(doc)
    except (OSError, ValueError, RecursionError, OverflowError):
        print("Spatial preview failed; use a valid saved report and new output path.", file=sys.stderr)
        return 2
    print("Created local spatial HTML report.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
