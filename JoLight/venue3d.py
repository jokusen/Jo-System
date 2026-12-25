from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable, TYPE_CHECKING

if TYPE_CHECKING:
    import tkinter as tk


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def _hex(rgb: Iterable[int]) -> str:
    r, g, b = [max(0, min(255, int(x))) for x in rgb]
    return f"#{r:02x}{g:02x}{b:02x}"


def _scale_rgb(rgb: Iterable[int], factor: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, int(c * factor))) for c in rgb)  # type: ignore[return-value]


def _sub(a, b):
    return (a[0]-b[0], a[1]-b[1], a[2]-b[2])


def _dot(a, b):
    return a[0]*b[0] + a[1]*b[1] + a[2]*b[2]


def _cross(a, b):
    return (
        a[1]*b[2] - a[2]*b[1],
        a[2]*b[0] - a[0]*b[2],
        a[0]*b[1] - a[1]*b[0],
    )


def _norm(v):
    m = math.sqrt(_dot(v, v)) or 1.0
    return (v[0]/m, v[1]/m, v[2]/m)


@dataclass(slots=True)
class Camera3D:
    target: tuple[float, float, float]
    azimuth_deg: float = 90.0
    elevation_deg: float = 28.0
    distance: float = 12.0
    fov_deg: float = 52.0

    def reset_for_room(self, width: float, depth: float, height: float) -> None:
        self.target = (width/2.0, depth/2.0, max(0.7, min(height*0.28, 1.2)))
        self.azimuth_deg = 90.0
        self.elevation_deg = 28.0
        self.distance = max(8.0, max(width, depth) * 1.55)
        self.fov_deg = 52.0

    def orbit(self, dx_px: float, dy_px: float) -> None:
        self.azimuth_deg = (self.azimuth_deg - dx_px * 0.35) % 360.0
        self.elevation_deg = _clamp(self.elevation_deg + dy_px * 0.25, 6.0, 82.0)

    def zoom(self, wheel_steps: float) -> None:
        self.distance = _clamp(self.distance * (0.90 ** wheel_steps), 3.0, 45.0)

    def pan(self, dx_px: float, dy_px: float) -> None:
        # Camera-relative target pan. Scale with distance so it feels stable while zooming.
        az = math.radians(self.azimuth_deg)
        right = (-math.sin(az), math.cos(az), 0.0)
        planar_forward = (math.cos(az), math.sin(az), 0.0)
        scale = self.distance * 0.0018
        tx, ty, tz = self.target
        tx += (-dx_px * right[0] + dy_px * planar_forward[0]) * scale
        ty += (-dx_px * right[1] + dy_px * planar_forward[1]) * scale
        tz = _clamp(tz + dy_px * scale * 0.12, 0.0, 5.0)
        self.target = (tx, ty, tz)

    def position(self) -> tuple[float, float, float]:
        az = math.radians(self.azimuth_deg)
        el = math.radians(self.elevation_deg)
        horizontal = self.distance * math.cos(el)
        tx, ty, tz = self.target
        return (
            tx + horizontal * math.cos(az),
            ty + horizontal * math.sin(az),
            tz + self.distance * math.sin(el),
        )


class Projector3D:
    def __init__(self, camera: Camera3D, width: int, height: int):
        self.camera = camera
        self.width = max(20, int(width))
        self.height = max(20, int(height))
        self.cam = camera.position()
        self.forward = _norm(_sub(camera.target, self.cam))
        world_up = (0.0, 0.0, 1.0)
        self.right = _norm(_cross(self.forward, world_up))
        self.up = _cross(self.right, self.forward)
        fov = math.radians(_clamp(camera.fov_deg, 20.0, 100.0))
        self.focal = (min(self.width, self.height) * 0.5) / math.tan(fov * 0.5)

    def project(self, point: tuple[float, float, float]) -> tuple[float, float, float] | None:
        rel = _sub(point, self.cam)
        depth = _dot(rel, self.forward)
        if depth <= 0.05:
            return None
        sx = self.width/2.0 + _dot(rel, self.right) * self.focal / depth
        sy = self.height/2.0 - _dot(rel, self.up) * self.focal / depth
        return (sx, sy, depth)


