"""Original JoLight desktop shell integrated with the public local modules.

Startup is silent. The single desktop session owns show, audio and output;
physical Art-Net requires a copied setup, fixed local route and explicit arming.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from .desktop_session import DesktopSession, ArtNetRoute, load_desktop_setup, write_setup_copy
from .patch_editor import PatchEditor, EditableSetup
from .setup_model import role_label
from .room_editor_model import RoomEditorModel, parse_room
from .simulator import example_setup

class JoLightApp(tk.Tk):
    def __init__(self, session: DesktopSession):
        if not isinstance(session,DesktopSession):
            raise TypeError("explicit DesktopSession required")
        super().__init__()
        self.session=session
        self.engine=session.engine
        self.audio=session.audio
        self.taste=session.taste
        self.patches=self.engine.patches
        self.room=self.engine.room
        self.title("JoLight AI · Desktop")
        self.update_idletasks()
        sw,sh=self.winfo_screenwidth(),self.winfo_screenheight()
        w=min(1180,max(640,int(sw*.92)),sw)
        h=min(760,max(480,int(sh*.84)),sh)
        self.geometry(f"{w}x{h}+{max(0,(sw-w)//2)}+{max(0,(sh-h)//3)}")
        self.minsize(min(820,w),min(560,h))
        self._closed=False
        self._after_id=None
        self._beat_flash_until=0.
        self._last_feature_stamp=None
        self._last_status=None
        self._audio_source_map={}
        self._job=None
        self._job_path=None
        self._vision_window=None
        self._music_window=None
        self._build_ui()
        self.session.start()
        self._refresh_output_badge()
        self.protocol("WM_DELETE_WINDOW",self.on_close)
        self._after_id=self.after(33,self._ui_tick)

    def _build_ui(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        # Slightly tighter defaults make the UI usable on 1366x768 notebooks
        # without shrinking normal text to unreadable sizes.
        style.configure("Compact.TLabelframe", padding=7)
        style.configure("Compact.TButton", padding=(7, 3))

        top = ttk.Frame(self, padding=(12, 9))
        top.pack(fill="x")
        titlebox = ttk.Frame(top)
        titlebox.pack(side="left", fill="x", expand=True)
        ttk.Label(titlebox, text="JoLight AI", font=("Segoe UI", 20, "bold")).pack(side="left")
        ttk.Label(
            titlebox,
            text="Lokale Steuerung · explizite Ausgabe",
            font=("Segoe UI", 9),
        ).pack(side="left", padx=12, pady=(7, 0))
        self.output_badge = tk.Label(top, text="OUTPUT AUS", bg="#444", fg="white", padx=12, pady=5)
        self.output_badge.pack(side="right")
        ttk.Button(top, text="Einrichten / Hilfe", command=self.open_getting_started).pack(side="right", padx=(0, 8))
        ttk.Button(top, text="Daten & Status", command=self.open_report_sync_status).pack(side="right", padx=(0, 8))

        # The central working area can grow/shrink independently.  Master, haze
        # and blackout are deliberately outside this pane so safety controls are
        # never pushed below the bottom edge of a small display.
        body = ttk.Panedwindow(self, orient="horizontal")
        left = ttk.Frame(body, padding=(6, 3))
        right = ttk.Frame(body, padding=(6, 3))
        body.add(left, weight=3)
        body.add(right, weight=2)

        # Audio
        lf = ttk.LabelFrame(left, text="Audioanalyse", padding=7)
        lf.pack(fill="x", pady=3)
        row = ttk.Frame(lf); row.pack(fill="x")
        self.audio_combo = ttk.Combobox(row, state="readonly")
        self.audio_combo.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Neu laden", command=self.refresh_audio_sources).pack(side="left", padx=4)
        ttk.Button(row, text="Audio Start", command=self.start_audio).pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Audio Stop", command=self.stop_audio).pack(side="left",padx=4)
        self.demo_btn=ttk.Button(row, text="Demo", command=self.toggle_demo)
        self.demo_btn.pack(side="left")
        if self.session.route is not None:
            self.demo_btn.state(["disabled"])

        stats = ttk.Frame(lf); stats.pack(fill="x", pady=(7, 0))
        self.lbl_bpm = ttk.Label(stats, text="BPM  --", font=("Consolas", 16, "bold")); self.lbl_bpm.grid(row=0,column=0,padx=(3,10),sticky="w")
        self.lbl_energy = ttk.Label(stats, text="Energy 0%", font=("Consolas", 12)); self.lbl_energy.grid(row=0,column=1,padx=6,sticky="w")
        self.lbl_beat = tk.Label(stats, text="BEAT", bg="#333", fg="#aaa", padx=10, pady=4); self.lbl_beat.grid(row=0,column=2,padx=6)
        self.lbl_bands = ttk.Label(stats, text="Bass 0%   Mid 0%   High 0%", font=("Consolas", 10)); self.lbl_bands.grid(row=1,column=0,columnspan=3,padx=3,pady=(4,1),sticky="w")

        # Private personal Spotify playback is deliberately separate from the
        # light engine. No track metadata, player polling or web player here.
        source_box=ttk.LabelFrame(left,text="Quelle & Datenschutz",padding=7)
        source_box.pack(fill="x",pady=3)
        self.source_status=ttk.Label(source_box,text="Keine Audioquelle gestartet",wraplength=520)
        self.source_status.pack(anchor="w")
        ttk.Label(source_box,text="Audio-Merkmale bleiben lokal. Keine automatische Cloud- oder Berichtübertragung.",wraplength=520).pack(anchor="w")

        # Brain
        bf = ttk.LabelFrame(left, text="Licht-Gehirn", padding=7)
        bf.pack(fill="both", expand=True, pady=3)
        # v1.9.2: no implicit Auto scene at startup. A physical rig must stay dark
        # and motionless until the operator deliberately chooses a show mode.
        self.mode_var = tk.StringVar(value="Aus")
        modes = ttk.Frame(bf); modes.pack(fill="x")
        for m in ("Aus","Auto","Dinner","Party","Rock","Arbeitslicht"):
            ttk.Radiobutton(modes, text=m, value=m, variable=self.mode_var, command=self._mode_changed).pack(side="left", padx=(0,10))
        self.lbl_brain = ttk.Label(bf, text="Show AUS – Modus auswählen. JoLight sendet noch keine Showdaten.", font=("Segoe UI", 10), wraplength=560)
        self.lbl_brain.pack(anchor="w", pady=(7,4))
        fb = ttk.Frame(bf); fb.pack(fill="x")
        ttk.Button(fb, text="👍 gefällt", command=lambda:self.feedback(True)).pack(side="left", padx=(0,4))
        ttk.Button(fb, text="👎 zu viel", command=lambda:self.feedback(False)).pack(side="left")
        ttk.Button(fb, text="Details…", command=self.open_feedback_dialog).pack(side="left", padx=(4,0))
        self.lbl_taste = ttk.Label(fb, text=f"{self.taste.count()} Bewertungen")
        self.lbl_taste.pack(side="left", padx=8)

        tools = ttk.Frame(bf); tools.pack(fill="x", pady=(6,0))
        ttk.Button(tools, text="Geräte & Patch", command=self.open_patch_editor).pack(side="left")
        ttk.Button(tools, text="Raum einrichten", command=self.open_room_editor).pack(side="left", padx=4)
        ttk.Button(tools, text="Virtuelles 3D", command=self.open_virtual_venue).pack(side="left")
        ttk.Button(tools, text="Vision Lab", command=self.open_vision_lab).pack(side="left",padx=4)
        more=ttk.Menubutton(tools,text="Weitere Labore ▾")
        menu=tk.Menu(more,tearoff=False)
        menu.add_command(label="Music Lab",command=self.open_music_lab)
        menu.add_command(label="Recipe Lab",command=self.open_recipe_lab)
        menu.add_command(label="Taste Lab",command=self.open_taste_lab)
        more["menu"]=menu; more.pack(side="left")

        # Output
        of = ttk.LabelFrame(right, text="DMX / Art-Net", padding=7)
        of.pack(fill="x", pady=3)
        route=self.session.route
        target=f"{route.target}:6454" if route else "Keine Netzwerkverbindung"
        universe=str(route.universe) if route else "Virtuell"
        ttk.Label(of,text="Festes Ziel").grid(row=0,column=0,sticky="w")
        ttk.Label(of,text=target).grid(row=0,column=1,sticky="ew",padx=5)
        ttk.Label(of,text="Art-Net-Port (0-basiert)").grid(row=1,column=0,sticky="w",pady=4)
        ttk.Label(of,text=universe).grid(row=1,column=1,sticky="w",padx=5)
        self.output_var=tk.BooleanVar(value=False)
        ttk.Checkbutton(of,text="DMX-Ausgabe vorbereiten" if route else "Vorschau vorbereiten",
                        variable=self.output_var,command=self._output_changed).grid(row=2,column=0,columnspan=2,sticky="w",pady=(3,1))
        ttk.Label(of,text="Physische Ausgabe braucht geprüftes Patch, freien Bewegungsbereich und lokalen Bediener." if route else "Nur virtuelle Frames, keine Geräteausgabe.",wraplength=360,justify="left").grid(row=3,column=0,columnspan=2,sticky="w",pady=(2,0))
        of.columnconfigure(1,weight=1)

        # Fixtures
        ff = ttk.LabelFrame(right, text="Patch", padding=7)
        ff.pack(fill="both", expand=True, pady=3)
        cols=("name","profile","roles","address")
        self.tree=ttk.Treeview(ff,columns=cols,show="headings",height=8)
        self.tree.heading("name",text="Fixture"); self.tree.heading("profile",text="Profil"); self.tree.heading("roles",text="Rollen"); self.tree.heading("address",text="DMX")
        self.tree.column("name",width=135,minwidth=90); self.tree.column("profile",width=90,minwidth=65); self.tree.column("roles",width=145,minwidth=90); self.tree.column("address",width=58,minwidth=50,anchor="center",stretch=False)
        self.tree.pack(fill="both",expand=True)
        self._refresh_patch_tree()

        # Log
        logf=ttk.LabelFrame(right,text="Status",padding=6)
        logf.pack(fill="x",pady=3)
        self.log_text=tk.Text(logf,height=4,wrap="word",state="disabled",font=("Consolas",8))
        self.log_text.pack(fill="both",expand=True)
        self.log("Programm gestartet. DMX-Ausgabe ist absichtlich AUS.")
        self.log(f"Patch geladen: {len(self.patches)} Fixtures")

        # Always-visible safety strip.  This fixes the most important issue seen
        # on small notebook displays: BLACKOUT must never be clipped off-screen.
        safety = ttk.LabelFrame(self, text="Master & Sicherheit", padding=(10, 6))
        safety.pack(fill="x", side="bottom", padx=12, pady=(0, 8))
        ttk.Label(safety, text="Master").grid(row=0,column=0,sticky="w")
        self.master_var = tk.DoubleVar(value=80)
        ttk.Scale(safety, from_=0, to=100, variable=self.master_var, command=self._master_changed).grid(row=0,column=1,sticky="ew",padx=7)
        self.lbl_master = ttk.Label(safety, text="80 %", width=6); self.lbl_master.grid(row=0,column=2,sticky="w")

        ttk.Label(safety,text="Hazer: getrennte manuelle Bedienung").grid(row=0,column=3,columnspan=3,sticky="w",padx=(14,4))

        self.blackout_btn = tk.Button(safety, text="BLACKOUT", bg="#9d1c1c", fg="white", activebackground="#c62828", command=self.toggle_blackout, font=("Segoe UI",10,"bold"), padx=18)
        self.blackout_btn.grid(row=0,column=6,sticky="nsew",padx=(14,0),ipady=4)
        safety.columnconfigure(1, weight=2)
        safety.columnconfigure(4, weight=1)

        # Pack the resizable work area last so the header and safety strip reserve
        # their space first. This prevents BLACKOUT from being clipped vertically.
        body.pack(fill="both", expand=True, padx=12, pady=(0, 5))

    def _refresh_patch_tree(self):
        if not hasattr(self, "tree"):
            return
        self.tree.delete(*self.tree.get_children())
        for p in self.patches:
            self.tree.insert("", "end", values=(p.name,p.profile,", ".join(role_label(r) for r in p.roles),f"U{p.universe} {p.address:03d}"))

    def reload_setup(self, doc, *, expected_snapshot=None):
        try:
            self.session.apply_document(doc,expected_snapshot=expected_snapshot)
            self.patches=self.engine.patches
            self.room=self.engine.room
            self._refresh_patch_tree()
            vision=getattr(self,"_vision_window",None)
            if vision is not None and vision.winfo_exists():
                vision.refresh_patch_selectors()
            self.log(f"Setup in Sitzung übernommen: {len(self.patches)} Fixtures")
            return True
        except Exception as exc:
            messagebox.showerror("Patch",str(exc),parent=self)
            return False

    def open_patch_editor(self):
        if not self._lab_idle():
            return None
        try:
            baseline=self.session.setup_snapshot()
            document=EditableSetup(baseline["patch"],baseline["room"])
            win=PatchEditor(self,document)
            actions=ttk.Frame(win,padding=6)
            actions.pack(fill="x")
            def apply():
                nonlocal baseline
                if self.reload_setup(document,expected_snapshot=baseline):
                    baseline=self.session.setup_snapshot()
                    win.status.configure(text="In diese Sitzung übernommen; keine Datei überschrieben")
            ttk.Button(actions,text="In diese Sitzung übernehmen",command=apply).pack(side="left")
            def export():
                path=filedialog.asksaveasfilename(parent=win,title="Neue Setup-Kopie",
                                                    defaultextension=".json",filetypes=[("JSON","*.json")])
                if path:
                    try:
                        write_setup_copy(document,path)
                        self.log("Neue getrennte Setup-Kopie gespeichert")
                    except (OSError,ValueError) as exc:
                        messagebox.showerror("Setup-Kopie",str(exc),parent=win)
            ttk.Button(actions,text="Setup-Kopie exportieren",command=export).pack(side="left",padx=8)
            self.log("Patch & Geräte als getrennte Vorschau geöffnet")
            return win
        except Exception as exc:
            messagebox.showerror("Patch & Geräte",str(exc),parent=self)
            return None

    def log(self,msg):
        self.log_text.configure(state="normal")
        self.log_text.insert("end",time.strftime("%H:%M:%S ")+str(msg)[:500]+"\n")
        if int(self.log_text.index("end-1c").split(".")[0])>500:
            self.log_text.delete("1.0","50.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def refresh_audio_sources(self):
        devices = self.audio.available_loopbacks()
        self._audio_source_map = {label: token for label, token in devices}
        names=list(self._audio_source_map)
        self.audio_combo["values"]=names
        if names:
            # v1.9.8: Prefer the true Windows render-endpoint loopback. Unlike an
            # exclusive recording device it is designed to coexist with Spotify,
            # Windows Media Player, browsers, etc.
            preferred=next((n for n in names if n.startswith("Windows-Systemaudio (Standard)")),
                           next((n for n in names if n.startswith("Windows-Systemaudio")), names[0]))
            self.audio_combo.set(preferred)
            self.log(f"Audioquellen gefunden: {len(names)} · empfohlen: {preferred}")
        else:
            self.audio_combo.set("")
            self.log("Keine optionale Audioquelle verfügbar. Virtuelle Demo bleibt möglich.")

    def start_audio(self):
        label=self.audio_combo.get().strip()
        source=self._audio_source_map.get(label)
        if source is None:
            messagebox.showinfo("Audio","Bitte Quellen laden und ausdrücklich auswählen.",parent=self)
            return
        try:
            self.session.start_audio(source)
        except Exception as exc:
            messagebox.showerror("Audio",str(exc),parent=self)
        self._sync_controls()

    def stop_audio(self):
        try:
            self.session.stop_audio()
        except Exception as exc:
            messagebox.showerror("Audio",str(exc),parent=self)
        self._sync_controls()

    def toggle_demo(self):
        try:
            self.session.toggle_demo()
        except Exception as exc:
            messagebox.showerror("Vorschau",str(exc),parent=self)
        self._sync_controls()

    def _mode_changed(self):
        try:
            self.session.select_mode(self.mode_var.get())
        except Exception as exc:
            messagebox.showwarning("Show",str(exc),parent=self)
        self._sync_controls()

    def _current_recipe_names(self) -> list[str]:
        names=[]
        for intent in self.engine.last_fixture_intents.values():
            if intent.recipe and intent.recipe not in names:
                names.append(intent.recipe)
        return names

    def _record_taste(self,kind,note=""):
        try:
            ev=self.session.record_taste(kind,note)
            self.lbl_taste.config(text=f"{self.taste.count()} Bewertungen")
            self.log(f"Lokales Geschmacks-Feedback: {kind}")
            return ev
        except Exception as exc:
            messagebox.showerror("Feedback",str(exc),parent=self)
            return None

    def feedback(self, positive:bool):
        # v1.2: quick feedback is semantic. It no longer blindly raises/lowers all activity.
        self._record_taste("like_overall" if positive else "too_much")

    def open_feedback_dialog(self):
        win=tk.Toplevel(self); win.title("JoLight – detailliertes Feedback"); win.transient(self); win.resizable(False,False)
        frm=ttk.Frame(win,padding=14); frm.pack(fill="both",expand=True)
        ttk.Label(frm,text="Was passt am aktuellen Look?",font=("Segoe UI",12,"bold")).pack(anchor="w",pady=(0,8))
        ttk.Label(frm,text="Das Feedback wird zusammen mit Szene, Songabschnitt und aktiven Recipes gespeichert.",wraplength=440).pack(anchor="w",pady=(0,10))
        buttons=[
            ("👍 Gesamtlook gefällt", "like_overall"),
            ("💾 Diesen Look behalten", "keep_look"),
            ("↔ Bewegung gefällt", "movement_like"),
            ("⚡ Bewegung zu hektisch", "movement_too_much"),
            ("🎨 Farben gefallen", "color_like"),
            ("🎨 Farben gefallen nicht", "color_dislike"),
            ("✨ Strobe zu viel", "strobe_too_much"),
            ("☀ Zu hell", "brightness_too_high"),
            ("☾ Zu dunkel", "brightness_too_low"),
            ("👎 Gesamtlook gefällt nicht", "dislike_overall"),
        ]
        grid=ttk.Frame(frm); grid.pack(fill="x")
        def choose(kind):
            self._record_taste(kind); win.destroy()
        for i,(label,kind) in enumerate(buttons):
            ttk.Button(grid,text=label,command=lambda k=kind:choose(k),width=26).grid(row=i//2,column=i%2,padx=4,pady=4,sticky="ew")
        ttk.Separator(frm).pack(fill="x",pady=10)
        ttk.Label(frm,text=f"Gespeicherte Bewertungen: {self.taste.count()}").pack(side="left")
        ttk.Button(frm,text="Schließen",command=win.destroy).pack(side="right")

    def _lab_idle(self):
        if (self.engine.state.output_enabled or self.engine.state.show_active or
                self.engine.test_override_active or self.engine.state.blackout):
            messagebox.showwarning("Labor","Bitte Show und Ausgabe zuerst vollständig beenden.",parent=self)
            return False
        return True

    def open_taste_lab(self):
        if not self._lab_idle():
            return
        if not self.taste.count():
            messagebox.showinfo("Taste Lab","Noch keine lokalen Bewertungen vorhanden.",parent=self)
            return
        path=filedialog.asksaveasfilename(parent=self,title="Neuer lokaler Taste-Bericht",defaultextension=".html")
        if not path:
            return
        try:
            from .taste_report import build_report,write_html
            write_html(build_report(Path(self.taste.path)),path)
            messagebox.showinfo("Taste Lab","Lokaler HTML-Bericht erstellt.",parent=self)
        except Exception as exc:
            messagebox.showerror("Taste Lab",str(exc),parent=self)

    def open_recipe_lab(self):
        if not self._lab_idle():
            return
        if self._job is not None and self._job.poll() is None:
            messagebox.showinfo("Recipe Lab","Ein lokaler Vergleich läuft bereits.",parent=self)
            return
        path=filedialog.asksaveasfilename(parent=self,title="Neuer lokaler Recipe-Bericht",defaultextension=".html")
        if not path:
            return
        if Path(path).exists() or Path(path).is_symlink():
            messagebox.showwarning("Recipe Lab","Bitte einen neuen Dateinamen wählen.",parent=self)
            return
        try:
            self._job=subprocess.Popen([sys.executable,"-m","JoLight.recipe_learning",
                                         "--html-output",str(Path(path).absolute())],
                                        cwd=str(Path(__file__).resolve().parent.parent),
                                        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self._job_path=Path(path).absolute()
            self.log("Lokaler Recipe-Vergleich gestartet; keine aktive Änderung.")
        except OSError as exc:
            messagebox.showerror("Recipe Lab",str(exc),parent=self)

    def open_vision_lab(self):
        try:
            if self._vision_window is not None and self._vision_window.winfo_exists():
                self._vision_window.refresh_patch_selectors()
                self._vision_window.lift()
                return self._vision_window
            from .vision_ui import VisionLabWindow
            self._vision_window=VisionLabWindow(self,self.session.root,self.engine,
                                get_features=lambda:self.session.latest_features,log=self.log)
            return self._vision_window
        except Exception as exc:
            messagebox.showerror("Vision Lab",str(exc),parent=self)
            return None

    def _offline_setup_copy(self):
        return self.session.setup_snapshot()

    def open_music_lab(self):
        if not self._lab_idle():
            return None
        try:
            if self._music_window is not None and self._music_window.winfo_exists():
                self._music_window.lift()
                return self._music_window
            from .music_lab_ui import MusicLabWindow
            self._music_window=MusicLabWindow(self,self._offline_setup_copy(),can_start=self._lab_idle)
            return self._music_window
        except Exception as exc:
            messagebox.showerror("Music Lab",str(exc),parent=self)
            return None

    def open_virtual_venue(self):
        if not self._lab_idle():
            return None
        try:
            from .visual_simulator import open_window
            return open_window(self,setup=self._offline_setup_copy())
        except Exception as exc:
            messagebox.showerror("Virtuelles 3D",str(exc),parent=self)
            return None

    def open_room_editor(self):
        if not self._lab_idle():
            return
        try:
            from .room_editor import open_editor
            baseline=self.session.setup_snapshot()
            def apply(snapshot):
                nonlocal baseline
                document=EditableSetup(baseline["patch"],snapshot)
                if not self.reload_setup(document,expected_snapshot=baseline):
                    return False
                baseline=self.session.setup_snapshot()
                return True
            def export(snapshot,path):
                write_setup_copy(EditableSetup(baseline["patch"],snapshot),path)
                self.log("Neue getrennte Raum-/Patch-Kopie gespeichert")
            return open_editor(RoomEditorModel(parse_room(baseline["room"])),parent=self,on_apply=apply,on_export_setup=export)
        except Exception as exc:
            messagebox.showerror("Raumeditor",str(exc),parent=self)

    def open_getting_started(self):
        w=tk.Toplevel(self)
        w.title("JoLight – Erste Schritte")
        w.transient(self)
        sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
        ww = min(760, max(520, int(sw * 0.68)))
        wh = min(650, max(430, int(sh * 0.72)))
        w.geometry(f"{ww}x{wh}")
        w.minsize(500, 400)
        w.resizable(True, True)

        # Fixed footer + scrollable content: all five steps remain reachable even
        # with 125/150% Windows scaling or a 768-pixel-high notebook display.
        outer=ttk.Frame(w)
        outer.pack(fill="both", expand=True)
        canvas=tk.Canvas(outer, highlightthickness=0, borderwidth=0)
        scrollbar=ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        content=ttk.Frame(canvas, padding=(18,14,18,8))
        win_id=canvas.create_window((0,0), window=content, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        def sync_scrollregion(_=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
        def fit_width(event):
            canvas.itemconfigure(win_id, width=event.width)
        content.bind("<Configure>", sync_scrollregion)
        canvas.bind("<Configure>", fit_width)
        def mousewheel(event):
            delta = -1 if event.delta > 0 else 1
            canvas.yview_scroll(delta * 3, "units")
        canvas.bind("<MouseWheel>", mousewheel)

        ttk.Label(content,text="JoLight in 5 Schritten",font=("Segoe UI",18,"bold")).pack(anchor="w")
        ttk.Label(
            content,
            text="Du musst keine JSON-Dateien oder DMX-Interna anfassen. Richte JoLight Schritt für Schritt ein – technische Details bleiben im Hintergrund.",
            justify="left",
        ).pack(anchor="w",fill="x",pady=(5,10))
        steps=[
            ("1  Geräte hinzufügen", "Fixture importieren oder aus der Bibliothek wählen, DMX-Adresse und Rolle vergeben.", self.open_patch_editor),
            ("2  Raum aufbauen", "Raummaße eintragen, Lampen positionieren und bei Bedarf Traverse, Bühne, Tische, Lautsprecher oder Wände ergänzen.", self.open_room_editor),
            ("3  Ohne Hardware testen", "Im Live-3D die Show simulieren. Für einen schnellen Funktionstest reicht auch der Demo-Audio-Modus.", self.open_virtual_venue),
            ("4  Optionale Kamera-Lernfunktionen", "Vision Lab öffnen; Kamera und Testausgabe bewusst getrennt wählen.", self.open_vision_lab),
            ("5  Echte Ausgabe einschalten", "Nur mit ausdrücklich geladenem Setup und fester lokaler Art-Net-Route starten, Laufwege prüfen, Ausgabe vorbereiten und Modus bewusst wählen. BLACKOUT bleibt sichtbar.", None),
        ]
        for title,desc,cmd in steps:
            box=ttk.LabelFrame(content,text=title,padding=8)
            box.pack(fill="x",pady=4)
            box.columnconfigure(0,weight=1)
            ttk.Label(box,text=desc,justify="left",wraplength=520).grid(row=0,column=0,sticky="ew")
            if cmd:
                def open_and_focus(c=cmd):
                    c()
                ttk.Button(box,text="Öffnen",command=open_and_focus,width=10).grid(row=0,column=1,sticky="e",padx=(10,0))

        footer=ttk.Frame(w,padding=(12,7))
        footer.pack(fill="x",side="bottom")
        ttk.Label(footer,text="Tipp: Das Fenster kann vergrößert und gescrollt werden.").pack(side="left")
        ttk.Button(footer,text="Schließen",command=w.destroy).pack(side="right")

    def _master_changed(self,*_):
        try:
            v=float(self.master_var.get())
            self.session.set_master(v)
            if hasattr(self,"lbl_master"):
                self.lbl_master.config(text=f"{v:.0f} %")
        except (ValueError,tk.TclError):
            return

    def _refresh_output_badge(self):
        state=self.engine.state
        if state.blackout:
            self.output_badge.config(text="BLACKOUT",bg="#b71c1c")
        elif self.session.route is None:
            self.output_badge.config(text="VORSCHAU AKTIV" if state.show_active else "VORSCHAU AUS",bg="#555")
        elif self.session.output.failed:
            self.output_badge.config(text="ART-NET FEHLER",bg="#b71c1c")
        elif not state.output_enabled:
            self.output_badge.config(text="OUTPUT AUS",bg="#444")
        elif self.engine.test_override_active:
            self.output_badge.config(text="TEST AKTIV",bg="#9a6700")
        elif state.show_active:
            self.output_badge.config(text="OUTPUT AN",bg="#2e7d32")
        else:
            self.output_badge.config(text="DMX BEREIT",bg="#8a6d1d")

    def _output_changed(self):
        try:
            if self.output_var.get():
                if self._job is not None and self._job.poll() is None:
                    raise RuntimeError("Lokaler Recipe-Vergleich läuft noch.")
                route=self.session.route
                if route is not None and not self.engine.state.output_enabled:
                    if not messagebox.askyesno("Art-Net vorbereiten",
                          f"Ziel {route.target}:6454, Art-Net-Port {route.universe}.\n"
                          "Patch, Geräte und Bewegungsbereich geprüft? Nur eine Steuerung darf aktiv sein.",
                          parent=self):
                        self._sync_controls()
                        return
                self.session.arm()
            else:
                self.session.disarm()
        except Exception as exc:
            messagebox.showerror("Ausgabe",str(exc),parent=self)
        self._sync_controls()

    def toggle_blackout(self):
        try:
            self.session.blackout(not self.engine.state.blackout)
        except Exception as exc:
            messagebox.showerror("BLACKOUT",str(exc),parent=self)
        self._sync_controls()

    def _sync_controls(self):
        self.mode_var.set(self.session.mode)
        self.output_var.set(bool(self.engine.state.output_enabled))
        self.demo_btn.configure(text="Demo Stop" if self.session.demo_running else "Demo")
        self.blackout_btn.configure(text="BLACKOUT AKTIV – wieder freigeben" if self.engine.state.blackout else "BLACKOUT",
                                    bg="#d32f2f" if self.engine.state.blackout else "#9d1c1c")
        self.source_status.configure(text="Synthetische Merkmale" if self.session.demo_running
                                     else "Aktuelle lokale Audiodaten" if self.session.has_fresh_audio()
                                     else "Keine aktuellen Audiodaten")
        if self.session.status!=self._last_status:
            self.log(self.session.status)
            self._last_status=self.session.status
        self._refresh_output_badge()

    def _ui_tick(self):
        if self._closed:
            return
        if self._after_id is not None:
            try:self.after_cancel(self._after_id)
            except tk.TclError:pass
            self._after_id=None
        try:
            self.session.tick()
            f=self.session.latest_features
            self.lbl_bpm.config(text=f"BPM {f.bpm:5.1f}" if f.bpm else "BPM --")
            self.lbl_energy.config(text=f"Energy {f.energy*100:3.0f}%")
            self.lbl_bands.config(text=f"Bass {f.bass*100:3.0f}%   Mid {f.mid*100:3.0f}%   High {f.high*100:3.0f}%")
            if f.timestamp!=self._last_feature_stamp:
                self._last_feature_stamp=f.timestamp
                if f.beat:
                    self._beat_flash_until=time.monotonic()+.09
            lit=time.monotonic()<self._beat_flash_until
            self.lbl_beat.config(bg="#2e7d32" if lit else "#333",fg="white" if lit else "#aaa")
            if self.engine.state.show_active:
                intent=self.engine.latest_intent
                recipes=sorted({x.recipe for x in self.engine.last_fixture_intents.values() if x.recipe})
                self.lbl_brain.config(text=f"{intent.mode}: {intent.notes} | Bewegung {intent.movement*100:.0f}% | "
                                           f"Strobe {intent.strobe*100:.0f}%" + (" | Recipes: "+", ".join(recipes) if recipes else ""))
            else:self.lbl_brain.config(text=self.session.status)
            if self._job is not None and self._job.poll() is not None:
                success=self._job.returncode==0 and self._job_path.is_file()
                self.log("Lokaler Recipe-Bericht fertig" if success else "Recipe-Vergleich nicht erfolgreich bestätigt")
                self._job=None
                self._job_path=None
            self._sync_controls()
        except Exception:
            self.session.disarm()
            self.session.status="Lokaler UI-Fehler – Ausgabe deaktiviert"
            self._sync_controls()
        if not self._closed:
            self._after_id=self.after(33,self._ui_tick)

    def open_report_sync_status(self):
        messagebox.showinfo("Daten & Status",
            "Dieses Fenster startet keine automatische Berichtübertragung und keine Spotify-Verbindung.\n"
            "Bewertungen und ausdrücklich exportierte Setups bleiben lokal.\n"
            f"Privater Arbeitsordner: {self.session.root}",parent=self)

    def on_close(self):
        if self._closed:
            return
        if self._job is not None and self._job.poll() is None:
            if not messagebox.askyesno("Recipe Lab",
                    "Der lokale Vergleich läuft außerhalb des Fensters weiter. Trotzdem schließen?",parent=self):
                return
        if self._vision_window is not None and self._vision_window.winfo_exists():
            if not self._vision_window._close():return
        self._vision_window=None
        if self._music_window is not None and self._music_window.winfo_exists():
            if not self._music_window.close():return
        self._music_window=None
        self._closed=True
        if self._after_id is not None:
            try:self.after_cancel(self._after_id)
            except tk.TclError:pass
            self._after_id=None
        try:
            self.session.close()
            if self.session.route is not None and self.session.output.failed:
                messagebox.showwarning("Ausgabe","Physische Abdunklung nicht bestätigt. Lokale Geräte prüfen.",parent=self)
        finally:
            self.destroy()

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-root",required=True,type=Path,help="Existing private working directory")
    parser.add_argument("--setup",type=Path,help="Explicit combined detached patch/room JSON")
    parser.add_argument("--artnet-target",help="Optional fixed local IPv4 Art-Net destination")
    parser.add_argument("--universe",type=int,help="Explicit zero-based Art-Net port address")
    args=parser.parse_args(argv)
    if (args.artnet_target is None)!=(args.universe is None):
        parser.error("Art-Net target and universe must be specified together")
    if args.artnet_target is not None and args.setup is None:
        parser.error("artnet output requires explicit setup, never example")
    session=None
    try:
        patches,room=load_desktop_setup(args.setup) if args.setup else example_setup()
        route=ArtNetRoute(args.artnet_target,args.universe) if args.artnet_target is not None else None
        session=DesktopSession(args.private_root,patches,room,route=route)
        app=JoLightApp(session)
        app.mainloop()
        return 0
    except (ValueError,OSError,RuntimeError,tk.TclError) as exc:
        parser.exit(2,f"JoLight desktop unavailable: {exc}\n")
    finally:
        if session is not None:
            session.close()


if __name__=="__main__":
    raise SystemExit(main())
