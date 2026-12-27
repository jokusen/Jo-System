"""Static room and beam-centerline audit from JoLight's beam/object reports.

Only detached virtual geometry, no device output or safety clearance.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import os
import stat
import sys

from .avoidance import find_clear_target
from .collision import first_beam_hit
from .room_editor_model import parse_room
from .setup_model import _unique_pairs, _reject_constant
from .venue_objects import OBJECT_TEMPLATES

MAX_INPUT = 1024 * 1024
NON_BLOCKING = frozenset(("ignore", "target", "target_surface", "zielflaeche"))
BEHAVIORS = NON_BLOCKING | {"obstacle"}


def analyze_room(raw: dict) -> dict:
    room = parse_room(raw)
    moving = [pose for pose in room.fixtures.values() if pose.kind.startswith("moving")]
    # Bound the nested geometric search for explicitly provided snapshots.
    if len(moving) * max(1, len(room.objects)) > 4096:
        raise ValueError("room exceeds static audit size")
    objects = []
    for obj in room.objects.values():
        behavior = obj.light_behavior.lower()
        if behavior not in BEHAVIORS:
            raise ValueError("unknown object light behavior")
        template = OBJECT_TEMPLATES.get(obj.type)
        objects.append({
            "name": obj.name, "group": obj.group, "type": obj.type,
            "template": template.label if template else None,
            "declared_behavior": obj.light_behavior,
            "beam_blocking": obj.beam_blocking,
            "effective_blocking": obj.beam_blocking and behavior not in NON_BLOCKING,
            "position": (obj.x, obj.y, obj.z), "rotation_deg": obj.rotation_deg,
            "z_range": (obj.z, obj.z + obj.height),
        })
    rows = []
    for pose in moving:
        zone = room.zones[pose.target_zone]  # never silently fall back to another zone
        desired = zone.center
        origin = (pose.x, pose.y, pose.z)
        result = {"name": pose.name, "zone": zone.name, "desired": desired,
                  "candidate": None, "hit_object": None, "status": "not_evaluated"}
        if math.dist(origin, (*desired, 0.0)) <= 1e-8:
            rows.append(result)
            continue
        hit = first_beam_hit(room, origin, (*desired, 0.0))
        if hit is None:
            result["status"] = "clear_centerline"
        else:
            result["hit_object"] = hit.object_name
            # Reuse the original bounded replacement search, no second planner.
            radius = min(1.6, max(zone.width, zone.depth) * .38)
            resolved, _, changed = find_clear_target(room, origin, desired, zone, max_radius=radius)
            result["status"] = "blocked_centerline"
            if changed and zone.contains(*resolved) and math.dist(desired, resolved) <= radius + 1e-9:
                if math.dist(origin, (*resolved, 0.0)) > 1e-8 and first_beam_hit(room, origin, (*resolved, 0.0)) is None:
                    result["status"] = "alternative_centerline"
                    result["candidate"] = resolved
        rows.append(result)
    return {
        "room": room.name, "fixtures": rows, "objects": objects,
        "moving_fixture_count": len(moving),
        "other_poses_not_evaluated": len(room.fixtures) - len(moving),
        "physical_clearance_verified": False, "hardware_output": False,
    }


def _cell(value) -> str:
    return "<td>" + html.escape(str(value)) + "</td>"


def _table(headers, rows) -> str:
    head = "".join("<th>" + html.escape(x) + "</th>" for x in headers)
    body = "".join("<tr>" + "".join(_cell(x) for x in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def render_report(raw: dict) -> str:
    result = analyze_room(raw)
    labels = {
        "not_evaluated": "Nicht auswertbare Strecke",
        "clear_centerline": "Mittellinie frei im Modell",
        "blocked_centerline": "Mittellinie blockiert; kein Ersatz gefunden",
        "alternative_centerline": "Virtuelle Ersatz-Mittellinie gefunden",
    }
    beam_rows = []
    for row in result["fixtures"]:
        text = labels[row["status"]]
        if row["hit_object"] is not None:
            text += ": " + row["hit_object"]
        if row["candidate"] is not None:
            text += " → (%.2f, %.2f) m" % tuple(row["candidate"])
        beam_rows.append((row["name"], row["zone"], "%.2f, %.2f m" % tuple(row["desired"]), text))
    object_rows = [
        (o["name"], o["type"], o["template"] or "Kein Standardtyp",
         o["group"], o["declared_behavior"], "Ja" if o["beam_blocking"] else "Nein",
         "Ja" if o["effective_blocking"] else "Nein",
         "%.2f, %.2f, %.2f m" % o["position"], "%.0f°" % o["rotation_deg"],
         "%.2f–%.2f m" % o["z_range"]) for o in result["objects"]
    ]
    templates = [(t.label, t.description, t.group,
                  "Hindernis" if t.beam_blocking else "Ignorieren",
                  "%.2f × %.2f × %.2f m" % (t.width, t.depth, t.height))
                 for t in OBJECT_TEMPLATES.values()]
    return (
        '<!doctype html><html lang="de"><meta charset="utf-8"><title>JoLight – Raumprüfung</title>'
        '<style>body{font-family:Segoe UI,Arial;background:#111;color:#eee;margin:28px;max-width:1200px}'
        'section{background:#1b1b22;padding:18px;border:1px solid #383842;border-radius:12px;margin:16px 0;overflow:auto}'
        'table{width:100%;border-collapse:collapse}th,td{padding:9px;border-bottom:1px solid #383842;text-align:left}</style>'
        '<body><h1>JoLight – statische Raumprüfung</h1><p>Modell: ' + html.escape(result["room"]) + '</p>'
        '<p><strong>Keine physische Sicherheitsprüfung.</strong> Ausschließlich Mittellinie auf den Bodenpunkt der Zielzone. '
        'Objekte am Strahlursprung werden vom vorhandenen Geometriemodell ignoriert; kein Strahlvolumen, '
        'keine tatsächliche Gerätebewegung, kein Rigging-, Augen- oder Personenschutznachweis. '
        'Andere Positionen oder nicht modellierte Objekte werden nicht geprüft.</p>'
        '<section><h2>Moving Lights → Zielzonen</h2>' +
        _table(("Gerät", "Zielzone", "Mitte", "Modellergebnis"), beam_rows) +
        f'<p>{result["moving_fixture_count"]} Moving-Posen; {result["other_poses_not_evaluated"]} andere nicht geprüft.</p></section>'
        '<section><h2>Raumobjekte</h2>' +
        _table(("Name", "Typ", "Vorlage", "Gruppe", "Lichtverhalten", "Blockierflag",
                "Effektiv blockierend", "X / Y / Z", "Drehung", "Z-Bereich"), object_rows) +
        '</section><section><h2>Objektbibliothek</h2>' +
        _table(("Objekt", "Verwendung", "Standardgruppe", "Lichtverhalten", "Standardgröße"), templates) +
        '</section></body></html>'
    )


def main(argv: list[str] | None = None) -> int:
    arg = argparse.ArgumentParser(description="Static private room audit (HTML to stdout)")
    arg.add_argument("room")
    args = arg.parse_args(argv)
    try:
        # Only the explicitly supplied regular snapshot, not an active setup.
        fd = os.open(args.room, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("invalid input")
            data = stream.read(MAX_INPUT + 1)
        if len(data) > MAX_INPUT:
            raise ValueError("snapshot too large")
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
        print(render_report(raw))
    except (ValueError, KeyError, TypeError, OSError):
        print("Invalid or unavailable detached room snapshot", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
