"""Standalone, detached adaptation of the existing JoLight PatchEditor."""
from __future__ import annotations
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
try:
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
except ImportError:
    tk = None

from .setup_model import SetupDocument, DEFAULT_ROLES, role_label, _unique_pairs, _reject_constant


class EditableSetup(SetupDocument):
    """Edit a detached plan using the established patch-validation model."""

    def __init__(self, patch_raw, room_raw):
        super().__init__(patch_raw, room_raw)
        self.room_raw = deepcopy(room_raw)

    @property
    def fixtures(self):
        return deepcopy(self._fixtures)

    @property
    def poses(self):
        return deepcopy(self._poses)

    def duplicate_fixture(self, old):
        rows = [r for r in self._fixtures if r["name"] == old]
        if len(rows) != 1:
            raise ValueError("unknown fixture")
        item = deepcopy(rows[0])
        occupied = {r["name"] for r in self._fixtures} | set(self._poses)
        for n in range(1, 1026):
            suffix = " Kopie" + (f" {n}" if n > 1 else "")
            name = old[:160-len(suffix)].rstrip() + suffix
            if name not in occupied:
                break
        else:
            raise ValueError("no unique copy name")
        item["name"] = name
        # A new physical fixture must not inherit the original instance ID.
        item.pop("device_instance_id", None)
        item["address"] = self.next_free_address(item["profile"], item.get("universe", 1))
        pose = deepcopy(self._poses.get(old))
        if pose is not None:
            pose["name"] = name
        self.upsert_fixture(item, pose=pose)
        return name

    def delete_fixture(self, name):
        rows = [r for r in self._fixtures if r["name"] != name]
        if len(rows) != len(self._fixtures)-1:
            raise ValueError("unknown fixture")
        self._patches(rows)
        poses = deepcopy(self._poses)
        poses.pop(name, None)
        self._fixtures, self._poses = rows, poses


