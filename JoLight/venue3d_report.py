from __future__ import annotations

import html
import math
import re
from pathlib import Path
from .collision import first_beam_hit
from .fixtures import PROFILES
from .setup_model import load_setup_copy, profile_kind, select_virtual_setup
from .models import ShowIntent
from .spatial import RoomModel, FixtureRef, target_point
from .spatial_demo import example_room
from .spatial_planner import SpatialPlanner

from .venue3d import Camera3D, Projector3D


def _hex(rgb):
    r,g,b=[max(0,min(255,int(x))) for x in rgb]
    return f'#{r:02x}{g:02x}{b:02x}'


def _flat(points):
    return ' '.join(f'{p[0]:.1f},{p[1]:.1f}' for p in points)


def _project_poly(proj, pts):
    out=[]
    for p in pts:
        q=proj.project(tuple(p))
        if q is None:return None
        out.append(q)
    return out


def _svg(room, snaps, title, camera: Camera3D, width=700, height=470):
    proj=Projector3D(camera,width,height)
    parts=[f'<svg viewBox="0 0 {width} {height}" role="img">',
           f'<rect width="{width}" height="{height}" fill="#0d0d12"/>']
    floor=_project_poly(proj,[(0,0,0),(room.width,0,0),(room.width,room.depth,0),(0,room.depth,0)])
    if floor:parts.append(f'<polygon points="{_flat(floor)}" fill="#17171d" stroke="#777" stroke-width="2"/>')
    for z in sorted(room.zones.values(),key=lambda z:z.width*z.depth,reverse=True):
        if z.name=='room':continue
        q=_project_poly(proj,[(z.x,z.y,.02),(z.x+z.width,z.y,.02),(z.x+z.width,z.y+z.depth,.02),(z.x,z.y+z.depth,.02)])
        if q:
            fill='#292935' if z.name=='dancefloor' else '#22222a'
            parts.append(f'<polygon points="{_flat(q)}" fill="{fill}" stroke="#555"/>')
            cc=proj.project((z.center[0],z.center[1],.03))
            if cc:parts.append(f'<text x="{cc[0]:.1f}" y="{cc[1]:.1f}" fill="#aaa" font-size="11" text-anchor="middle">{html.escape(z.label)}</text>')
    # room verticals make the volume obvious
    for x,y in ((0,0),(room.width,0),(room.width,room.depth),(0,room.depth)):
        q=_project_poly(proj,[(x,y,0),(x,y,room.height)])
        if q:parts.append(f'<line x1="{q[0][0]:.1f}" y1="{q[0][1]:.1f}" x2="{q[1][0]:.1f}" y2="{q[1][1]:.1f}" stroke="#444"/>')
    # Planning objects from the editable digital twin.
    for obj in getattr(room,'objects',{}).values():
        a=math.radians(float(obj.rotation_deg)); ca=math.cos(a); sa=math.sin(a)
        def rot(dx,dy):return (obj.x+dx*ca-dy*sa,obj.y+dx*sa+dy*ca)
        top=[]
        for dx,dy in ((-obj.width/2,-obj.depth/2),(obj.width/2,-obj.depth/2),(obj.width/2,obj.depth/2),(-obj.width/2,obj.depth/2)):
            xx,yy=rot(dx,dy); top.append((xx,yy,obj.z+obj.height))
        q=_project_poly(proj,top)
        if q:
            col=obj.color if re.fullmatch(r'#[0-9a-fA-F]{6}', str(obj.color)) else '#77777f'
            op='.12' if obj.type in ('door','truss') else '.28'
            parts.append(f'<polygon points="{_flat(q)}" fill="{col}" fill-opacity="{op}" stroke="#aaa"/>')
            cc=proj.project((obj.x,obj.y,obj.z+obj.height))
            if cc:parts.append(f'<text x="{cc[0]:.1f}" y="{cc[1]-5:.1f}" fill="#bbb" font-size="8" text-anchor="middle">{html.escape(obj.name)}</text>')
    for s in snaps:
        fp=proj.project(tuple(s['fixture'])); col=_hex(s['rgb'])
        if not fp:continue
        target=s.get('beam_hit_point') if s.get('beam_blocked') and s.get('beam_hit_point') else s.get('target')
        blocked=bool(s.get('beam_blocked'))
        if not target and s.get('kind')=='effect':
            z=room.zones.get(s.get('target_zone')) or room.zones.get('room')
            if z:target=(z.center[0],z.center[1],0)
        if target:
            tp=proj.project(tuple(target))
            if tp:
                rad=max(.05,float(s.get('beam_radius_m',.25)))
                ring=[]
                for i in range(12):
                    a=2*math.pi*i/12
                    q=proj.project((target[0]+math.cos(a)*rad,target[1]+math.sin(a)*rad,.02))
                    if q:ring.append(q)
                if ring and not blocked:
                    parts.append(f'<polygon points="{fp[0]:.1f},{fp[1]:.1f} {_flat(ring)}" fill="{col}" fill-opacity=".10" stroke="none"/>')
                    parts.append(f'<polygon points="{_flat(ring)}" fill="none" stroke="{col}" stroke-width="2"/>')
                parts.append(f'<line x1="{fp[0]:.1f}" y1="{fp[1]:.1f}" x2="{tp[0]:.1f}" y2="{tp[1]:.1f}" stroke="{col}" stroke-width="3" opacity=".85"/>')
                if blocked:
                    parts.append(f'<line x1="{tp[0]-6:.1f}" y1="{tp[1]-6:.1f}" x2="{tp[0]+6:.1f}" y2="{tp[1]+6:.1f}" stroke="#ff5b5b" stroke-width="2"/><line x1="{tp[0]-6:.1f}" y1="{tp[1]+6:.1f}" x2="{tp[0]+6:.1f}" y2="{tp[1]-6:.1f}" stroke="#ff5b5b" stroke-width="2"/>')
        parts.append(f'<rect x="{fp[0]-5:.1f}" y="{fp[1]-5:.1f}" width="10" height="10" fill="{col}" stroke="#fff"/>')
        parts.append(f'<text x="{fp[0]:.1f}" y="{fp[1]-12:.1f}" fill="#ddd" font-size="9" text-anchor="middle">{html.escape(s["name"].replace(" Test",""))}</text>')
    parts.append(f'<text x="14" y="22" fill="#eee" font-size="14" font-weight="bold">{html.escape(title)}</text>')
    parts.append('</svg>')
    return ''.join(parts)


