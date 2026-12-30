"""Interactive detached 3D room editor adapted from JoLight's RoomEditorFrame.

Uses the public room model and venue renderer. No device output, production
setup import/overwrite, or physical placement validation.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import stat
import tempfile

from .room_editor_model import RoomEditorModel, parse_room
from .setup_model import _unique_pairs, _reject_constant
from .venue3d import Projector3D, Venue3DRenderer
from .venue_objects import OBJECT_TEMPLATES


def plane_point(proj, x, y, z):
    """Original inverse perspective ray intersected with a horizontal plane."""
    nx=(x-proj.width/2)/proj.focal
    ny=-(y-proj.height/2)/proj.focal
    d=tuple(proj.forward[i]+nx*proj.right[i]+ny*proj.up[i] for i in range(3))
    length=math.sqrt(sum(v*v for v in d))
    if not length or not math.isfinite(length):
        return None
    d=tuple(v/length for v in d)
    if abs(d[2])<1e-6:
        return None
    t=(z-proj.cam[2])/d[2]
    if t<=0:
        return None
    point=(proj.cam[0]+d[0]*t,proj.cam[1]+d[1]*t,z)
    return point if all(math.isfinite(v) for v in point) else None


class RoomEditorController:
    """One undo per completed drag, with an independent transient preview."""
    def __init__(self, model, camera):
        self.model=model
        self.camera=camera
        self.selected=None
        self.preview=None
        self.step=.25
        self._drag=None
        self._orbit=None

    def press(self,x,y,width,height):
        self.cancel()
        projector=Projector3D(self.camera,width,height)
        room=self.model.room
        hits=[]
        for kind,items in (("fixture",room.fixtures),("object",room.objects)):
            for name,item in items.items():
                z=item.z+(item.height/2 if kind=="object" else 0)
                q=projector.project((item.x,item.y,z))
                if q is None:
                    continue
                distance=math.hypot(q[0]-x,q[1]-y)
                tolerance=18+(min(18,8*max(item.width,item.depth)) if kind=="object" else 0)
                if distance<=tolerance:
                    hits.append((distance,0 if kind=="fixture" else 1,q[2],kind,name,item,z))
        if not hits:
            self.selected=None
            self._orbit=(x,y)
            return
        _,_,_,kind,name,item,z=min(hits,key=lambda hit:hit[:5])
        self.selected=(kind,name)
        anchor=plane_point(projector,x,y,z)
        if anchor is not None:
            self._drag=(projector,x,y,item.x,item.y,z,anchor,self.selected,self.model.snapshot())

    def motion(self,x,y):
        if self._orbit is not None:
            ox,oy=self._orbit
            self.camera.orbit(x-ox,y-oy)
            self._orbit=(x,y)
            return
        if self._drag is None:
            return
        proj,sx,sy,ix,iy,z,anchor,selection,original=self._drag
        if self.model.snapshot()!=original:
            self.cancel()
            return
        if math.hypot(x-sx,y-sy)<2:
            self.preview=None
            return
        point=plane_point(proj,x,y,z)
        if point is None:
            self.preview=None
            return
        self.preview=self.model.moved_room(*selection,ix+point[0]-anchor[0],
                                           iy+point[1]-anchor[1],self.step)

    def release(self,x,y):
        self.motion(x,y)
        if self.preview is not None and self._drag is not None:
            kind,name=self._drag[7]
            item=(self.preview.fixtures if kind=="fixture" else self.preview.objects)[name]
            self.model.move_entity(kind,name,item.x,item.y,step=None)
        self.cancel()

    def cancel(self):
        self.preview=None
        self._drag=None
        self._orbit=None


def load_room(path):
    if not stat.S_ISREG(Path(path).lstat().st_mode):
        raise ValueError("expected regular snapshot")
    with Path(path).open("rb") as stream:
        raw=stream.read(1024*1024+1)
    if len(raw)>1024*1024:
        raise ValueError("room snapshot too large")
    return parse_room(json.loads(raw,object_pairs_hook=_unique_pairs,
                                 parse_constant=_reject_constant))


def export_room(model,path):
    """Publish a new private detached file, never overwrite a current setup."""
    path=Path(path)
    data=model.snapshot()
    parse_room(data)
    encoded=json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False).encode("utf-8")
    if len(encoded)>1024*1024:
        raise ValueError("room snapshot too large")
    temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as handle:
            temp=Path(handle.name)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temp,path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def render_editor(renderer, controller):
    room=controller.preview or controller.model.room
    renderer.set_room(room)
    selected=controller.selected
    renderer.selected_object_id=selected[1] if selected and selected[0]=="object" else None
    snapshots=[{"name":p.name,"fixture":(p.x,p.y,p.z),"kind":"fixture",
                "rgb":(255,200,90) if selected==("fixture",p.name) else (145,145,160),
                "intensity":0.0} for p in room.fixtures.values()]
    renderer.draw(snapshots,"Virtuelle Geometrie · keine Geräteausgabe")
    return room


def open_editor(model, parent=None, *, on_apply=None, on_export_setup=None):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox, simpledialog

    root=tk.Tk() if parent is None else tk.Toplevel(parent)
    root.room_model=model
    root.title("JoLight – Virtueller Raumeditor")
    root.geometry("1000x720")
    toolbar=ttk.Frame(root,padding=6)
    toolbar.pack(fill="x")
    second=ttk.Frame(root,padding=6)
    second.pack(fill="x")
    tools_row=ttk.Frame(root,padding=6)
    tools_row.pack(fill="x")
    canvas=tk.Canvas(root,bg="#0d0d12",highlightthickness=0)
    canvas.pack(fill="both",expand=True)
    label=ttk.Label(root,text="Virtuell · Linksklick ziehen: Objekt/Lampe bewegen oder Kamera drehen")
    label.pack(fill="x")
    renderer=Venue3DRenderer(canvas,model.room,bind_controls=False)
    renderer.show_beams=False
    controller=RoomEditorController(model,renderer.camera)
    snap=tk.BooleanVar(value=True)
    chosen=tk.StringVar(value=next(iter(OBJECT_TEMPLATES)))
    zone=tk.StringVar(value="room")
    zone_box=ttk.Combobox(second,textvariable=zone,state="readonly",width=15)
    zone_box.pack(side="left")
    pan_start=None
    saved_snapshot=model.snapshot()

    def draw():
        room=render_editor(renderer,controller)
        selected=controller.selected
        zone_box["values"]=tuple(room.zones)
        if zone.get() not in room.zones:
            zone.set("room")
        label.configure(text=(f"Auswahl: {selected[1]}" if selected else "Keine Auswahl")
                        +" · virtuell, keine Geräteausgabe"
                        +(" · nicht übernommen/exportiert" if model.snapshot()!=saved_snapshot else ""))

    def operation(action):
        controller.cancel()
        try:
            action()
            if controller.selected:
                kind,name=controller.selected
                current=model.room
                if name not in (current.fixtures if kind=="fixture" else current.objects):
                    controller.selected=None
        except (ValueError,OSError) as exc:
            messagebox.showerror("Raumeditor",str(exc),parent=root)
        draw()

    def object_action(method):
        if controller.selected and controller.selected[0]=="object":
            operation(lambda:method(controller.selected[1]))

    def resize():
        old=model.room
        values=[]
        for title,current in (("Breite",old.width),("Tiefe",old.depth),("Höhe",old.height)):
            value=simpledialog.askfloat("Raummaße",title+" (m)",initialvalue=current,
                                        minvalue=1,maxvalue=1000,parent=root)
            if value is None:
                return
            values.append(value)
        operation(lambda:model.resize(*values))

    def edit_form(title, fields, action, reset_camera=False):
        """One explicit apply for all fields; invalid entries leave the dialog open."""
        controller.cancel()
        win=tk.Toplevel(root)
        win.title(title)
        win.transient(root)
        win.grab_set()
        frame=ttk.Frame(win,padding=12)
        frame.pack(fill="both",expand=True)
        variables={}
        for row,(key,caption,value,choices) in enumerate(fields):
            if type(value) is bool:
                var=tk.BooleanVar(value=value)
                ttk.Checkbutton(frame,text=caption,variable=var).grid(row=row,columnspan=2,sticky="w")
            else:
                var=tk.StringVar(value=str(value))
                ttk.Label(frame,text=caption).grid(row=row,column=0,sticky="w",pady=2)
                if choices is not None:
                    widget=ttk.Combobox(frame,textvariable=var,values=choices,state="readonly")
                else:
                    widget=ttk.Entry(frame,textvariable=var)
                widget.grid(row=row,column=1,sticky="ew",pady=2)
            variables[key]=(var,value)
        status=ttk.Label(frame,wraplength=390)
        status.grid(row=len(fields),columnspan=2,sticky="w")
        def apply():
            try:
                changes={k:float(v.get()) if type(initial) in (float,int) else v.get()
                         for k,(v,initial) in variables.items()}
                action(**changes)
            except (ValueError,TypeError) as exc:
                status.configure(text=str(exc))
                return
            if reset_camera:
                renderer.set_room(model.room,reset_camera=True)
            win.destroy()
            draw()
        buttons=ttk.Frame(frame)
        buttons.grid(row=len(fields)+1,columnspan=2,sticky="e",pady=6)
        ttk.Button(buttons,text="Abbrechen",command=win.destroy).pack(side="left")
        ttk.Button(buttons,text="Übernehmen",command=apply).pack(side="left",padx=4)

    def geometry_properties(kind,identity):
        room=model.room
        if kind=="fixture":
            p=room.fixtures[identity]
            fields=[(k,caption,getattr(p,k),None) for k,caption in
                    (("x","X [m]"),("y","Y [m]"),("z","Höhe [m]"),("beam_radius_m","Strahlradius [m]"))]
            fields.append(("target_zone","Zielzone",p.target_zone,tuple(room.zones)))
        elif kind=="object":
            obj=room.objects[identity]
            fields=[(k,caption,getattr(obj,k),None) for k,caption in
                    (("name","Name"),("group","Gruppe"),("x","X [m]"),("y","Y [m]"),
                     ("z","Bodenabstand [m]"),("width","Breite [m]"),("depth","Tiefe [m]"),
                     ("height","Höhe [m]"),("rotation_deg","Drehung [°]"))]
            behaviors=tuple(dict.fromkeys((obj.light_behavior,"obstacle","target","ignore")))
            fields.append(("light_behavior","Lichtverhalten",obj.light_behavior,behaviors))
        else:
            z=room.zones[identity]
            fields=[("label","Anzeigename",z.label,None)]
            if identity!="room":
                fields += [(k,caption,getattr(z,k),None) for k,caption in
                           (("x","X [m]"),("y","Y [m]"),("width","Breite [m]"),("depth","Tiefe [m]"))]
        edit_form(f"Eigenschaften: {identity}",fields,
                  lambda **changes:model.edit_geometry(kind,identity,**changes))

    def selected_properties():
        if controller.selected:
            geometry_properties(*controller.selected)
        else:
            messagebox.showinfo("Eigenschaften","Zuerst ein Gerät oder Objekt auswählen.",parent=root)

    def room_wizard():
        r=model.room
        fields=[("width","Raumbreite [m]",r.width,None),
                ("depth","Raumtiefe [m]",r.depth,None),
                ("height","Raumhöhe [m]",r.height,None),
                ("stage_depth","Bühnen-/DJ-Tiefe [m]",max(.8,r.depth*.2),None),
                ("dance_margin","Rand links/rechts der Tanzfläche [m]",max(.5,r.width*.2),None),
                ("distribute","Geräte an der Stirnseite verteilen",False,None)]
        edit_form("Raum-Assistent: Raum, Bühne und Tanzfläche neu einrichten",fields,
                  model.room_wizard,reset_camera=True)

    def beam_check_dialog():
        from .venue_audit import analyze_room
        controller.cancel()
        try:
            result=analyze_room(model.snapshot())
        except ValueError as exc:
            messagebox.showerror("Virtuelle Beam-Prüfung",str(exc),parent=root)
            return
        win=tk.Toplevel(root)
        win.title("Virtuelle Beam-Prüfung")
        win.transient(root)
        frame=ttk.Frame(win,padding=12)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="Nur Mittellinien im Modell: keine physische Sicherheitsprüfung, "
                  "keine Gerätebewegung oder Änderung der Zielzonen.",
                  wraplength=660).pack(anchor="w",pady=(0,8))
        table=ttk.Treeview(frame,columns=("fixture","zone","status"),show="headings",height=10)
        for key,title,width in (("fixture","Gerät",160),("zone","Zielzone",110),("status","Modellergebnis",390)):
            table.heading(key,text=title)
            table.column(key,width=width)
        table.pack(fill="both",expand=True)
        labels={"not_evaluated":"Nicht auswertbar","clear_centerline":"Mittellinie frei",
                "blocked_centerline":"Mittellinie blockiert",
                "alternative_centerline":"Virtuelle Ersatz-Mittellinie gefunden"}
        for row in result["fixtures"]:
            desc=labels[row["status"]]
            if row["hit_object"] is not None:
                desc+=": "+row["hit_object"]
            table.insert("","end",values=(row["name"],row["zone"],desc))
        ttk.Label(frame,text=f'{result["moving_fixture_count"]} Moving-Posen; '
                  f'{result["other_poses_not_evaluated"]} andere nicht geprüft.').pack(anchor="w")
        ttk.Button(frame,text="Schließen",command=win.destroy).pack(anchor="e")
        draw()

    for title,action in (("Raum-Assistent",room_wizard),("Auswahl bearbeiten",selected_properties),
                         ("Zone bearbeiten",lambda:geometry_properties("zone",zone.get())),
                         ("Virtuelle Beam-Prüfung",beam_check_dialog)):
        ttk.Button(tools_row,text=title,command=action).pack(side="left",padx=2)

    def scan_import_dialog():
        controller.cancel()
        path=filedialog.askopenfilename(parent=root,title="3D-Raumscan importieren",
            filetypes=[("Raumscans","*.json *.obj *.ply"),("RoomPlan JSON","*.json"),
                       ("OBJ Mesh","*.obj"),("PLY Punktwolke","*.ply")])
        if not path:
            draw()
            return
        win=tk.Toplevel(root)
        win.title("3D-Scan importieren")
        win.transient(root)
        win.grab_set()
        frame=ttk.Frame(win,padding=14)
        frame.pack(fill="both",expand=True)
        up=tk.StringVar(value="Y")
        voxel=tk.StringVar(value="0.40")
        adopt=tk.BooleanVar(value=False)
        ttk.Label(frame,text="Hochachse").grid(row=0,column=0,sticky="w")
        ttk.Combobox(frame,textvariable=up,values=("Y","Z"),state="readonly",width=8).grid(row=0,column=1)
        ttk.Label(frame,text="Scan-Vereinfachung [m]").grid(row=1,column=0,sticky="w")
        ttk.Spinbox(frame,from_=.15,to=1.,increment=.05,textvariable=voxel,width=8).grid(row=1,column=1)
        ttk.Checkbutton(frame,text="Raumgröße aus Scan übernehmen",variable=adopt).grid(row=2,columnspan=2,sticky="w")
        ttk.Label(frame,text="Nur neue virtuelle Objekte; vorhandene Geometrie bleibt erhalten. "
                  "Tiefster Punkt wird Boden. RoomPlan verwendet seine eigene Achse.",
                  wraplength=410).grid(row=3,columnspan=2,sticky="w",pady=8)
        status=ttk.Label(frame,wraplength=410)
        status.grid(row=4,columnspan=2,sticky="w")
        prepared=None
        def settings():
            return up.get(),voxel.get(),adopt.get()
        def preview():
            nonlocal prepared
            prepared=None
            apply_button.configure(state="disabled")
            try:
                axis,step,adopt_size=settings()
                step=float(step)
                if not .15<=step<=1.:
                    raise ValueError("Vereinfachung muss zwischen 0,15 und 1 m liegen.")
                candidate=model.preview_scan(path,up_axis=axis,voxel=step,
                                             adopt_room_size=adopt_size)
                prepared=(settings(),candidate)
                w,d,h=candidate.dimensions
                status.configure(text=f"{candidate.format}: {w:.2f} × {d:.2f} × {h:.2f} m · "
                                      f"{candidate.objects} neue Flächen; keine vorhandenen gelöscht.")
                apply_button.configure(state="normal")
            except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError) as exc:
                status.configure(text=f"Vorschau fehlgeschlagen: {exc}")
        def apply():
            if prepared is None or settings()!=prepared[0]:
                status.configure(text="Einstellungen geändert; bitte Vorschau erneut prüfen.")
                apply_button.configure(state="disabled")
                return
            try:
                model.import_scan(prepared[1])
            except ValueError as exc:
                status.configure(text=str(exc))
                apply_button.configure(state="disabled")
                return
            controller.selected=None
            renderer.set_room(model.room,reset_camera=True)
            win.destroy()
            draw()
        buttons=ttk.Frame(frame)
        buttons.grid(row=5,columnspan=2,sticky="e",pady=6)
        ttk.Button(buttons,text="Abbrechen",command=win.destroy).pack(side="left")
        ttk.Button(buttons,text="Vorschau prüfen",command=preview).pack(side="left",padx=4)
        apply_button=ttk.Button(buttons,text="Importieren",command=apply,state="disabled")
        apply_button.pack(side="left")

    def export():
        nonlocal saved_snapshot
        controller.cancel()
        path=filedialog.asksaveasfilename(parent=root,defaultextension=".json",
                                          filetypes=[("Raum-Snapshot","*.json")])
        if path:
            try:
                export_room(model,path)
                saved_snapshot=model.snapshot()
            except (ValueError,OSError) as exc:
                messagebox.showerror("Raumeditor",str(exc),parent=root)
        draw()

    def apply():
        nonlocal saved_snapshot
        controller.cancel()
        snapshot=model.snapshot()
        try:
            if on_apply(snapshot):
                saved_snapshot=snapshot
        except (ValueError,OSError) as exc:
            messagebox.showerror("Raumeditor",str(exc),parent=root)
        draw()

    def export_setup():
        nonlocal saved_snapshot
        controller.cancel()
        path=filedialog.asksaveasfilename(parent=root,title="Neue kombinierte Raum-/Patch-Kopie",
            defaultextension=".json",filetypes=[("Setup-Kopie","*.json")])
        if path:
            try:
                snapshot=model.snapshot()
                on_export_setup(snapshot,path)
                saved_snapshot=snapshot
            except (ValueError,OSError) as exc:
                messagebox.showerror("Setup-Kopie",str(exc),parent=root)
        draw()

    def close():
        if model.snapshot()==saved_snapshot or messagebox.askyesno(
                "Nicht übernommen/exportiert","Änderungen ohne Übernahme oder Export verwerfen?",parent=root):
            root.destroy()

    def center():
        if controller.selected and controller.selected[0]=="fixture":
            operation(lambda:model.center_fixture(controller.selected[1],zone.get(),
                                                  .25 if snap.get() else None))

    for text,action in (("Rückgängig",lambda:operation(model.undo)),
                        ("Wiederholen",lambda:operation(model.redo)),
                        ("Raummaße",resize),
                        ("3D-Scan",scan_import_dialog),
                        ("Geräte verteilen",lambda:operation(lambda:model.auto_arrange(list(model.room.fixtures)))),
                        ("Kamera Reset",lambda:operation(renderer.reset_camera)),
                        ("Snapshot exportieren",export)):
        ttk.Button(toolbar,text=text,command=action).pack(side="left",padx=2)
    ttk.Checkbutton(toolbar,text="Rasterfang",variable=snap).pack(side="left",padx=4)
    if on_apply is not None:
        ttk.Button(tools_row,text="In diese Sitzung übernehmen",command=apply).pack(side="left",padx=2)
    if on_export_setup is not None:
        ttk.Button(tools_row,text="Setup-Kopie exportieren",command=export_setup).pack(side="left",padx=2)
    for text,action in (("+ Zone",lambda:operation(model.add_zone)),
                        ("Zone löschen",lambda:operation(lambda:model.delete_zone(zone.get()))),
                        ("Lampe zentrieren",center)):
        ttk.Button(second,text=text,command=action).pack(side="left",padx=2)
    ttk.Combobox(second,textvariable=chosen,state="readonly",
                 values=tuple(OBJECT_TEMPLATES),width=13).pack(side="left")
    for text,action in (("+ Objekt",lambda:operation(lambda:model.add_object_type(chosen.get()))),
                        ("Kopieren",lambda:object_action(model.duplicate_object)),
                        ("90°",lambda:object_action(model.rotate_object_90)),
                        ("Boden",lambda:object_action(model.object_to_floor)),
                        ("Löschen",lambda:object_action(model.delete_object))):
        ttk.Button(second,text=text,command=action).pack(side="left",padx=2)

    def press(event):
        controller.step=.25 if snap.get() else None
        controller.press(event.x,event.y,canvas.winfo_width(),canvas.winfo_height())
        draw()

    def motion(event):
        try:
            controller.motion(event.x,event.y)
        except ValueError:
            controller.cancel()
        draw()

    def release(event):
        try:
            controller.release(event.x,event.y)
        except ValueError:
            controller.cancel()
        draw()

    def right_press(event):
        nonlocal pan_start
        controller.cancel()
        pan_start=(event.x,event.y)

    def right_motion(event):
        nonlocal pan_start
        if pan_start is not None:
            renderer.camera.pan(event.x-pan_start[0],event.y-pan_start[1])
            pan_start=(event.x,event.y)
            draw()

    def right_release(_event):
        nonlocal pan_start
        pan_start=None

    def zoom(steps):
        controller.cancel()
        renderer.camera.zoom(steps)
        draw()

    canvas.bind("<ButtonPress-1>",press)
    canvas.bind("<B1-Motion>",motion)
    canvas.bind("<ButtonRelease-1>",release)
    canvas.bind("<ButtonPress-3>",right_press)
    canvas.bind("<B3-Motion>",right_motion)
    canvas.bind("<ButtonRelease-3>",right_release)
    canvas.bind("<MouseWheel>",lambda e:zoom(e.delta/120))
    canvas.bind("<Button-4>",lambda e:zoom(1))
    canvas.bind("<Button-5>",lambda e:zoom(-1))
    canvas.bind("<Configure>",lambda e:draw())
    root.bind("<Escape>",lambda e:operation(controller.cancel))
    root.protocol("WM_DELETE_WINDOW",close)
    draw()
    if parent is None:
        root.mainloop()
    return root


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("room",type=Path)
    args=parser.parse_args(argv)
    try:
        model=RoomEditorModel(load_room(args.room))
    except (OSError,ValueError,RecursionError):
        parser.error("invalid or inaccessible detached room snapshot")
    open_editor(model)


if __name__=="__main__":
    main()