def load_setup(path):
    with Path(path).open("rb") as f:
        data = f.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError("snapshot too large")
    raw = json.loads(data, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
    if not isinstance(raw, dict) or set(raw) - {"patch", "room", "suggest_profile"} or not {"patch", "room"} <= set(raw):
        raise ValueError("expected patch and room")
    return EditableSetup(raw["patch"], raw["room"])


def write_preview(doc, path):
    """Create one new report file, never overwrite a plan or device config."""
    data = json.dumps(doc.report(), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if len(data.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("preview too large")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(data)



class ProfileImportWindow(tk.Toplevel if tk is not None else object):
    """Review imported modes; no access to the active fixture registry."""
    def __init__(self,parent,profiles):
        super().__init__(parent)
        self.profiles=tuple(profiles)
        self.title("JoLight – Profilimport (ungeprüfte Vorschau)")
        self.geometry("760x580")
        self.minsize(540,360)
        top=ttk.Frame(self,padding=10)
        top.pack(fill="x")
        ttk.Label(top,text="Lokale, ungeprüfte Geräteprofile · deaktiviert · keine Registrierung",
                  wraplength=680).pack(anchor="w")
        self.mode_box=ttk.Combobox(top,state="readonly",
            values=tuple(f"{p.name} · {p.mode or 'Standard'} · {p.channels} Ch" for p in self.profiles))
        self.mode_box.pack(fill="x",pady=6)
        self.mode_box.bind("<<ComboboxSelected>>",self._show)
        body=ttk.Frame(self,padding=(10,0,10,6));body.pack(fill="both",expand=True)
        self.preview=tk.Text(body,wrap="word",state="disabled")
        scroll=ttk.Scrollbar(body,orient="vertical",command=self.preview.yview)
        self.preview.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y");self.preview.pack(side="left",fill="both",expand=True)
        buttons=ttk.Frame(self,padding=10);buttons.pack(fill="x")
        self.export_button=ttk.Button(buttons,text="Gewählten Modus exportieren",command=self.export_mode)
        self.export_button.pack(side="left")
        ttk.Button(buttons,text="Alle Modi als HTML-Bericht",command=self.export_report).pack(side="left",padx=6)
        ttk.Button(buttons,text="Schließen",command=self.destroy).pack(side="right")
        self.status=ttk.Label(self,text="",padding=6,wraplength=680);self.status.pack(fill="x")
        self.mode_box.current(0)
        self._show()

    def _show(self,_event=None):
        p=self.profiles[self.mode_box.current()]
        # Display the original parsed mapping, defaults and warnings as unverified.
        self.preview.configure(state="normal");self.preview.delete("1.0","end")
        self.preview.insert("1.0",json.dumps(p.as_json(),ensure_ascii=False,allow_nan=False,indent=2))
        self.preview.configure(state="disabled")

    def export_mode(self):
        from .fixture_import import write_imported_profile
        directory=filedialog.askdirectory(parent=self,title="Vorhandener Ordner für deaktivierte Profilvorschau")
        if not directory:
            return False
        try:
            write_imported_profile(self.profiles[self.mode_box.current()],directory)
            self.status.configure(text="Neue deaktivierte Profilvorschau gespeichert. Nicht registriert.")
            return True
        except (OSError,ValueError,TypeError) as exc:
            messagebox.showerror("Profilvorschau",str(exc),parent=self)
            return False

    def export_report(self):
        from .fixture_import import write_import_report
        path=filedialog.asksaveasfilename(parent=self,title="Neuer lokaler Bericht",
            defaultextension=".html",filetypes=[("HTML","*.html")])
        if not path:
            return False
        try:
            write_import_report(self.profiles,path)
            self.status.configure(text="Neuer lokaler HTML-Bericht gespeichert.")
            return True
        except (OSError,ValueError,TypeError) as exc:
            messagebox.showerror("Profilvorschau",str(exc),parent=self)
            return False


class PatchEditor(tk.Toplevel if tk is not None else object):
    def __init__(self, parent, document):
        if tk is None:
            raise RuntimeError("Tkinter unavailable")
        super().__init__(parent)
        self.title('JoLight – Patch & Geräte (Offline-Vorschau)'); self.geometry('1180x720'); self.minsize(980,620)
        self.doc = document
        self.import_window=None
        self.profile_map = {r["key"]: r for r in self.doc.profile_rows()}
        self._build(); self.refresh_all()

    def _build(self):
        top=ttk.Frame(self,padding=10); top.pack(fill='x')
        ttk.Label(top,text='Patch & Geräte',font=('Segoe UI',18,'bold')).pack(side='left')
        ttk.Label(top,text='Fixture-Profil → Rolle → DMX → Raumposition',font=('Segoe UI',10)).pack(side='left',padx=12,pady=(5,0))
        ttk.Label(top,text='Offline · keine DMX-Ausgabe').pack(side='right')
        pan=ttk.Panedwindow(self,orient='horizontal'); pan.pack(fill='both',expand=True,padx=10,pady=(0,8))
        left=ttk.LabelFrame(pan,text='Gerätebibliothek',padding=8); right=ttk.LabelFrame(pan,text='Aktueller Patch',padding=8)
        pan.add(left,weight=2); pan.add(right,weight=3)
        self.profiles=ttk.Treeview(left,columns=('name','ch','caps'),show='headings',height=18)
        for c,t,w in [('name','Profil',220),('ch','Ch',45),('caps','Capabilities',260)]: self.profiles.heading(c,text=t); self.profiles.column(c,width=w,anchor='w')
        self.profiles.pack(fill='both',expand=True)
        self.profile_info=tk.Text(left,height=8,wrap='word',state='disabled',font=('Consolas',9)); self.profile_info.pack(fill='x',pady=(7,0)); self.profiles.bind('<<TreeviewSelect>>',self._profile_selected)
        ttk.Button(left,text="Profil importieren (Vorschau)",command=self.import_profile).pack(anchor="w",pady=(4,0))
        cols=('name','profile','roles','dmx','zone')
        self.patch=ttk.Treeview(right,columns=cols,show='headings',height=18)
        for c,t,w in [('name','Fixture',180),('profile','Profil',135),('roles','Rollen',220),('dmx','DMX',75),('zone','Zielzone',90)]: self.patch.heading(c,text=t); self.patch.column(c,width=w,anchor='w')
        self.patch.pack(fill='both',expand=True); self.patch.bind('<Double-1>',lambda e:self.edit_fixture())
        br=ttk.Frame(right); br.pack(fill='x',pady=(8,0))
        ttk.Button(br,text='Hinzufügen',command=self.add_fixture).pack(side='left')
        ttk.Button(br,text='Bearbeiten',command=self.edit_fixture).pack(side='left',padx=5)
        ttk.Button(br,text='Duplizieren',command=self.duplicate_fixture).pack(side='left')
        ttk.Button(br,text='Entfernen',command=self.delete_fixture).pack(side='left',padx=5)
        bottom=ttk.Frame(self,padding=10); bottom.pack(fill='x')
        self.status=ttk.Label(bottom,text=''); self.status.pack(side='left')
        ttk.Button(bottom,text='Schließen',command=self.destroy).pack(side='right')
        ttk.Button(bottom,text='Vorschau exportieren',command=self.save).pack(side='right',padx=6)

    def import_profile(self,path=None):
        from .fixture_import import import_fixture_file
        if path is None:
            path=filedialog.askopenfilename(parent=self,title="Lokales Fixture-Profil prüfen",
                filetypes=[("Fixture-Profile",("*.qxf","*.gdtf","*.json")),("Alle Dateien","*")])
        if not path:
            return None
        try:
            profiles=import_fixture_file(path)
            if not 1<=len(profiles)<=32:
                raise ValueError("Keine oder zu viele importierbare Modi")
            # Validate the chosen content before replacing the prior review window.
            if self.import_window is not None and self.import_window.winfo_exists():
                self.import_window.destroy()
            self.import_window=ProfileImportWindow(self,profiles)
            return self.import_window
        except (ValueError,OSError,TypeError,RuntimeError,RecursionError) as exc:
            messagebox.showerror("Profilimport",str(exc),parent=self)
            return None

    def refresh_all(self):
        for t in (self.profiles,self.patch): t.delete(*t.get_children())
        for r in self.doc.profile_rows(): self.profiles.insert('', 'end', iid=r['key'], values=(r['name'],r['channels'],', '.join(r['capabilities'])))
        for i,x in enumerate(self.doc.fixtures):
            roles=x.get('roles',['partylicht']); roles=[roles] if isinstance(roles,str) else roles
            self.patch.insert('', 'end', iid=str(i), values=(x['name'],x['profile'],', '.join(role_label(r) for r in roles),f"U{int(x.get('universe',1))} {int(x['address']):03d}",self.doc.poses.get(x['name'],{}).get('target_zone','—')))
        self.status.config(text=f"{len(self.doc.fixtures)} Fixtures • {len(self.profile_map)} Profile")

    def _profile_selected(self,_=None):
        sel=self.profiles.selection()
        if not sel:return
        p = self.profile_map[sel[0]]
        text = f"{p['name']}\nKey: {p['key']}\nKanäle: {p['channels']}\nCapabilities: {', '.join(p['capabilities']) or '—'}\n"
        self.profile_info.config(state='normal'); self.profile_info.delete('1.0','end'); self.profile_info.insert('1.0',text); self.profile_info.config(state='disabled')

    def _selected_patch(self):
        s=self.patch.selection(); return int(s[0]) if s else None
    def add_fixture(self): self._fixture_dialog(None)
    def edit_fixture(self):
        i=self._selected_patch()
        if i is not None:self._fixture_dialog(i)
    def duplicate_fixture(self):
        i=self._selected_patch()
        if i is None:return
        try:
            self.doc.duplicate_fixture(self.doc.fixtures[i]["name"])
            self.refresh_all()
        except ValueError as exc:
            messagebox.showerror("Duplizieren", str(exc), parent=self)
    def delete_fixture(self):
        i=self._selected_patch()
        if i is None:return
        n=self.doc.fixtures[i]['name']
        if messagebox.askyesno('Entfernen',f'{n} aus dem Offline-Entwurf entfernen?',parent=self): self.doc.delete_fixture(n); self.refresh_all()

    def _fixture_dialog(self,index):
        old=dict(self.doc.fixtures[index]) if index is not None else None
        pose0=dict(self.doc.poses.get(old['name'],{})) if old else {}
        room = self.doc.room_raw.get('room', {})
        width = room.get('width', 8) if isinstance(room, dict) else 8
        if type(width) not in (int, float) or not 0 < width <= 20000:
            width = 8
        win=tk.Toplevel(self); win.title('Fixture bearbeiten' if old else 'Fixture hinzufügen'); win.geometry('700x760'); win.transient(self); win.grab_set()
        frm=ttk.Frame(win,padding=12); frm.pack(fill='both',expand=True)
        vars={
            'name':tk.StringVar(value=old['name'] if old else 'Neues Fixture'),
            'profile':tk.StringVar(value=old['profile'] if old else next(iter(self.profile_map))),
            'universe':tk.IntVar(value=int(old.get('universe',1)) if old else 1),
            'address':tk.IntVar(value=int(old['address']) if old else 1),
            'side':tk.StringVar(value=old.get('side','center') if old else 'center'),
            'zone':tk.StringVar(value=old.get('zone','main') if old else 'main'),
            'place':tk.BooleanVar(value=bool(pose0)),
            'target_zone':tk.StringVar(value=pose0.get('target_zone','dancefloor' if 'dancefloor' in self.doc.zones else self.doc.zones[0])),
            'x':tk.DoubleVar(value=float(pose0.get('x',width/2))),
            'y':tk.DoubleVar(value=float(pose0.get('y',0.5))), 'z':tk.DoubleVar(value=float(pose0.get('z',2.5))),
            'beam':tk.DoubleVar(value=float(pose0.get('beam_radius_m',0.4))),
            'invert_pan':tk.BooleanVar(value=bool(old.get('invert_pan',False)) if old else False),
            'invert_tilt':tk.BooleanVar(value=bool(old.get('invert_tilt',False)) if old else False),
            'enabled':tk.BooleanVar(value=bool(old.get('enabled',True)) if old else True),
            'home_pan':tk.DoubleVar(value=float(old.get('home_pan',0.5)) if old else 0.5),
            'home_tilt':tk.DoubleVar(value=float(old.get('home_tilt',0.5)) if old else 0.5),
            'pan_gain':tk.DoubleVar(value=float(pose0.get('pan_gain',1.0))),
            'tilt_gain':tk.DoubleVar(value=float(pose0.get('tilt_gain',1.0))),
        }
        row=0
        def field(label,widget):
            nonlocal row; ttk.Label(frm,text=label).grid(row=row,column=0,sticky='w',pady=4); widget.grid(row=row,column=1,sticky='ew',pady=4); row+=1
        field('Name',ttk.Entry(frm,textvariable=vars['name']))
        prof=ttk.Combobox(frm,textvariable=vars['profile'],values=sorted(self.profile_map),state='readonly'); field('Geräteprofil',prof)
        field('Universe',ttk.Spinbox(frm,from_=1,to=1,textvariable=vars['universe'],state='readonly'))
        ar=ttk.Frame(frm); ttk.Spinbox(ar,from_=1,to=512,textvariable=vars['address'],width=10).pack(side='left'); ttk.Button(ar,text='Nächste freie',command=lambda:self._auto_addr(vars,old)).pack(side='left',padx=6); field('DMX-Adresse',ar)
        field('Seite',ttk.Combobox(frm,textvariable=vars['side'],values=['left','center','right'],state='readonly'))
        field('Logische Zone',ttk.Entry(frm,textvariable=vars['zone']))
        ttk.Separator(frm).grid(row=row,column=0,columnspan=2,sticky='ew',pady=8); row+=1
        ttk.Label(frm,text='Rollen',font=('Segoe UI',10,'bold')).grid(row=row,column=0,sticky='nw'); rolef=ttk.Frame(frm); rolef.grid(row=row,column=1,sticky='ew'); row+=1
        raw_roles=(old.get('roles',['partylicht']) if old else ['partylicht']); raw_roles=[raw_roles] if isinstance(raw_roles,str) else raw_roles
        selected=set(raw_roles); rolevars={}
        for j,r in enumerate(dict.fromkeys((*DEFAULT_ROLES, *raw_roles))):
            v=tk.BooleanVar(value=r in selected); rolevars[r]=v; ttk.Checkbutton(rolef,text=role_label(r),variable=v).grid(row=j//3,column=j%3,sticky='w',padx=3)
        ttk.Separator(frm).grid(row=row,column=0,columnspan=2,sticky='ew',pady=8); row+=1
        field('Raumposition', ttk.Checkbutton(frm, text='Raumposition festlegen', variable=vars['place'], state='disabled' if pose0 else 'normal'))
        field('Zielzone im Raum',ttk.Combobox(frm,textvariable=vars['target_zone'],values=self.doc.zones,state='readonly'))
        pos=ttk.Frame(frm)
        for lab,key in [('X','x'),('Y','y'),('Z','z')]: ttk.Label(pos,text=lab).pack(side='left'); ttk.Entry(pos,textvariable=vars[key],width=7).pack(side='left',padx=(2,8))
        field('Position [m]',pos); field('Beam-Radius [m]',ttk.Entry(frm,textvariable=vars['beam']))
        home=ttk.Frame(frm)
        ttk.Label(home,text='Pan').pack(side='left'); ttk.Entry(home,textvariable=vars['home_pan'],width=7).pack(side='left',padx=(2,8)); ttk.Label(home,text='Tilt').pack(side='left'); ttk.Entry(home,textvariable=vars['home_tilt'],width=7).pack(side='left',padx=(2,8))
        field('Home-Position 0..1',home)
        gain=ttk.Frame(frm)
        ttk.Label(gain,text='Pan').pack(side='left'); ttk.Entry(gain,textvariable=vars['pan_gain'],width=7).pack(side='left',padx=(2,8)); ttk.Label(gain,text='Tilt').pack(side='left'); ttk.Entry(gain,textvariable=vars['tilt_gain'],width=7).pack(side='left',padx=(2,8))
        field('Show-Bewegungsweite',gain)
        checks=ttk.Frame(frm); ttk.Checkbutton(checks,text='Pan invertieren',variable=vars['invert_pan']).pack(side='left'); ttk.Checkbutton(checks,text='Tilt invertieren',variable=vars['invert_tilt']).pack(side='left',padx=8); ttk.Checkbutton(checks,text='aktiv',variable=vars['enabled']).pack(side='left'); field('Optionen',checks)
        frm.columnconfigure(1,weight=1)
        bf=ttk.Frame(frm); bf.grid(row=row,column=0,columnspan=2,sticky='e',pady=12)
        ttk.Button(bf,text='Abbrechen',command=win.destroy).pack(side='right')
        def apply():
            try:
                roles=[r for r,v in rolevars.items() if v.get()] or ['partylicht']; pk=vars['profile'].get(); name=vars['name'].get().strip()
                hp=float(vars['home_pan'].get()); ht=float(vars['home_tilt'].get())
                item=deepcopy(old or {}) | {'name':name,'profile':pk,'address':int(vars['address'].get()),'universe':int(vars['universe'].get()),'side':vars['side'].get(),'zone':vars['zone'].get().strip() or 'main','roles':roles,'enabled':bool(vars['enabled'].get()),'home_pan':hp,'home_tilt':ht}
                item['invert_pan']=bool(vars['invert_pan'].get())
                item['invert_tilt']=bool(vars['invert_tilt'].get())
                pose = None
                if vars['place'].get():
                    p=self.profile_map[pk]; pose={'name':name,'kind':p['kind'],'x':float(vars['x'].get()),'y':float(vars['y'].get()),'z':float(vars['z'].get()),'target_zone':vars['target_zone'].get(),'beam_radius_m':float(vars['beam'].get())}
                    if 'position.pan' in p['capabilities'] or 'position.tilt' in p['capabilities']:
                        pose.update(pan_center=float(pose0.get('pan_center',0.5)),tilt_center=float(pose0.get('tilt_center',0.5)),pan_span_m=float(pose0.get('pan_span_m',8.0)),tilt_span_m=float(pose0.get('tilt_span_m',7.0)),pan_gain=float(vars['pan_gain'].get()),tilt_gain=float(vars['tilt_gain'].get()))
                self.doc.upsert_fixture(item,old_name=old['name'] if old else None,pose=pose)
                self.refresh_all();win.destroy()
            except Exception as exc:messagebox.showerror('Fixture',str(exc),parent=win)
        ttk.Button(bf,text='Übernehmen',command=apply).pack(side='right',padx=6)

    def _auto_addr(self,vars,old):
        try:vars['address'].set(self.doc.next_free_address(vars['profile'].get(),int(vars['universe'].get()),old['name'] if old else None))
        except Exception as exc:messagebox.showerror('DMX',str(exc),parent=self)

    def save(self):
        path = filedialog.asksaveasfilename(parent=self, title="Neue private Vorschau exportieren",
                                            defaultextension=".json", filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            write_preview(self.doc, path)
            messagebox.showinfo("Offline-Vorschau", "Neuer Prüfbericht erstellt. Keine Konfiguration geändert.", parent=self)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Export fehlgeschlagen", str(exc), parent=self)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", nargs="?", type=Path, help="trusted private copy of patch and room")
    args = parser.parse_args(argv)
    try:
        doc = load_setup(args.snapshot) if args.snapshot else EditableSetup(
            {"fixtures": [{"name": "Demo Spot", "profile": "spotone_11", "address": 1}]},
            {"fixtures": [{"name": "Demo Spot", "x": 1, "y": 2, "z": 2.5}],
             "zones": [{"name": "room"}]})
        if tk is None:
            raise ValueError("Tkinter unavailable")
        root = tk.Tk()
        root.withdraw()
        editor = PatchEditor(root, doc)
        root.wait_window(editor)
        root.destroy()
        return 0
    except (OSError, ValueError, UnicodeError, RecursionError) as exc:
        print(f"Offline patch editor unavailable: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        if tk is not None and isinstance(exc, tk.TclError):
            print("Offline patch editor requires a graphical desktop.", file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    raise SystemExit(main())