def snapshots(room: RoomModel, pattern="dancefloor_center", phase=0.0, *, patches=None):
    """Compare desired targets with the inverse of the planned normalized axes."""
    before, after = [], []
    planner = SpatialPlanner(room)
    intent = ShowIntent(position=pattern, movement=.5)
    if patches is None:
        # Legacy room-only snapshots have no patch side or enablement metadata.
        selected = [(FixtureRef(name),pose) for name,pose in room.fixtures.items()]
    else:
        selected = []
        for patch in patches:
            if not patch.enabled:
                continue
            profile = PROFILES[patch.profile]
            if not {"position.pan", "position.tilt"} <= set(profile.capabilities):
                continue
            if patch.side.lower() not in ("left", "center", "right"):
                raise ValueError("invalid moving fixture side")
            pose = room.fixtures.get(patch.name)
            if pose is None or pose.kind != profile_kind(profile):
                raise ValueError("enabled moving fixture missing compatible room pose")
            selected.append((patch,pose))
    for patch, pose in selected:
        name = patch.name
        origin = (pose.x,pose.y,pose.z)
        result = planner.apply(intent, patch, phase)
        desired = (*result.target_original_xy,0.0) if result.target_original_xy is not None else None
        actual = target_point(room, patch, {"pan":result.target_pan,"tilt":result.target_tilt}) if result.target_pan is not None and result.target_tilt is not None else None
        for items, target, color in ((before, desired, (255,160,40)), (after,actual,(40,160,255))):
            hit = first_beam_hit(room, origin, target) if target is not None else None
            items.append(dict(name=name, fixture=origin, target=target, rgb=color,
                    kind=pose.kind, beam_radius_m=pose.beam_radius_m, target_zone=pose.target_zone,
                    beam_blocked=hit is not None, beam_hit_point=hit.point if hit else None))
    return before, after