class Venue3DRenderer:
    """Lightweight 3D venue viewer drawn on a Tk Canvas.

    It uses true world XYZ coordinates and perspective projection, but intentionally
    avoids a heavy OpenGL dependency. This keeps JoLight easy to install while still
    giving us an interactive spatial/digital-twin view driven by the real DMX frames.
    """

    def __init__(self, canvas: tk.Canvas, room, bind_controls: bool = True):
        self.canvas = canvas
        self.room = room
        self.camera = Camera3D((room.width/2.0, room.depth/2.0, 1.0))
        self.camera.reset_for_room(room.width, room.depth, room.height)
        self.show_grid = True
        self.show_walls = True
        self.show_labels = True
        self.show_beams = True
        self.show_targets = True
        self.show_objects = True
        self.selected_object_id = None
        self._drag = None
        self._drag_mode = "orbit"
        if bind_controls:
            self._bind()

    def set_room(self, room, reset_camera: bool = False) -> None:
        self.room = room
        if reset_camera:
            self.camera.reset_for_room(room.width, room.depth, room.height)

    def reset_camera(self) -> None:
        self.camera.reset_for_room(self.room.width, self.room.depth, self.room.height)

    def _bind(self) -> None:
        c = self.canvas
        c.bind("<ButtonPress-1>", self._press_orbit)
        c.bind("<B1-Motion>", self._drag_move)
        c.bind("<ButtonPress-3>", self._press_pan)
        c.bind("<B3-Motion>", self._drag_move)
        c.bind("<Double-Button-1>", lambda e: self.reset_camera())
        c.bind("<MouseWheel>", self._wheel)
        # Linux/X11 compatibility doesn't hurt on Windows.
        c.bind("<Button-4>", lambda e: self._wheel_steps(1.0))
        c.bind("<Button-5>", lambda e: self._wheel_steps(-1.0))

    def _press_orbit(self, event) -> None:
        self._drag = (event.x, event.y)
        self._drag_mode = "orbit"

    def _press_pan(self, event) -> None:
        self._drag = (event.x, event.y)
        self._drag_mode = "pan"

    def _drag_move(self, event) -> None:
        if self._drag is None:
            self._drag = (event.x, event.y)
            return
        x0, y0 = self._drag
        dx, dy = event.x-x0, event.y-y0
        self._drag = (event.x, event.y)
        if self._drag_mode == "pan":
            self.camera.pan(dx, dy)
        else:
            self.camera.orbit(dx, dy)

    def _wheel(self, event) -> None:
        delta = getattr(event, "delta", 0)
        self._wheel_steps(delta/120.0 if delta else 0.0)

    def _wheel_steps(self, steps: float) -> None:
        if steps:
            self.camera.zoom(steps)

    @staticmethod
    def _flat(points) -> list[float]:
        out=[]
        for p in points:
            out.extend((p[0], p[1]))
        return out

    def _project_many(self, proj: Projector3D, pts):
        out=[]
        for p in pts:
            q=proj.project(tuple(p))
            if q is None:
                return None
            out.append(q)
        return out

    def _draw_quad(self, proj: Projector3D, pts, *, fill: str, outline: str, stipple: str = "") -> None:
        q=self._project_many(proj, pts)
        if not q: return
        kw={"fill":fill,"outline":outline,"width":1}
        if stipple: kw["stipple"]=stipple
        self.canvas.create_polygon(*self._flat(q), **kw)

    def _draw_room(self, proj: Projector3D) -> None:
        c=self.canvas; r=self.room; h=r.height
        floor=[(0,0,0),(r.width,0,0),(r.width,r.depth,0),(0,r.depth,0)]
        self._draw_quad(proj, floor, fill="#17171d", outline="#72727c")

        if self.show_walls:
            # Three translucent-looking walls (stipple); leave camera-facing side open.
            walls=[
                [(0,0,0),(r.width,0,0),(r.width,0,h),(0,0,h)],
                [(0,0,0),(0,r.depth,0),(0,r.depth,h),(0,0,h)],
                [(r.width,0,0),(r.width,r.depth,0),(r.width,r.depth,h),(r.width,0,h)],
            ]
            for wall in walls:
                self._draw_quad(proj, wall, fill="#1d1d25", outline="#42424c", stipple="gray12")

        # Semantic zones on floor. Draw larger room zone first, then specific zones.
        zones=sorted(r.zones.values(), key=lambda z: z.width*z.depth, reverse=True)
        for z in zones:
            if z.name == "room":
                continue
            pts=[(z.x,z.y,.015),(z.x+z.width,z.y,.015),(z.x+z.width,z.y+z.depth,.015),(z.x,z.y+z.depth,.015)]
            fill="#292935" if z.name=="dancefloor" else "#22222a"
            self._draw_quad(proj, pts, fill=fill, outline="#595966", stipple="gray25")
            center=proj.project((z.center[0],z.center[1],.03))
            if center and self.show_labels:
                c.create_text(center[0],center[1],text=z.label,fill="#9696a4",font=("Segoe UI",9,"bold"))

        if self.show_grid:
            for x in range(0, int(math.floor(r.width))+1):
                q=self._project_many(proj, [(float(x),0,.02),(float(x),r.depth,.02)])
                if q: c.create_line(*self._flat(q),fill="#303039",width=1)
            for y in range(0, int(math.floor(r.depth))+1):
                q=self._project_many(proj, [(0,float(y),.02),(r.width,float(y),.02)])
                if q: c.create_line(*self._flat(q),fill="#303039",width=1)

        # Rigging/furniture are explicit room objects in v1.8; no implicit truss is drawn here.

    @staticmethod
    def _rotate_xy(x: float, y: float, cx: float, cy: float, deg: float):
        a=math.radians(deg); ca=math.cos(a); sa=math.sin(a)
        dx=x-cx; dy=y-cy
        return (cx+dx*ca-dy*sa, cy+dx*sa+dy*ca)

    def _object_vertices(self, obj):
        x,y,z=float(obj.x),float(obj.y),float(obj.z)
        w,d,h=max(.02,float(obj.width)),max(.02,float(obj.depth)),max(.02,float(obj.height))
        pts=[]
        for zz in (z,z+h):
            for dx,dy in ((-w/2,-d/2),(w/2,-d/2),(w/2,d/2),(-w/2,d/2)):
                rx,ry=self._rotate_xy(x+dx,y+dy,x,y,float(obj.rotation_deg))
                pts.append((rx,ry,zz))
        return pts

    def _draw_object(self, proj: Projector3D, obj) -> None:
        if not self.show_objects:
            return
        c=self.canvas; q=[proj.project(p) for p in self._object_vertices(obj)]
        if not all(q):
            return
        faces=[(0,1,2,3),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
        face_data=[]
        for face in faces:
            pts=[q[i] for i in face]; depth=sum(p[2] for p in pts)/4
            face_data.append((depth,pts))
        selected=str(obj.id)==str(self.selected_object_id)
        fill=str(obj.color or '#77777f'); outline='#ffb347' if selected else '#b4b4bc'
        # Doors stay visually open/lightweight; truss is mostly wireframe.
        typ=str(obj.type)
        for _,pts in sorted(face_data,key=lambda x:x[0],reverse=True):
            if typ=='truss':
                c.create_polygon(*self._flat(pts),fill='',outline=outline,width=2 if selected else 1)
            elif typ=='door':
                c.create_polygon(*self._flat(pts),fill=fill,outline=outline,width=2 if selected else 1,stipple='gray12')
            else:
                c.create_polygon(*self._flat(pts),fill=fill,outline=outline,width=2 if selected else 1,stipple='gray25')
        # Simple type cues improve recognition without importing 3D models.
        if typ=='truss':
            for a,b in ((0,6),(1,7),(2,4),(3,5)):
                c.create_line(q[a][0],q[a][1],q[b][0],q[b][1],fill=outline,width=1)
        elif typ=='table_round':
            center=proj.project((obj.x,obj.y,obj.z+obj.height))
            if center:
                r=max(4,min(36,18.0/max(.3,q[4][2])*10))
                c.create_oval(center[0]-r,center[1]-r*.45,center[0]+r,center[1]+r*.45,outline=outline,width=2,fill=fill,stipple='gray25')
        elif typ=='speaker':
            front=[q[i] for i in (4,5,6,7)]
            c.create_polygon(*self._flat(front),fill='#29292f',outline=outline,width=2 if selected else 1)
        center=proj.project((obj.x,obj.y,obj.z+obj.height/2))
        if center and self.show_labels:
            c.create_text(center[0],center[1]-14,text=obj.name,fill='#ffcf85' if selected else '#c7c7cf',font=('Segoe UI',8,'bold'))

    def _draw_objects(self, proj: Projector3D) -> None:
        # Objects use the same back-to-front camera space convention as faces.
        # This is center-depth ordering, not a per-pixel depth buffer.
        def depth(obj):
            center = (obj.x, obj.y, obj.z + max(.02, obj.height)/2)
            return _dot(_sub(center, proj.cam), proj.forward)
        for obj in sorted(getattr(self.room,'objects',{}).values(), key=depth, reverse=True):
            self._draw_object(proj,obj)

    @staticmethod
    def _beam_ring(target, radius: float, segments: int=14):
        tx,ty,tz=target
        return [(tx+math.cos(i*2*math.pi/segments)*radius,
                 ty+math.sin(i*2*math.pi/segments)*radius,
                 max(.012,tz+.012)) for i in range(segments)]

    def _draw_beam_cone(self, proj: Projector3D, apex, target, radius: float, rgb, intensity: float, wash: bool=False) -> None:
        if not self.show_beams or intensity <= .005:
            return
        c=self.canvas
        ring=self._beam_ring(target,max(.04,radius),16 if wash else 12)
        ap=proj.project(tuple(apex))
        if not ap: return
        col=_hex(_scale_rgb(rgb, max(.28, min(1.0, intensity+.12))))
        # Painter-sort triangular sides by depth so the cone reads as volume.
        tris=[]
        for i,p1 in enumerate(ring):
            p2=ring[(i+1)%len(ring)]
            q1=proj.project(p1); q2=proj.project(p2)
            if not q1 or not q2: continue
            depth=(ap[2]+q1[2]+q2[2])/3.0
            tris.append((depth,[ap,q1,q2]))
        for _, tri in sorted(tris, key=lambda x:x[0], reverse=True):
            c.create_polygon(*self._flat(tri),fill=col,outline="",stipple="gray25" if wash else "gray12")
        rq=[proj.project(p) for p in ring]
        if all(rq):
            c.create_polygon(*self._flat(rq),fill="",outline=col,width=2)
        tp=proj.project(tuple(target))
        if tp and self.show_targets:
            rr=4 if wash else 3
            c.create_oval(tp[0]-rr,tp[1]-rr,tp[0]+rr,tp[1]+rr,fill=col,outline="white")

    def _draw_fixture_box(self, proj: Projector3D, fixture, rgb) -> None:
        c=self.canvas
        x,y,z=fixture
        # A small world-space cuboid is much more legible than a single dot while orbiting.
        s=.11
        verts=[
            (x-s,y-s,z-s),(x+s,y-s,z-s),(x+s,y+s,z-s),(x-s,y+s,z-s),
            (x-s,y-s,z+s),(x+s,y-s,z+s),(x+s,y+s,z+s),(x-s,y+s,z+s),
        ]
        edges=[(0,1),(1,2),(2,3),(3,0),(4,5),(5,6),(6,7),(7,4),(0,4),(1,5),(2,6),(3,7)]
        q=[proj.project(p) for p in verts]
        if not all(q): return
        col=_hex(_scale_rgb(rgb,.75))
        for a,b in edges:
            c.create_line(q[a][0],q[a][1],q[b][0],q[b][1],fill="#a0a0aa",width=1)
        front=[q[4],q[5],q[6],q[7]]
        c.create_polygon(*self._flat(front),fill=col,outline="white")

    def draw(self, snapshots: list[dict], status_text: str="") -> None:
        c=self.canvas
        c.delete("all")
        w=max(20,c.winfo_width()); h=max(20,c.winfo_height())
        proj=Projector3D(self.camera,w,h)
        self._draw_room(proj)
        self._draw_objects(proj)

        # Beam volume before fixture boxes/labels.
        for s in snapshots:
            apex=tuple(s["fixture"]); rgb=tuple(s.get("rgb",(180,180,180))); intensity=float(s.get("intensity",1.0))
            target=s.get("target")
            beam_end=s.get("beam_hit_point") if s.get("beam_blocked") and s.get("beam_hit_point") else target
            if beam_end:
                self._draw_beam_cone(proj,apex,tuple(beam_end),float(s.get("beam_radius_m",.25)),rgb,intensity,s.get("kind")=="moving_wash")
                if s.get("beam_blocked"):
                    hp=proj.project(tuple(beam_end))
                    if hp:
                        c.create_line(hp[0]-7,hp[1]-7,hp[0]+7,hp[1]+7,fill="#ff5b5b",width=2)
                        c.create_line(hp[0]-7,hp[1]+7,hp[0]+7,hp[1]-7,fill="#ff5b5b",width=2)
                        if self.show_labels:
                            c.create_text(hp[0]+8,hp[1]-10,text=f"Treffer: {s.get('beam_hit_object','Objekt')}",fill="#ff9b9b",anchor='w',font=("Segoe UI",8,"bold"))
            elif s.get("kind")=="effect":
                zone=self.room.zones.get(s.get("target_zone")) or self.room.zones.get("room")
                if zone:
                    self._draw_beam_cone(proj,apex,(zone.center[0],zone.center[1],0.0),float(s.get("beam_radius_m",1.0)),rgb,intensity,True)

        for s in snapshots:
            fp=tuple(s["fixture"]); rgb=tuple(s.get("rgb",(180,180,180)))
            self._draw_fixture_box(proj,fp,rgb)
            q=proj.project(fp)
            if q and self.show_labels:
                c.create_text(q[0],q[1]-15,text=s["name"].replace(" Test",""),fill="#e4e4ea",font=("Segoe UI",8,"bold"))

        cam=self.camera
        c.create_text(12,12,anchor="nw",text="3D Virtual Venue • Linksklick ziehen = drehen • Rechtsklick ziehen = verschieben • Mausrad = Zoom • Doppelklick = Reset",fill="#e0e0e7",font=("Segoe UI",10,"bold"))
        c.create_text(12,32,anchor="nw",text=f"Kamera {cam.azimuth_deg:5.1f}° / {cam.elevation_deg:4.1f}° • Abstand {cam.distance:4.1f} m",fill="#9e9eaa",font=("Consolas",9))
        if status_text:
            c.create_text(12,h-12,anchor="sw",text=status_text,fill="#b8b8c3",font=("Segoe UI",9))
