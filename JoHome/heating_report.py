"""Private offline JoHome view of local/cloud climate and passive LG status."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import stat

from JoEnergy.heating_snapshot import timestamp, unique_pairs, invalid_constant
from JoEnergy.heating_timeline import diagnostics, WINDOWS
from JoHome.heating_overview import heating_panel

# Labels and four-row timeline adapted from the existing JoHome heating
# diagnostics view. Unlike the live view, this reads only explicit local copies.
SIGNALS = (("compressor", "Verdichter"), ("hot_water", "Warmwasser"),
           ("defrost", "Abtauung"), ("water_pump", "Wasserpumpe"))


def _time(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _number(value, unit, decimals=1):
    return "unbekannt" if value is None else f"{value:.{decimals}f} {unit}"


def _timeline(report):
    if not report["segments"]:
        return "<p>Keine belegten Zeitintervalle; Zustand unbekannt.</p>"
    start, end = report["start"], report["end"]
    left, right = 140, 950
    def x(t):
        return left+(t-start)/(end-start)*(right-left)
    result = ['<svg viewBox="0 0 980 205" role="img" aria-label="Passiver Statusverlauf; Lücken unbekannt">']
    for i, (key, label) in enumerate(SIGNALS):
        cy=23+i*39
        result.append(f'<text x="4" y="{cy+4}">{label}</text>')
        result.append(f'<line x1="{left}" x2="{right}" y1="{cy}" y2="{cy}" stroke="#cbd5e1"/>')
        for s in report["segments"]:
            # No minimum pixel width: a short interval must not look longer.
            begin=x(s["start"])
            width=x(s["end"])-begin
            cls="observed-on" if s[key] else "observed-off"
            title=f'{label}: {"EIN" if s[key] else "AUS"} geschätzt, {_time(s["start"])} bis {_time(s["end"])}'
            result.append(f'<rect x="{begin:.9f}" y="{cy-8}" width="{width:.9f}" height="16" class="{cls}"><title>{title}</title></rect>')
    for t, anchor in ((start,"start"), ((start+end)/2,"middle"), (end,"end")):
        result.append(f'<text x="{x(t):.9f}" y="190" text-anchor="{anchor}" font-size="12">{_time(t)}</text>')
    result.append("</svg>")
    return "".join(result)


def render(snapshot, directory, window="24h"):
    """Read the real existing report builders; never start a poll or control."""
    panel=heating_panel(snapshot)
    end=timestamp(panel["as_of"]).timestamp()
    if not end.is_integer():
        raise ValueError("Für den gemeinsamen Bericht ganzsekündigen Referenzzeitpunkt wählen")
    history=diagnostics(window,now=int(end),directory=Path(directory),
                        heating_unit=snapshot["heating_unit"])
    rooms=[]
    for room in panel["rooms"]:
        readings=[]
        for source in ("local","cloud"):
            row=room[source]
            readings.append(f'{_number(row["temperature_c"], "°C")} · {escape(row["status"])} · Alter: {_number(row["reported_age_seconds"], "s")}')
        rooms.append("<tr><th>"+escape(room["name"])+"</th><td>"+readings[0]+
                     "</td><td>"+readings[1]+"</td><td>"+
                     _number(room["local_minus_cloud_k"],"K")+"</td></tr>")
    summaries=[]
    for key,label in SIGNALS:
        edges=history["transitions"][key]
        summaries.append(f'<tr><th>{label}</th><td>{_number(history["durations_seconds"][key],"s",3)}</td>'
                         f'<td>{edges["start"]} / {edges["stop"]}</td></tr>')
    names=dict(SIGNALS)
    events=[]
    for event in reversed(history["events"][-50:]):
        events.append(f'<li>{_time(event["previous_at"])} → {_time(event["at"])} · '
                      f'{names[event["signal"]]} · {"EIN" if event["edge"]=="start" else "AUS"} beobachtet</li>')
    coverage=panel["room_coverage"]
    sources=panel["room_source"]
    lg=panel["lg"]
    lg_names=(("outdoor_c","LG-Außentemperatur"),("heating_target_c","Heizkreis-Sollwert"),
              ("flow_c","Vorlauf"),("return_c","Rücklauf"))
    values="".join(f'<li>{name}: {_number(lg[key],"°C")}</li>' for key,name in lg_names)
    return f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>JoHome – passive Heizungsübersicht</title>
<style>body{{font:16px system-ui,sans-serif;color:#142238;background:#f1f5f9;max-width:1100px;margin:2rem auto;padding:0 1rem}}
section{{background:white;padding:1rem;margin:1rem 0;border-radius:12px;overflow:auto}}
table{{width:100%;border-collapse:collapse;text-align:left}}td,th{{padding:8px;border-bottom:1px solid #dbe3eb}}
svg{{width:100%;min-width:640px}}.observed-on{{fill:#146b55}}.observed-off{{fill:#94a3b8}}</style></head>
<body><h1>JoHome – passive Heizungsübersicht</h1>
<p>Historische Referenz: {_time(end)}. Privat; keine Live-Abfrage oder Heizungssteuerung.</p>
<section><h2>Raumtemperaturen – lokal / Cloud</h2>
<p>Werte mit gemeldetem Empfangsalter, keine bestätigte synchrone Messung. Fehlende Werte bleiben unbekannt.</p>
<p>Am Referenzzeitpunkt verfügbare, ungeprüfte Temperaturwerte je konfigurierter Raumzuordnung:
Lokal: {coverage["local_recent"]} / {coverage["total"]} ({coverage["local_mapped"]} zugeordnet; {escape(sources["local"])}),
Cloud: {coverage["cloud_recent"]} / {coverage["total"]} ({coverage["cloud_mapped"]} zugeordnet; {escape(sources["cloud"])}).</p>
<p>Beide: {coverage["both_recent"]} · Nur lokal: {coverage["local_only"]} · Nur Cloud: {coverage["cloud_only"]} · Keiner: {coverage["neither"]}.
Momentaufnahme, keine Freigabe zur Cloud-Abschaltung und kein Nachweis dauerhafter Abdeckung.</p>
<table><thead><tr><th>Raum</th><th>Lokal</th><th>Cloud</th><th>Lokal minus Cloud</th></tr></thead>
<tbody>{"".join(rooms)}</tbody></table><h3>LG-Register zum Referenzzeitpunkt</h3><ul>{values}</ul></section>
<section><h2>Statusverlauf ({window})</h2>
<p>{history["observed_status_frames"]} empfangene Statusrahmen · {history["coverage_percent"]:.1f} % Abdeckung
({_number(history["coverage_seconds"],"s",3)}) · größte beobachtete Paketlücke: {_number(history["largest_gap_seconds"],"s",3)}.</p>
<p>Grün = EIN geschätzt, grau = AUS geschätzt; unbelegte Abschnitte bleiben ohne Balken.</p>
{_timeline(history)}
<table><thead><tr><th>Signal</th><th>Geschätzte EIN-Zeit in belegten Intervallen</th><th>Beobachtete Starts / Stopps</th></tr></thead>
<tbody>{"".join(summaries)}</tbody></table>
<p>{escape(history["note"])}</p><h3>Letzte beobachtete Zustandswechsel (max. 50)</h3>
<ul>{"".join(events) or "<li>Keine belegten Zustandswechsel; Lücken können Änderungen verbergen.</li>"}</ul>
</section></body></html>"""


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    parser.add_argument("capture_directory",type=Path)
    parser.add_argument("--window",choices=WINDOWS,default="24h")
    args=parser.parse_args()
    try:
        if args.snapshot.is_symlink() or not stat.S_ISREG(args.snapshot.stat().st_mode):
            raise ValueError("Reguläre lokale Kopie erforderlich")
        with args.snapshot.open("rb") as stream:
            raw=stream.read(5*1024*1024+1)
        if len(raw)>5*1024*1024:
            raise ValueError("Snapshot zu groß")
        snapshot=json.loads(raw,object_pairs_hook=unique_pairs,parse_constant=invalid_constant)
        print(render(snapshot,args.capture_directory,args.window))
    except (OSError,ValueError,TypeError,RuntimeError,OverflowError,RecursionError) as exc:
        parser.exit(2,f"Bericht nicht erstellt: {exc}\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