def render_report(room: RoomModel, pattern="dancefloor_center", phase=0.0, *, patches=None, scope_note=None):
    if not all(math.isfinite(v) and v>0 for v in (room.width,room.depth,room.height)):
        raise ValueError("Invalid room dimensions")
    before,after=snapshots(room,pattern,phase,patches=patches)
    if scope_note is None:
        scope_note = "Nur Raumgeometrie: ohne Patch werden alle Posen mit Seitenrolle Mitte betrachtet."
    camera=Camera3D((room.width/2,room.depth/2,1.0))
    camera.reset_for_room(room.width,room.depth,room.height)
    cards=[]
    for title,items in (("Gewünschte Ziele",before),("Modellierte Ziele nach Planung",after)):
        hits=sum(bool(x["beam_blocked"]) for x in items)
        cards.append(f"<section><h2>{title}</h2><p>{hits} geometrische Treffer, {len(items)} virtuelle Leuchten</p>{_svg(room,items,title,camera)}</section>")
    return """<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>JoLight – Virtuelle Raumplanung</title>
<style>body{font-family:system-ui,sans-serif;background:#101014;color:#eee;margin:24px}h1{margin-bottom:4px}.note{color:#bbb;max-width:1000px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(580px,100%),1fr));gap:18px}section{background:#18181e;border:1px solid #34343d;border-radius:12px;padding:14px}svg{width:100%;height:auto;border-radius:8px;background:#0d0d12}</style></head>
<body><h1>JoLight – Virtuelle Raumplanung</h1><p class="note">Lokale vereinfachte Geometrie, keine reale Lichtmessung oder Gerätefreigabe. Rot markierte Treffer sind Hindernisse; unvollständige Modelle und Kalibration können Fehler enthalten.</p><h2>""" + html.escape(room.name) + "</h2><p>Positionsmuster: " + html.escape(pattern) + "</p><p>" + html.escape(scope_note) + "</p><div class=\"grid\">" + "".join(cards) + "</div></body></html>"


def render_setup_report(setup, pattern="dancefloor_center", phase=0.0):
    lights, room, _, counts = select_virtual_setup(setup)
    note = (f'Gerätepatch aus lokaler Kopie; nur bewegliche Leuchten modelliert. '
            f'{counts["disabled"]} deaktiviert, {counts["manual_excluded"]} manuell, '
            f'{counts["lights"]-counts["moving"]} ohne Bewegungsachsen ausgeschlossen. '
            'Keine DMX-Ausgabe.')
    return render_report(room,pattern,phase,patches=lights,scope_note=note)


def main(argv=None):
    import argparse
    import sys

    parser=argparse.ArgumentParser(description="Local offline JoLight 3D HTML preview")
    source=parser.add_mutually_exclusive_group()
    source.add_argument("--room", help="Explicit trusted local room JSON; otherwise synthetic example")
    source.add_argument("--setup", help="Explicit detached combined patch and room JSON")
    parser.add_argument("--output", required=True, help="New HTML file (never overwrite)")
    parser.add_argument("--pattern",choices=("static","dancefloor_center","stage","room_wash","fan_out","cross","cross_sweep","orbit_slow","slow_fan"),default="dancefloor_center")
    parser.add_argument("--phase",type=float,default=0.0)
    args=parser.parse_args(argv)
    try:
        if not math.isfinite(args.phase):
            raise ValueError("Phase must be finite")
        if args.setup:
            document=render_setup_report(load_setup_copy(args.setup),args.pattern,args.phase)
        else:
            room=RoomModel.load(args.room) if args.room else example_room()
            document=render_report(room,args.pattern,args.phase)
        with Path(args.output).open("x", encoding="utf-8") as handle:
            handle.write(document)
        print("Created local HTML preview")
        return 0
    except (OSError,ValueError,TypeError,KeyError,OverflowError) as exc:
        print(f"Preview failed: {exc}",file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
