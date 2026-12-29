from __future__ import annotations

import json
import os
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from dataclasses import replace
from pathlib import Path

import numpy as np

APP_VERSION = "public-desktop"
from .fixtures import PROFILES
from .models import ShowIntent
from .vision import (FrameAnalyzer, ReferenceFrameAnalyzer, FixtureLearner,
                     FixtureLocator, FixtureLocatorBank, FixtureLocationCandidate, ShowObserver,
                     LOCATOR_ACCEPT_CONFIDENCE, plan_fixture_locator_action,
                     plan_autolearn_retry, plan_movement_probes,
                     motion_centroid_stable, update_movement_probe_learning,
                     BeamTargetCandidate, assess_beam_target, assess_gobo_change,
                     plan_beam_target_candidates,
                     )
from .camera_capture import local_camera_identity, camera_available, discover_cameras, open_camera, cv2
from .sony_camera import list_local_ipv4_interfaces, resolve_manual_endpoint
from .sony_preview import open_sony_wifi_camera
from .network_camera import OnvifDevice, discover_onvif_devices
from .network_capture import (NetworkCameraError, resolve_onvif_profiles, open_rtsp_camera,
                              common_rtsp_candidates, normalize_rtsp_url, sanitize_rtsp_url, NetworkCameraCapture)
from .calcam import CalCamDevice, discover_calcams
from .calcam_capture import open_calcam_camera
from .calcam_http import CalCamError
from .vision_store import VisionStore
from .vision_lab_sessions import VisionLabSessions
from .support_bundle import build_support_bundle
from .hue_ambient import (
    AmbientInfluence, AmbientScenarioPlanner, DEFAULT_PROBE_LEVELS,
    HueBridgeClient, HueBridgeError, HueRestoreError, HueConfig, HueConfigStore, HueLight, HueRoom,
    analyze_ambient_influence, discover_hue_bridges, preferred_room, should_retry_probe,
    summarize_hue_snapshot,
)
from .mobile_monitor import (MobileMonitorServer, MobileMonitorState,
                             load_or_create_monitor_token)
from .vision_autonomy import (
    MODE_DATASET, MODE_RIG, MODE_SINGLE, LongLearningPlan,
    LongLearningSettings, duration_label_to_seconds, format_duration,
    persist_calibration_result,
)
from .fixture_research import (
    MODE_FULL as RESEARCH_FULL, MODE_FULL_INTERACTIONS as RESEARCH_FULL_INTERACTIONS,
    MODE_QUICK as RESEARCH_QUICK, aggregate_metric_samples, apply_beam_target,
    build_candidate_profile, build_research_plan, choose_visible_beam_target,
    research_completion_state, BeamResearchState, BEAM_VALIDATED,
    research_validation_resume_indices, research_hints, measurement_roi_for_hint,
)


def camera_source_record(source: str) -> int | str:
    """JSON identity of an explicitly selected and opened local camera."""
    if not isinstance(source,str) or not source.strip() or len(source)>256:
        raise ValueError("Keine aktive Kameraidentität")
    value=source.strip()
    if value.startswith("USB/Webcam"):
        index=value.removeprefix("USB/Webcam ").strip()
        if not index.isascii() or not index.isdecimal():
            raise ValueError("Ungültige Webcam-Identität")
        return int(index)
    return value


def responsive_vision_geometry(screen_width: int, screen_height: int) -> tuple[int,int,int,int,int,int]:
    """Return a centered window and minimum size that never exceed the screen."""
    sw=max(640,int(screen_width)); sh=max(480,int(screen_height))
    w=max(740,min(1560,int(sw*.96))); h=max(540,min(940,int(sh*.88)))
    w=min(w,max(640,sw-12)); h=min(h,max(480,sh-48))
    x=max(0,(sw-w)//2); y=max(0,(sh-h)//3)
    min_w=min(860,max(640,sw-40)); min_h=min(580,max(480,sh-80))
    return w,h,x,y,min_w,min_h


def raw_research_fixture(patches, fixture):
    """Raw values are safe to offer only for a separately isolated fixture.

    Unknown and command values are intentional laboratory probes, never
    normal show output. Nebel/Lüfter are not part of this automatic path.
    """
    enabled=[p for p in patches if p.enabled]
    if len(enabled)!=1 or enabled[0].name!=fixture or enabled[0].universe!=1:
        raise PermissionError("Rohkanaltests benötigen genau eine isolierte aktive Lampe")
    patch=enabled[0]
    profile=PROFILES.get(patch.profile)
    if (profile is None or patch.profile not in {"spotone_11","washq_14","crownfx_22","superfly_5"}
            or {"haze","fan"} & set(profile.capabilities)
            or any(str(ch.kind).lower() in {"haze","fan"} for ch in getattr(profile,"mapping",()))):
        raise PermissionError("Nur bekannte Lichtprofile; Hazer/Lüfter bleiben manuell")
    return patch


class VisionLabWindow(tk.Toplevel):
    """User-facing camera learning lab.

    Ordinary learning is rendered through safe semantic profiles. Raw DMX is
    available only in the separately authorized Fixture Researcher tab.
    """
    def __init__(self, parent, private_root, engine, get_features=None, log=None):
        root=Path(private_root)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("Expliziter privater Arbeitsordner erforderlich")
        root=root.resolve(strict=True)/"vision"
        root.mkdir(mode=0o700,exist_ok=True)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("VisionLab-Arbeitsordner ungültig")
        info=root.stat()
        if os.name!="nt" and (info.st_uid!=os.getuid() or info.st_mode & 0o077):
            raise ValueError("VisionLab-Arbeitsordner muss privat (0700) sein")
        super().__init__(parent)
        self.parent=parent; self.base_dir=str(root); self.engine=engine
        self.private_root=root; self._closed=False; self._tick_id=None
        self._plan_epoch=time.time()-time.monotonic()
        self._test_owner=object(); self._test_owned=False
        self._test_raw=False; self._test_active_fixture=None; self._override_generation=None; self._override_ready=False; self._override_confirmed_at=None
        self._last_frame_id=None; self._last_frame_arrival=None
        self._camera_releasing=False; self._camera_open_time=None; self._override_deadline=None
        self._measurement_lock=False
        self.get_features=get_features or (lambda: None); self.log=log or (lambda x: None)
        self.store=VisionStore(root); self.sessions=VisionLabSessions(self.store); self.analyzer=FrameAnalyzer(); self.response_analyzer=ReferenceFrameAnalyzer(); self.cap=None; self.last_frame=None; self.last_metric=None
        self._photo=None; self._roi=(0.0,0.0,1.0,1.0); self._roi_drag=None
        self._display_rect=(0.0,0.0,1.0,1.0)
        self._cal=None; self._cal_steps=[]; self._cal_index=-1; self._cal_step_started=0.0; self._cal_samples=[]
        self._cal_prev_metric=None; self._cal_response_seen=False; self._cal_preserve_position=False
        self._cal_reference_frames=[]; self._cal_reference=None; self._cal_noise_floor=None; self._cal_full_noise_floor=None
        self._cal_motion_timeout_labels=[]
        self._cal_target_by_label={}; self._cal_target_metrics=[]; self._cal_target_observations=[]
        self._cal_test_target=None; self._cal_photometric_roi=None; self._cal_gobo_frames={}
        self._cal_camera_locked=False; self._cal_auto_ready=False
        self._autolearn_active=False; self._autolearn_fixture=None; self._autolearn_attempt=0; self._autolearn_max_attempts=3
        self._autolearn_generation=object(); self._autolearn_after_id=None; self._autolearn_after_token=None
        self._autolearn_locator_attempt=0; self._autolearn_manual_controls={}; self._autolearn_retry_reason=""
        self._long_plan=None; self._long_after_id=None; self._long_after_token=None; self._long_camera_controls={}
        self._long_reconnect_attempts=0; self._long_camera_host=None; self._long_last_dataset_path=""
        self._long_errors=[]; self._last_support_bundle=""
        self._hue_store=HueConfigStore(root/"hue_config.json"); self._hue_config=self._hue_store.load()
        self._hue_client=None; self._hue_lights=[]; self._hue_rooms=[]; self._hue_consent=None
        self._motion_probe_learning=self.store.load_motion_probe_learning()
        self._beam_target_learning={}
        self._ambient_list_ids=[]; self._ambient_room_by_label={}
        self._ambient_original_state={}; self._ambient_restore_target={}; self._ambient_influences={}
        self._ambient_map_state=None; self._ambient_planner=None
        self._ambient_scene_key=None; self._ambient_scene_ready_at=0.0
        self._ambient_restore_attempted=False
        self.long_duration_var=tk.StringVar(value="2 Stunden")
        self.dataset_images_var=tk.BooleanVar(value=False)
        self.ambient_host_var=tk.StringVar(value=self._hue_config.host)
        self.ambient_room_var=tk.StringVar(value=self._hue_config.room_name)
        self.ambient_enabled_var=tk.BooleanVar(value=False)
        self.ambient_status_var=tk.StringVar(value="Noch nicht verbunden")
        self.mobile_auto_var=tk.BooleanVar(value=False)
        self.mobile_status_var=tk.StringVar(value="Handy-Monitor aus")
        self._mobile_state=MobileMonitorState(); self._mobile_server=None
        self._mobile_token=None
        self._mobile_last_status="Noch kein Langzeittest gestartet"
        self._locator=None; self._loc_active=False; self._loc_phases=[]; self._loc_index=-1; self._loc_started=0.0
        self._observer=None; self._observer_active=False; self._frame_counter=0
        
        self._rig_active=False; self._rig_steps=[]; self._rig_index=-1; self._rig_step_started=0.0; self._rig_samples=[]; self._rig_results=[]
        self._rig_phase=""; self._rig_locator=None; self._rig_preserve_position=False
        self._camera_failures=0
        self._research=None; self._research_samples=[]
        self.research_mode_var=tk.StringVar(value="Vollständig 0–255 + Interaktionen")
        self.research_lab_var=tk.BooleanVar(value=False)
        self.research_effects_var=tk.BooleanVar(value=False)
        self.research_physical_var=tk.BooleanVar(value=False)
        self.research_status_var=tk.StringVar(value="Noch keine Fixture-Forschung gestartet.")
        self._onvif_sources={}
        self._calcam_sources={}
        self._last_rtsp_url=""
        self._active_camera_identity=None
        self.title("JoLight Vision Lab – LongLearn")
        self.update_idletasks(); sw,sh=self.winfo_screenwidth(),self.winfo_screenheight()
        w,h,x,y,min_w,min_h=responsive_vision_geometry(sw,sh)
        self.geometry(f"{w}x{h}+{x}+{y}"); self.minsize(min_w,min_h)
        self.protocol("WM_DELETE_WINDOW",self._close)
        self._build()
        self._tick_id=self.after(30,self._tick)

    def _build(self):
        top=ttk.Frame(self,padding=10); top.pack(fill="x")
        ttk.Label(top,text="Vision Lab",font=("Segoe UI",20,"bold")).pack(side="left")
        ttk.Label(top,text="Lampe verstehen • Rig lernen • Fixture erforschen",font=("Segoe UI",10)).pack(side="left",padx=12,pady=(6,0))
        ttk.Button(top,text="Hilfe",command=self._help).pack(side="right")

        cam=ttk.LabelFrame(self,text="Kamera",padding=8); cam.pack(fill="x",padx=10)
        cam.columnconfigure(1,weight=1)
        ttk.Label(cam,text="Quelle").grid(row=0,column=0,sticky="w")
        self.cam_var=tk.StringVar(value="")
        self.cam_combo=ttk.Combobox(
            cam,textvariable=self.cam_var,state="readonly",width=39,
            values=[
                "USB/Webcam 0",
                "JoLight CalCam (automatisch)",
                "JoLight CalCam (IP manuell)",
                "Sony A6000 (IP manuell)",
                "Netzwerkkamera (ONVIF / automatisch)",
                "Netzwerkkamera (RTSP manuell)",
            ]
        ); self.cam_combo.grid(row=0,column=1,sticky="ew",padx=5)
        ttk.Button(cam,text="Suchen",command=self._discover).grid(row=0,column=2,padx=2)
        ttk.Button(cam,text="Kamera starten",command=self._start_camera).grid(row=0,column=3,padx=2)
        ttk.Button(cam,text="Stop",command=self._stop_camera).grid(row=0,column=4,padx=2)
        ttk.Button(cam,text="CalCam fixieren",command=self._calcam_lock).grid(row=1,column=0,pady=(6,0),sticky="w")
        ttk.Button(cam,text="CalCam Auto",command=self._calcam_auto).grid(row=1,column=1,pady=(6,0),sticky="w",padx=5)
        self.cam_status=ttk.Label(cam,text="Nicht verbunden",wraplength=620,justify="left")
        self.cam_status.grid(row=1,column=2,columnspan=2,pady=(6,0),padx=4,sticky="w")
        self.privacy=ttk.Label(cam,text="● Video standardmäßig nur im Arbeitsspeicher")
        self.privacy.grid(row=1,column=4,pady=(6,0),sticky="e")

        # v1.9.6: camera viewing and active lamp control are separate permissions.
        # The default camera-only state cannot start a Vision DMX override even if
        # the main-window Art-Net transport happens to be armed.
        vision_safe=ttk.LabelFrame(self,text="Vision-DMX-Sperre",padding=7); vision_safe.pack(fill="x",padx=10,pady=(6,0))
        self.vision_dmx_unlock=tk.BooleanVar(value=False)
        ttk.Checkbutton(vision_safe,text="Aktive Lampentests (DMX) entsperren",variable=self.vision_dmx_unlock,command=self._vision_dmx_unlock_changed).pack(side="left")
        self.vision_dmx_status=ttk.Label(vision_safe,text="GESPERRT – Kamera und Show-Beobachter senden kein Test-DMX")
        self.vision_dmx_status.pack(side="left",padx=14)

        mobile=ttk.Frame(self,padding=(10,5)); mobile.pack(fill="x")
        ttk.Checkbutton(mobile,text="Handy-Monitor bei Langzeittests automatisch starten (nur Lesen)",variable=self.mobile_auto_var).pack(side="left")
        self.mobile_btn=ttk.Button(mobile,text="Handy-Monitor starten",command=self._toggle_mobile_monitor)
        self.mobile_btn.pack(side="left",padx=(12,5))
        ttk.Button(mobile,text="Adresse kopieren",command=self._copy_mobile_url).pack(side="left")
        ttk.Label(mobile,textvariable=self.mobile_status_var,wraplength=570,justify="left").pack(side="left",padx=10,fill="x",expand=True)

        body=ttk.Panedwindow(self,orient="horizontal"); body.pack(fill="both",expand=True,padx=10,pady=10)
        left=ttk.Frame(body); right=ttk.Frame(body); body.add(left,weight=3); body.add(right,weight=2)
        self.canvas=tk.Canvas(left,width=720,height=405,bg="#151515",highlightthickness=1,highlightbackground="#555")
        self.canvas.pack(fill="both",expand=True)
        self.canvas.bind("<ButtonPress-1>",self._roi_begin); self.canvas.bind("<B1-Motion>",self._roi_move); self.canvas.bind("<ButtonRelease-1>",self._roi_end)
        under=ttk.Frame(left); under.pack(fill="x",pady=(5,0))
        ttk.Label(under,text="Messbereich: Mit linker Maustaste im Bild aufziehen. Für eine einzelne Lampe möglichst nur Beam/beleuchtete Fläche markieren.").pack(side="left",fill="x",expand=True)
        ttk.Button(under,text="Messbereich = ganzes Bild",command=self._roi_full).pack(side="right")

        self.tabs=ttk.Notebook(right); self.tabs.pack(fill="both",expand=True)
        fixture_outer,self.tab_fixture=self._new_scrollable_tab(self.tabs)
        rig_outer,self.tab_rig=self._new_scrollable_tab(self.tabs)
        show_outer,self.tab_show=self._new_scrollable_tab(self.tabs)
        dataset_outer,self.tab_dataset=self._new_scrollable_tab(self.tabs)
        ambient_outer,self.tab_ambient=self._new_scrollable_tab(self.tabs)
        research_outer,self.tab_research=self._new_scrollable_tab(self.tabs)
        profiles_outer,self.tab_profiles=self._new_scrollable_tab(self.tabs)
        self.tabs.add(fixture_outer,text="1 Lampe"); self.tabs.add(rig_outer,text="2 Rig")
        self.tabs.add(show_outer,text="3 Show"); self.tabs.add(dataset_outer,text="4 Daten")
        self.tabs.add(ambient_outer,text="5 Hue")
        self.tabs.add(research_outer,text="6 Forschung")
        self.tabs.add(profiles_outer,text="Gelernt")
        self._build_fixture(); self._build_rig(); self._build_show(); self._build_dataset(); self._build_ambient(); self._build_research(); self._build_profiles()

    @staticmethod
    def _new_scrollable_tab(notebook):
        outer=ttk.Frame(notebook)
        canvas=tk.Canvas(outer,highlightthickness=0,borderwidth=0)
        scroll=ttk.Scrollbar(outer,orient="vertical",command=canvas.yview)
        content=ttk.Frame(canvas,padding=10)
        window_id=canvas.create_window((0,0),window=content,anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        content.bind("<Configure>",lambda _event:canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",lambda event:canvas.itemconfigure(window_id,width=max(1,event.width)))
        canvas.pack(side="left",fill="both",expand=True); scroll.pack(side="right",fill="y")
        return outer,content

    def _build_fixture(self):
        f=self.tab_fixture
        ttk.Label(f,text="Sichere visuelle Geräte-Kalibrierung",font=("Segoe UI",13,"bold")).pack(anchor="w")
        ttk.Label(f,text="JoLight schaltet nur die gewählte Lampe durch ihr bereits bekanntes, sicheres Profil. Strobe, Auto/Sound und Reset werden nicht getestet.",wraplength=430,justify="left").pack(anchor="w",pady=(4,10))
        mode=ttk.Frame(f); mode.pack(fill="x",pady=(0,8))
        ttk.Label(mode,text="Lernaufbau").pack(side="left")
        self.learning_mode_var=tk.StringVar(value="Offener Lernplatz (ohne Box)")
        ttk.Combobox(mode,textvariable=self.learning_mode_var,state="readonly",width=31,
                     values=("Offener Lernplatz (ohne Box)","JoCal-Referenzbox")).pack(side="right",fill="x",expand=True,padx=(8,0))
        row=ttk.Frame(f); row.pack(fill="x")
        ttk.Label(row,text="Lampe").pack(side="left")
        names=[p.name for p in self.engine.patches if p.enabled]
        self.fixture_var=tk.StringVar(value=names[0] if names else "")
        self.fixture_combo=ttk.Combobox(row,textvariable=self.fixture_var,state="readonly",values=names); self.fixture_combo.pack(side="left",fill="x",expand=True,padx=6)
        self.motion_safe=tk.BooleanVar(value=False)
        ttk.Checkbutton(f,text="Freier Bewegungsbereich aller angeschlossenen Moving Heads geprüft – Testbewegung erlauben",variable=self.motion_safe).pack(anchor="w",pady=(10,4))
        ttk.Button(f,text="🔎 Lampe im Bild automatisch finden (auch Bodenaufbau)",command=self._start_fixture_locator).pack(fill="x",pady=(4,5),ipady=3)
        self.loc_status=ttk.Label(f,text="Tipp für Bodenaufbau: Erst die Lampe automatisch finden. JoLight erkennt dann die OFF↔ON-Änderung statt einfach nur den hellsten Bereich im Zimmer.",wraplength=430,justify="left")
        self.loc_status.pack(anchor="w",pady=(0,8))
        ttk.Label(f,text="Für Pan/Tilt-Lernen weiterhin besser auf eine helle Wand/Decke zielen. Die direkte Lampenerkennung findet den Scheinwerfer selbst, ersetzt aber keinen sichtbaren Beamweg.",wraplength=430,justify="left").pack(anchor="w",pady=(0,10))
        self.autolearn_btn=ttk.Button(f,text="KURZ-AUTOPILOT – bis zu 3 Qualitätsversuche",command=self._start_autolearn)
        self.autolearn_btn.pack(fill="x",pady=(0,6),ipady=6)
        ttk.Label(f,text="Einmal sicher freigeben; danach übernimmt JoLight Kamera, Lampensuche, Messlauf, Belichtungsnachregelung und bis zu drei Qualitätsversuche.",wraplength=430,justify="left").pack(anchor="w",pady=(0,8))
        duration=ttk.Frame(f); duration.pack(fill="x",pady=(2,5))
        ttk.Label(duration,text="Langzeitdauer").pack(side="left")
        ttk.Combobox(duration,textvariable=self.long_duration_var,state="readonly",width=22,
                     values=("30 Minuten (Test)","1 Stunde","2 Stunden","4 Stunden","8 Stunden","Bis Stop")).pack(side="right")
        self.single_long_btn=ttk.Button(f,text="LANGZEIT – ausgewählte Lampe wiederholt lernen",
                                        command=lambda:self._start_long_learning(MODE_SINGLE))
        self.single_long_btn.pack(fill="x",pady=(0,7),ipady=5)
        self.cal_btn=ttk.Button(f,text="Lampen-Lernlauf starten",command=self._start_calibration); self.cal_btn.pack(fill="x",ipady=5)
        ttk.Button(f,text="Lernlauf abbrechen / normale Show",command=self._abort_all_learning).pack(fill="x",pady=5)
        self.cal_prog=ttk.Progressbar(f,maximum=100); self.cal_prog.pack(fill="x",pady=(8,3))
        self.cal_status=ttk.Label(f,text="Bereit.",wraplength=430,justify="left"); self.cal_status.pack(anchor="w")
        ttk.Separator(f).pack(fill="x",pady=12)
        self.metric_text=tk.Text(f,height=11,width=50,wrap="word",state="disabled"); self.metric_text.pack(fill="both",expand=True)


    def _build_rig(self):
        f=self.tab_rig
        ttk.Label(f,text="Lampen im Kamerabild automatisch zuordnen",font=("Segoe UI",13,"bold")).pack(anchor="w")
        ttk.Label(f,text="JoLight schaltet geeignete Lampen nacheinander einzeln auf eine sichere weiße Testhelligkeit. Die Kamera merkt sich, wo die sichtbare Reaktion auftaucht. So entsteht eine Zuordnung zwischen Patchname und realer Position im Bild.",wraplength=430,justify="left").pack(anchor="w",pady=(4,10))
        self.rig_motion_safe=tk.BooleanVar(value=False)
        ttk.Checkbutton(f,text="Moving Heads dürfen vor dem Test langsam auf Mittelposition fahren",variable=self.rig_motion_safe).pack(anchor="w",pady=(0,8))
        ttk.Label(f,text="Strobe, Auto/Sound, Reset und Hazer werden nicht verwendet. Der Test eignet sich am besten bei abgedunkeltem Raum und fester Kamera.",wraplength=430,justify="left").pack(anchor="w",pady=(0,10))
        ttk.Label(f,text="Mehrlampen-Testgruppe (jede Lampe bleibt einzeln isoliert):",font=("Segoe UI",10,"bold")).pack(anchor="w")
        self.rig_fixture_list=self._build_multi_fixture_selector(f)
        rig_duration=ttk.Frame(f); rig_duration.pack(fill="x",pady=(0,6))
        ttk.Label(rig_duration,text="Langzeitdauer").pack(side="left")
        ttk.Combobox(rig_duration,textvariable=self.long_duration_var,state="readonly",width=22,
                     values=("30 Minuten (Test)","1 Stunde","2 Stunden","4 Stunden","8 Stunden","Bis Stop")).pack(side="right")
        self.rig_btn=ttk.Button(f,text="Rig-Erkennung starten",command=self._start_rig_mapping); self.rig_btn.pack(fill="x",ipady=5)
        self.rig_long_btn=ttk.Button(f,text="RIG-LANGZEIT – ausgewählte Lampen lernen",
                                     command=lambda:self._start_long_learning(MODE_RIG))
        self.rig_long_btn.pack(fill="x",pady=(6,0),ipady=5)
        ttk.Label(f,text="Jede Lampe wird einzeln erkannt und vermessen; danach folgt ohne zusätzliche Schonpause direkt die nächste Lampe.",wraplength=430,justify="left").pack(anchor="w",pady=(5,0))
        ttk.Button(f,text="Abbrechen / normale Show",command=self._abort_rig_mapping).pack(fill="x",pady=5)
        self.rig_prog=ttk.Progressbar(f,maximum=100); self.rig_prog.pack(fill="x",pady=(8,3))
        self.rig_status=ttk.Label(f,text="Bereit.",wraplength=430,justify="left"); self.rig_status.pack(anchor="w")
        ttk.Separator(f).pack(fill="x",pady=10)
        self.rig_text=tk.Text(f,height=15,width=50,wrap="word",state="disabled"); self.rig_text.pack(fill="both",expand=True)

    def _build_show(self):
        f=self.tab_show
        ttk.Label(f,text="Gesamte Lichtshow beobachten",font=("Segoe UI",13,"bold")).pack(anchor="w")
        ttk.Label(f,text="Der Beobachter greift nicht in die DMX-Ausgabe ein. Er vergleicht die sichtbare Show mit Musik-/Szeneninformationen und misst u. a. Bewegung, Helligkeit, Abdeckung, Farben, Überbelichtung und sichtbare Flashs.",wraplength=430,justify="left").pack(anchor="w",pady=(4,10))
        
        ttk.Label(f,text="Rohvideo wird nicht gespeichert.").pack(anchor="w",pady=(0,6))
        self.observe_btn=ttk.Button(f,text="Beobachtung starten",command=self._toggle_observer); self.observe_btn.pack(fill="x",ipady=5)
        self.observe_status=ttk.Label(f,text="Noch keine Sitzung.",wraplength=430,justify="left"); self.observe_status.pack(anchor="w",pady=8)
        ttk.Label(f,text="Live-Messwerte",font=("Segoe UI",11,"bold")).pack(anchor="w",pady=(10,4))
        self.live_vars={k:tk.StringVar(value="—") for k in ("brightness","color","coverage","motion","over")}
        labels=(("Helligkeit","brightness"),("Farbe","color"),("Abdeckung","coverage"),("Bewegung","motion"),("Überbelichtet","over"))
        grid=ttk.Frame(f); grid.pack(fill="x")
        for r,(lab,key) in enumerate(labels):
            ttk.Label(grid,text=lab).grid(row=r,column=0,sticky="w",pady=2); ttk.Label(grid,textvariable=self.live_vars[key],font=("Consolas",10,"bold")).grid(row=r,column=1,sticky="e",pady=2)
        grid.columnconfigure(1,weight=1)
        ttk.Separator(f).pack(fill="x",pady=12)
        self.show_summary=tk.Text(f,height=13,width=50,wrap="word",state="disabled"); self.show_summary.pack(fill="both",expand=True)

    def _build_dataset(self):
        f=self.tab_dataset
        ttk.Label(f,text="Erkennungs-Datensammler",font=("Segoe UI",13,"bold")).pack(anchor="w")
        ttk.Label(f,text="Dieser Modus kombiniert wiederholte Rig-Zuordnung und vollständige Einzellampen-Messungen. Er sammelt zuerst belastbare Erkennungsdaten und verändert weder Kanalprofile noch die normale Lichtsteuerung.",wraplength=430,justify="left").pack(anchor="w",pady=(4,10))
        ttk.Label(f,text="Lampen für diesen Datensatz (Mehrfachauswahl möglich):",font=("Segoe UI",10,"bold")).pack(anchor="w")
        self.dataset_fixture_list=self._build_multi_fixture_selector(f)
        data_duration=ttk.Frame(f); data_duration.pack(fill="x",pady=(0,7))
        ttk.Label(data_duration,text="Sammeldauer").pack(side="left")
        ttk.Combobox(data_duration,textvariable=self.long_duration_var,state="readonly",width=22,
                     values=("30 Minuten (Test)","1 Stunde","2 Stunden","4 Stunden","8 Stunden","Bis Stop")).pack(side="right")
        ttk.Checkbutton(f,text="Kompakte OFF-/ON-/Differenzbilder speichern (kein Video)",variable=self.dataset_images_var).pack(anchor="w",pady=(0,5))
        ttk.Label(f,text="Die Bildpaare werden verkleinert und nur während kontrollierter Lampentests gespeichert. Pro Sitzung gilt eine feste Speichergrenze von 2 GB.",wraplength=430,justify="left").pack(anchor="w",pady=(0,10))
        self.dataset_long_btn=ttk.Button(f,text="DATENSAMMLER – ausgewählte Lampen nacheinander",
                                         command=lambda:self._start_long_learning(MODE_DATASET))
        self.dataset_long_btn.pack(fill="x",ipady=7)
        self.dataset_stop_btn=ttk.Button(f,text="Langzeitsitzung sicher beenden",command=self._abort_all_learning,state="disabled")
        self.dataset_stop_btn.pack(fill="x",pady=6)
        self.dataset_prog=ttk.Progressbar(f,mode="determinate",maximum=100); self.dataset_prog.pack(fill="x",pady=(8,4))
        self.dataset_status=ttk.Label(f,text="Noch keine Erkennungs-Datensitzung.",wraplength=430,justify="left")
        self.dataset_status.pack(anchor="w")
        ttk.Separator(f).pack(fill="x",pady=12)
        self.dataset_text=tk.Text(f,height=18,width=50,wrap="word",state="disabled"); self.dataset_text.pack(fill="both",expand=True)

    def _build_multi_fixture_selector(self, parent):
        eligible=self._eligible_learning_fixtures()
        box=tk.Listbox(parent,height=min(7,max(3,len(eligible))),
                       selectmode="extended",exportselection=False)
        for name in eligible:box.insert("end",name)
        # Start conservatively with the single fixture already selected in the
        # Lamp tab.  The user explicitly extends the group or presses "Alle".
        selected=self.fixture_var.get().strip() if hasattr(self,"fixture_var") else ""
        if selected in eligible:box.selection_set(eligible.index(selected))
        elif box.size():box.selection_set(0)
        box.pack(fill="x",pady=(3,3))
        actions=ttk.Frame(parent); actions.pack(fill="x",pady=(0,8))
        ttk.Button(actions,text="Alle",command=lambda:self._set_fixture_selection(box,True)).pack(side="left")
        ttk.Button(actions,text="Keine",command=lambda:self._set_fixture_selection(box,False)).pack(side="left",padx=4)
        return box

    def refresh_patch_selectors(self) -> None:
        """Synchronize names with the applied patch without expanding selection."""
        names=tuple(p.name for p in self.engine.patches if p.enabled)
        self.fixture_combo.configure(values=names)
        if self.fixture_var.get() not in names:
            self.fixture_var.set(names[0] if names else "")
        eligible=tuple(self._eligible_learning_fixtures())
        for box in (self.rig_fixture_list,self.dataset_fixture_list):
            previous=tuple(box.get(0,"end"))
            if previous==eligible:
                continue
            selected={previous[i] for i in box.curselection() if 0<=i<len(previous)}
            box.delete(0,"end")
            for name in eligible:box.insert("end",name)
            for i,name in enumerate(eligible):
                if name in selected:box.selection_set(i)
            box.configure(height=min(7,max(3,len(eligible))))

    @staticmethod
    def _set_fixture_selection(box, selected: bool) -> None:
        if selected and box.size():box.selection_set(0,"end")
        else:box.selection_clear(0,"end")

    def _selected_multi_fixtures(self, mode: str, eligible: list[str]) -> list[str]:
        box=getattr(self,"rig_fixture_list" if mode==MODE_RIG else "dataset_fixture_list",None)
        if box is None:return list(eligible)
        values=[]
        for index in box.curselection():
            name=str(box.get(index)).strip()
            if name in eligible:values.append(name)
        return list(dict.fromkeys(values))

    def _build_ambient(self):
        f=self.tab_ambient
        ttk.Label(f,text="Variable Grundbeleuchtung (Hue)",font=("Segoe UI",13,"bold")).pack(anchor="w")
        ttk.Label(
            f,
            text=("JoLight vermisst jede erreichbare Raumlampe einzeln im Kamerabild und erzeugt daraus "
                  "selbstständig niedrige, reproduzierbare Hintergrundszenen. Die Lampennamen müssen nicht "
                  "vorher geändert werden."),
            wraplength=430,justify="left",
        ).pack(anchor="w",pady=(4,10))
        row=ttk.Frame(f); row.pack(fill="x")
        ttk.Label(row,text="Bridge").pack(side="left")
        ttk.Entry(row,textvariable=self.ambient_host_var,width=20).pack(side="left",fill="x",expand=True,padx=6)
        ttk.Button(row,text="Suchen",command=self._ambient_discover).pack(side="left")
        ttk.Button(f,text="Bridge-Taste drücken + einmalig mit JoLight verbinden",command=self._ambient_pair).pack(fill="x",pady=(7,4),ipady=3)
        ttk.Button(f,text="Räume und Lampen neu laden",command=self._ambient_refresh).pack(fill="x",pady=(0,7))
        room=ttk.Frame(f); room.pack(fill="x",pady=(0,6))
        ttk.Label(room,text="Testbereich").pack(side="left")
        self.ambient_room_combo=ttk.Combobox(room,textvariable=self.ambient_room_var,state="readonly",width=28)
        self.ambient_room_combo.pack(side="right",fill="x",expand=True,padx=(8,0))
        self.ambient_room_combo.bind("<<ComboboxSelected>>",self._ambient_room_changed)
        ttk.Checkbutton(
            f,text="In Langzeittests automatisch als Grundbeleuchtung verwenden",
            variable=self.ambient_enabled_var,command=self._ambient_enabled_changed,
        ).pack(anchor="w",pady=(0,6))
        ttk.Label(
            f,
            text=("Sicherheitsgrenze: Start bei 3 %, automatische Steigerung nur bei zu schwachem Signal, "
                  "maximal 15 %. Bei Überbelichtung wird nicht weiter erhöht."),
            wraplength=430,justify="left",
        ).pack(anchor="w",pady=(0,8))
        self.ambient_status=ttk.Label(f,textvariable=self.ambient_status_var,wraplength=430,justify="left")
        self.ambient_status.pack(anchor="w",pady=(0,8))
        ttk.Label(f,text="Nur markierte Lampen werden im Test verändert:").pack(anchor="w")
        self.ambient_list=tk.Listbox(f,height=7,selectmode="extended",exportselection=False)
        self.ambient_list.pack(fill="x")
        ttk.Button(f,text="Markierte Lampen als Testgruppe speichern",command=self._ambient_save_selection).pack(fill="x",pady=(5,0))
        ttk.Button(f,text="Hue-Testgruppe jetzt auf 100 % stellen",command=self._ambient_restore_last_session).pack(fill="x",pady=(5,0))
        ttk.Separator(f).pack(fill="x",pady=10)
        ttk.Label(
            f,
            text=("Präzisionsläufe bleiben mit ausgeschalteter Grundbeleuchtung. Nur der Erkennungs-Datensammler "
                  "wechselt danach automatisch zwischen dunkel, warm, neutral, kühl, links/rechts und niedrigen "
                  "Farbszenen. Beim Ende, Abbruch oder Fehler schaltet JoLight die Testgruppe auf 100 %."),
            wraplength=430,justify="left",
        ).pack(anchor="w")

    def _build_research(self):
        f=self.tab_research
        ttk.Label(f,text="Fixture-Forscher (Labor)",font=("Segoe UI",13,"bold")).pack(anchor="w")
        ttk.Label(
            f,
            text=("Dieser getrennte Labormodus fährt bei genau einer ausgewählten Lampe die Rohwerte ihrer "
                  "DMX-Kanäle ab. Kameraänderungen, Wertebereiche und Kanalabhängigkeiten werden als "
                  "Kandidatenprofil gespeichert. Das aktive Fixture wird niemals automatisch überschrieben."),
            wraplength=430,justify="left",
        ).pack(anchor="w",pady=(4,10))
        selected=ttk.Frame(f); selected.pack(fill="x",pady=(0,6))
        ttk.Label(selected,text="Ausgewählte Lampe").pack(side="left")
        ttk.Label(selected,textvariable=self.fixture_var,font=("Segoe UI",10,"bold")).pack(side="right")
        row=ttk.Frame(f); row.pack(fill="x",pady=(0,6))
        ttk.Label(row,text="Testtiefe").pack(side="left")
        ttk.Combobox(row,textvariable=self.research_mode_var,state="readonly",width=31,values=(
            "Vollständig 0–255 + Interaktionen","Vollständig 0–255","Schnelltest (16er-Raster)",
        )).pack(side="right",fill="x",expand=True,padx=(8,0))
        ttk.Checkbutton(f,text="Geschlossene bzw. kontrollierte Testumgebung bestätigt",
                        variable=self.research_lab_var).pack(anchor="w",pady=(2,3))
        ttk.Checkbutton(f,text="Strobe, Auto, Sound, Reset und unbekannte Werte ausdrücklich zulassen",
                        variable=self.research_effects_var).pack(anchor="w",pady=3)
        ttk.Checkbutton(f,text="Nur diese eine Lampe physisch isoliert; keine Hazer/Lüfter im Aufbau",
                        variable=self.research_physical_var).pack(anchor="w",pady=3)
        ttk.Label(f,text="Moving Heads benötigen zusätzlich die Bewegungsfreigabe im Reiter ‚1 Lampe‘. BLACKOUT, Kameraausfall oder DMX AUS pausieren den Lauf sofort.",
                  wraplength=430,justify="left").pack(anchor="w",pady=(4,9))
        self.research_start_btn=ttk.Button(f,text="VOLLSTÄNDIGE FIXTURE-FORSCHUNG STARTEN",command=self._start_fixture_research)
        self.research_start_btn.pack(fill="x",ipady=6)
        actions=ttk.Frame(f); actions.pack(fill="x",pady=5)
        self.research_pause_btn=ttk.Button(actions,text="Pausieren",command=self._toggle_fixture_research,state="disabled")
        self.research_pause_btn.pack(side="left",fill="x",expand=True)
        self.research_resume_btn=ttk.Button(actions,text="Unterbrochenen Lauf fortsetzen",command=self._resume_fixture_research)
        self.research_resume_btn.pack(side="left",fill="x",expand=True,padx=(5,0))
        ttk.Button(f,text="Messung abschließen und Kandidatenprofil erzeugen",command=self._finish_fixture_research_early).pack(fill="x",pady=(0,6))
        self.research_prog=ttk.Progressbar(f,maximum=100); self.research_prog.pack(fill="x",pady=(5,3))
        ttk.Label(f,textvariable=self.research_status_var,wraplength=430,justify="left").pack(anchor="w")
        ttk.Separator(f).pack(fill="x",pady=10)
        self.research_text=tk.Text(f,height=16,width=50,wrap="word",state="disabled")
        self.research_text.pack(fill="both",expand=True)
        checkpoint=self.sessions.load_fixture_research_checkpoint()
        if checkpoint:
            state=dict(checkpoint.get("state") or {})
            self.research_status_var.set(
                f"Fortsetzbarer Lauf: {state.get('fixture','Lampe')} ab Schritt {int(state.get('next_index',0))+1}."
            )

    def _research_mode_key(self) -> str:
        label=self.research_mode_var.get()
        if label.startswith("Schnelltest"):return RESEARCH_QUICK
        if label == "Vollständig 0–255":return RESEARCH_FULL
        return RESEARCH_FULL_INTERACTIONS

    @staticmethod
    def _research_metric_record(metric) -> dict:
        # Research validators use clipping over all crop pixels. The
        # normal analyzer's overexposed_fraction is instead local support.
        if metric.frame_clipping_fraction is None:
            raise ValueError("Frame-relative clipping measurement is missing")
        return {
            "timestamp":float(metric.timestamp),"brightness":float(metric.brightness),
            "saturation":float(metric.saturation),"dominant_rgb":list(metric.dominant_rgb),
            "bright_fraction":float(metric.bright_fraction),
            "overexposed_fraction":float(metric.frame_clipping_fraction),
            "local_contrast":float(metric.local_contrast),
            "centroid_x":metric.centroid_x,"centroid_y":metric.centroid_y,
            "motion":float(metric.motion),"sharpness":float(metric.sharpness),
        }

    def _research_patch(self, fixture: str):
        return next((patch for patch in self.engine.patches if patch.enabled and patch.name==fixture),None)

    def _prepare_fixture_research(self, fixture, profile):
        if self._long_plan is not None or self._autolearn_active or self._cal is not None or self._loc_active or self._rig_active:
            return False
        try:
            patch=raw_research_fixture(self.engine.patches,fixture)
            if patch.profile!=profile.key:
                raise PermissionError("Fixture-Profil geändert")
            if not (self.research_lab_var.get() and self.research_effects_var.get()
                    and self.research_physical_var.get()):
                raise PermissionError("Isolierten Aufbau, Rohwertbereiche und kontrollierte Testumgebung ausdrücklich bestätigen")
        except (ValueError,PermissionError) as exc:
            messagebox.showwarning("Fixture-Forschung",str(exc),parent=self)
            return False
        return self._claim_owned_test("Fixture-Forschung – Laborfreigabe",(fixture,),raw=True)

    def _start_fixture_research(self) -> None:
        if self._research is not None:
            messagebox.showinfo("Fixture-Forschung","Es läuft bereits eine Fixture-Forschung.",parent=self); return
        fixture=self.fixture_var.get().strip(); patch=self._research_patch(fixture)
        if patch is None:
            messagebox.showinfo("Fixture-Forschung","Bitte im Reiter ‚1 Lampe‘ genau eine aktive Lampe auswählen.",parent=self); return
        profile=PROFILES[patch.profile]
        if not self._prepare_fixture_research(fixture,profile):return
        # Mechanical discovery must never inherit a manually selected crop.
        self._roi=(0.0,0.0,1.0,1.0)
        mode=self._research_mode_key(); allow_physical=False
        try:
            plan=build_research_plan(patch.profile,profile.channels,mode,allow_physical_output=allow_physical)
            if not plan.steps:raise RuntimeError("Keine freigegebenen Forschungsschritte vorhanden")
            beam_hint=None
            if beam_hint:
                plan=apply_beam_target(plan,float(beam_hint["pan"]),float(beam_hint["tilt"]))
            folder=self.sessions.start_fixture_research_session(
                fixture,patch.profile,profile.channels,self._camera_source_record(),plan.snapshot(),
            )
        except Exception as exc:
            self._release_owned_test()
            messagebox.showerror("Fixture-Forschung",str(exc),parent=self); return
        optical_state=BeamResearchState.with_hint(beam_hint)
        self._research={"fixture":fixture,"profile":patch.profile,"channels":profile.channels,"plan":plan,
                        "folder":folder,"index":0,"next_index":0,"paused":False,"allow_physical":allow_physical,
                        "observations":[],"errors":[],"optical_state":optical_state,
                        "camera_id":self._camera_source_record(),"camera_connection":self.cap,
                        "patch_fingerprint":self.engine.patch_fingerprint()}
        self.research_start_btn.config(state="disabled"); self.research_pause_btn.config(state="normal",text="Pausieren")
        if self.mobile_auto_var.get():self._start_mobile_monitor(silent=True)
        self._apply_research_step(0)

    def _research_state(self, next_index: int | None=None) -> dict:
        research=self._research or {}; plan=research.get("plan")
        index=int(research.get("next_index",0) if next_index is None else next_index)
        return {
            "fixture":research.get("fixture",""),"profile":research.get("profile",""),
            "channels":int(research.get("channels",0)),"mode":getattr(plan,"mode",RESEARCH_FULL_INTERACTIONS),
            "allow_physical_output":bool(research.get("allow_physical",False)),"next_index":index,
            "paused":bool(research.get("paused",False)),"updated_at":time.time(),
            "camera_id":research.get("camera_id"),"patch_fingerprint":research.get("patch_fingerprint"),
            "roi":list(self._roi),"observation_count":len(research.get("observations") or []),
            "optical_state":research.get("optical_state").snapshot() if research.get("optical_state") else {},
            "validation_resume_index":research.get("validation_resume_index"),
        }

    def _checkpoint_fixture_research(self, next_index: int | None=None) -> None:
        if self._research is None:return
        try:self.sessions.checkpoint_fixture_research(self._research["folder"],self._research_state(next_index))
        except Exception as exc:self.log(f"Fixture-Forschungscheckpoint fehlgeschlagen: {exc}")

    def _apply_research_step(self, index: int) -> None:
        research=self._research
        if research is None:return
        plan=research["plan"]
        if index>=len(plan.steps):
            self._complete_fixture_research("Vollständige Messung abgeschlossen.",completed=True); return
        step=plan.steps[index]
        hint=research_hints(research["profile"],research["channels"])[step.channel-1]
        optical=research["optical_state"]
        # Validation itself observes the complete frame. Every ordinary step is
        # cropped according to the channel semantics, not its channel number.
        self._roi=((0.0,0.0,1.0,1.0) if step.phase=="baseline" and optical.needs_validation
                   else measurement_roi_for_hint(hint,optical.roi))
        research["index"]=index; research["next_index"]=index
        try:
            if not self._test_raw:raise PermissionError("Laborfreigabe fehlt")
            raw_research_fixture(self.engine.patches,research["fixture"])
            if not self._test_binding_current():raise PermissionError("Laborbindung nicht aktuell")
            frame=self.engine.fixture_research_frame(
                research["fixture"],step.values,lab_authorized=self._test_raw,
                allow_position_takeover=bool(self.motion_safe.get()),
            )
            self._set_owned_override(frame,research["fixture"])
        except Exception as exc:
            self._pause_fixture_research(f"Testframe fehlgeschlagen: {exc}"); return
        research["index"]=index; research["next_index"]=index
        research["step_started"]=time.monotonic(); research["paused"]=False
        self._research_samples=[]
        percent=100.0*index/max(1,len(plan.steps)); self.research_prog["value"]=percent
        remaining=max(0.0,sum(item.dwell_s for item in plan.steps[index:]))
        self.research_status_var.set(
            f"{step.label} • Schritt {index+1}/{len(plan.steps)} • Rest ca. {format_duration(remaining)}"
        )
        self._update_mobile_monitor(self.research_status_var.get(),running=True)

    def _fixture_research_frame_tick(self) -> None:
        research=self._research
        if research is None or research.get("paused"):return
        if self.last_metric is not None:self._research_samples.append(self._research_metric_record(self.last_metric))
        plan=research["plan"]; index=int(research["index"]); step=plan.steps[index]
        if time.monotonic()-float(research.get("step_started",0)) < step.dwell_s:return
        record={
            "step_index":index,"channel":step.channel,"value":step.value,"phase":step.phase,
            "label":step.label,"raw_values":list(step.values),"dwell_s":step.dwell_s,
            "metrics":aggregate_metric_samples(self._research_samples),"roi":list(self._roi),
        }
        try:self.sessions.append_fixture_research_observation(research["folder"],record)
        except Exception as exc:
            self._pause_fixture_research(f"Messwert konnte nicht gespeichert werden: {exc}"); return
        research["observations"].append(record); next_index=index+1; research["next_index"]=next_index
        if step.phase=="scan" and step.channel==3 and step.value==255 and research["profile"] in {"spotone_11","washq_14"}:
            pan,tilt,confidence=choose_visible_beam_target(research["observations"])
            optical=research["optical_state"]
            accepted=optical.axis_scan_finished(pan,tilt,confidence)
            if accepted:research["plan"]=apply_beam_target(research["plan"],pan,tilt,from_index=next_index)
            tested=sum(1 for row in research["observations"] if row.get("phase")=="scan" and row.get("channel") in (1,3)
                       and (row.get("metrics") or {}))
            target_event={"kind":"beam_target","channel":0,"value":0,"phase":"event","metrics":{},
                          "payload":{"fixture":research["fixture"],"pan":pan,"tilt":tilt,"score":confidence,
                                     "accepted":False,"scan_candidate_accepted":accepted,
                                     "source":"fixture_research_axis_scan",
                                     "positions_tested":tested}}
            try:
                self.sessions.append_fixture_research_observation(research["folder"],target_event)
                research["observations"].append(target_event)
            except Exception as exc:
                self._pause_fixture_research(f"Target-Diagnose konnte nicht gespeichert werden: {exc}")
                return
        # The first optical baseline is deliberately measured full-frame. It is
        # the short, fresh validation required before trusting a stored/derived target.
        optical=research["optical_state"]
        if step.phase=="baseline" and step.channel>=5 and optical.needs_validation:
            roi,reason=optical.validate(record["metrics"])
            self._roi=tuple(roi) if roi else (0.0,0.0,1.0,1.0)
            target=optical.target
            validation={"kind":"beam_target","channel":0,"value":0,"phase":"event","metrics":{},
                        "payload":{"stage":"beam_roi_validation","message":reason,"accepted":bool(roi),
                                   "fixture":research["fixture"],"pan":target[0],"tilt":target[1],
                                   "score":optical.score,"source":optical.source or "unknown",
                                   "positions_tested":0,"roi":list(self._roi)}}
            try:
                self.sessions.append_fixture_research_observation(research["folder"],validation)
                research["observations"].append(validation)
            except Exception as exc:
                self._pause_fixture_research(f"ROI-Diagnose konnte nicht gespeichert werden: {exc}")
                return
        validation_resume_index=research.get("validation_resume_index")
        if validation_resume_index is not None and step.phase=="baseline" and step.channel>=5:
            if optical.needs_validation:
                next_index=index  # bounded retry of the safe optical baseline
            else:
                next_index=int(validation_resume_index)
                research.pop("validation_resume_index",None)
        if next_index%16==0 or step.phase!="scan":self._checkpoint_fixture_research(next_index)
        self._apply_research_step(next_index)

    def _pause_fixture_research(self,reason,*,is_error=True):
        research=self._research
        if research is None or research.get("paused"):return
        self._release_owned_test()
        research["paused"]=True
        event={"kind":"error" if is_error else "research_event","channel":0,"value":0,
               "phase":"event","metrics":{},"payload":{"stage":"fixture_research",
                       "message":str(reason)[:2000],"fatal":False}}
        try:
            self.sessions.append_fixture_research_observation(research["folder"],event)
            research["observations"].append(event)
            if is_error:research["errors"].append(event["payload"])
            self.sessions.pause_fixture_research(research["folder"],self._research_state())
        except Exception as exc:
            self.sessions.abandon_fixture_research(research["folder"])
            self._research=None
            self.research_start_btn.config(state="normal")
            self.research_pause_btn.config(state="disabled",text="Pausieren")
            self.research_status_var.set(f"Unterbrochen – Checkpoint unbestätigt: {exc}")
            return
        self.research_pause_btn.config(state="normal",text="Fortsetzen")
        self.research_status_var.set(f"PAUSIERT – {reason}")
        self._update_mobile_monitor(reason,running=False)

    def _toggle_fixture_research(self):
        if self._research is None:return
        if self._research.get("paused"):
            self._resume_fixture_research()
        else:
            self._pause_fixture_research("manuell pausiert",is_error=False)

    def _resume_fixture_research(self):
        research=self._research
        if research is None or not research.get("paused"):
            messagebox.showinfo("Fixture-Forschung","Nur ein im selben Fenster pausierter Lauf ist fortsetzbar.",parent=self)
            return
        try:
            checkpoint=self.sessions.load_fixture_research_checkpoint()
            if checkpoint is None:raise ValueError("Kein bestätigter Checkpoint")
            state=checkpoint["state"]
            fixture=research["fixture"]
            patch=raw_research_fixture(self.engine.patches,fixture)
            if (research.get("camera_connection") is not self.cap or
                    state["camera_id"]!=self._camera_source_record() or
                    json.dumps(state["patch_fingerprint"],sort_keys=True)!=json.dumps(self.engine.patch_fingerprint(),sort_keys=True)
                    or state["profile"]!=patch.profile or state["fixture"]!=fixture
                    or state["channels"]!=PROFILES[patch.profile].channels):
                raise PermissionError("Kamera oder isoliertes Patch wurde geändert")
            next_index=int(state.get("validation_resume_index") if state.get("validation_resume_index") is not None else state["next_index"])
            if next_index<len(research["plan"].steps) and research["plan"].steps[next_index].phase=="command_confirm":
                if not messagebox.askyesno("Unterbrochener Gerätebefehl",
                    "Dieser Rohbefehl könnte bereits ausgelöst worden sein. Den konkreten Schritt im isolierten Aufbau erneut ausführen?",parent=self):
                    return
            self.fixture_var.set(fixture)
            if not self._prepare_fixture_research(fixture,PROFILES[patch.profile]):return
            optical=BeamResearchState.from_snapshot(state.get("optical_state"))
            optical.require_fresh_validation()
            plan=research["plan"]
            start,validation_resume=research_validation_resume_indices(plan,next_index,optical.needs_validation)
            if optical.target:
                plan=apply_beam_target(plan,optical.target[0],optical.target[1],from_index=start)
            receipt=self.sessions.resume_fixture_research(research["folder"])
            research["observations"]=list(receipt.observations)
            research.update(plan=plan,optical_state=optical,index=start,next_index=start,
                            paused=False,validation_resume_index=validation_resume)
            self._roi=(0.,0.,1.,1.)
            self.research_pause_btn.config(text="Pausieren")
            self._apply_research_step(start)
        except Exception as exc:
            self._release_owned_test()
            if not research.get("paused"):
                self._pause_fixture_research("Fortsetzung unbestätigt: "+str(exc))
            messagebox.showerror("Fixture-Forschung",str(exc),parent=self)

    def _finish_fixture_research_early(self) -> None:
        if self._research is None:
            messagebox.showinfo("Fixture-Forschung","Es läuft keine Fixture-Forschung.",parent=self); return
        if not messagebox.askyesno("Fixture-Forschung","Messung jetzt mit dem bisherigen Datenstand abschließen? Sie kann danach nicht mehr fortgesetzt werden.",parent=self):return
        self._complete_fixture_research("Messung vom Benutzer mit Teilergebnis abgeschlossen.",completed=False)

    def _complete_fixture_research(self, reason: str, *, completed: bool=False) -> None:
        research=self._research
        if research is None:return
        self._release_owned_test()
        if research.get("paused"):
            try:
                receipt=self.sessions.resume_fixture_research(research["folder"])
                research["observations"]=list(receipt.observations)
                research["paused"]=False
            except Exception as exc:
                self.sessions.abandon_fixture_research(research["folder"])
                self._research=None
                self.research_start_btn.config(state="normal")
                self.research_status_var.set(f"Kandidatenabschluss unbestätigt: {exc}")
                return
            completed=False
        candidate=build_candidate_profile(research["fixture"],research["profile"],research["channels"],research["observations"])
        optical=research["optical_state"]
        if optical.phase==BEAM_VALIDATED and optical.target and optical.roi:
            candidate["beam_target"]=list(optical.target)
            candidate["beam_target_source"]=str(optical.source or "unknown")
            candidate["beam_target_confidence"]=round(optical.score,4)
        candidate["measurement_roi"]={"roi":list(optical.roi or (0,0,1,1)),
                                      "source":"validated_beam_target" if optical.roi else "full_frame_fallback",
                                      "reason":optical.reason}
        report=""; error=""
        try:
            plan_steps=len(research["plan"].steps)
            completion=research_completion_state(int(research.get("next_index",0)),plan_steps,completed)
            state=self._research_state(int(completion["next_index"]))
            state.update(completion)
            self.sessions.finish_fixture_research(research["folder"],state,candidate,reason)
            report=build_support_bundle(research["folder"],app_version=APP_VERSION,output_dir=self.private_root/"support",max_image_bytes=0,extra_errors=research.get("errors") or []).path
        except Exception as exc:
            error=str(exc); self.log(f"Fixture-Forschungsabschluss fehlgeschlagen: {exc}")
            try:self.sessions.abandon_fixture_research(research["folder"])
            except (ValueError,RuntimeError):pass
        tested=sum(int(item.get("tested_values",0)) for item in candidate["candidate_channels"])
        complete=int(candidate.get("complete_channels",0)); channels=int(candidate.get("channels",0))
        target=optical.target if optical.phase==BEAM_VALIDATED else None
        target_text=(f"Pan {target[0]:.3f} / Tilt {target[1]:.3f}" if isinstance(target,(list,tuple)) and len(target)==2 else "nicht ermittelt")
        summary=(f"{reason}\n\nFixture: {research['fixture']}\nProfil: {research['profile']}\n"
                 f"Kameramessungen: {len(research['observations'])}\nGetestete Kanalwerte: {tested}\n"
                 f"Vollständig erfasste Kanäle: {complete}/{channels}\nErstes sichtbares Testziel: {target_text}\nKandidatenprofil: {research['folder']}\n"
                 + (f"\nUpload-ZIP:\n{report}" if report else f"\nZIP-Fehler: {error}"))
        self._set_text(self.research_text,summary); self.research_status_var.set(reason)
        self.research_prog["value"]=100 if complete==channels else self.research_prog["value"]
        self._update_mobile_monitor(reason,running=False)
        self._research=None; self._research_samples=[]
        self.research_start_btn.config(state="normal"); self.research_pause_btn.config(state="disabled",text="Pausieren")
        self.vision_dmx_unlock.set(False)
        self.vision_dmx_status.config(text="GESPERRT – Fixture-Forschung beendet; Rohkanaltests erneut freigeben")

    def _ambient_selected_ids(self) -> tuple[str,...]:
        if not hasattr(self,"ambient_list"):return self._hue_config.selected_light_ids
        if not self._ambient_list_ids:return self._hue_config.selected_light_ids
        chosen=[]
        for index in self.ambient_list.curselection():
            if 0<=int(index)<len(self._ambient_list_ids):chosen.append(self._ambient_list_ids[int(index)])
        return tuple(dict.fromkeys(chosen))

    def _ambient_config_for_ui(self, *, enabled: bool | None=None,
                               selected: tuple[str,...] | None=None,
                               room: HueRoom | None=None) -> HueConfig:
        selected_ids=self._ambient_selected_ids() if selected is None else tuple(selected)
        selected_room=room or self._ambient_room_by_label.get(self.ambient_room_var.get())
        host=self.ambient_host_var.get().strip()
        if self._hue_config.username and host!=self._hue_config.host:
            raise HueBridgeError("Andere Bridge muss ausdrücklich neu gekoppelt werden")
        return HueConfig(
            host=host,username=self._hue_config.username,
            bridge_id=self._hue_config.bridge_id,
            enabled=bool(self.ambient_enabled_var.get() if enabled is None else enabled),
            selected_light_ids=selected_ids,
            room_id=selected_room.group_id if selected_room else self._hue_config.room_id,
            room_name=selected_room.name if selected_room else self._hue_config.room_name,
        )

    def _ambient_update_rooms(self, rooms: list[HueRoom]) -> HueRoom | None:
        self._hue_rooms=list(rooms); self._ambient_room_by_label={}
        labels=[]
        for room in rooms:
            label=f"{room.name} ({len(room.light_ids)} Lampen)"
            self._ambient_room_by_label[label]=room; labels.append(label)
        if hasattr(self,"ambient_room_combo"):self.ambient_room_combo.config(values=labels)
        chosen=preferred_room(rooms,self._hue_config.room_id,self._hue_config.room_name)
        if chosen:
            for label,item in self._ambient_room_by_label.items():
                if item.group_id==chosen.group_id:self.ambient_room_var.set(label); break
        elif labels and self.ambient_room_var.get() not in labels:self.ambient_room_var.set("")
        return chosen

    def _ambient_room_changed(self, _event=None) -> None:
        if self._long_plan is not None or self._ambient_original_state:
            self.ambient_status_var.set("Hue-Einstellungen während eines laufenden Tests gesperrt")
            return
        try:
            if self._hue_store.load_pending_restore():
                self.ambient_status_var.set("Offene Hue-Wiederherstellung vor Änderungen abschließen")
                return
        except Exception as exc:
            self.ambient_status_var.set("Hue-Konfiguration unbestätigt")
            return
        room=self._ambient_room_by_label.get(self.ambient_room_var.get())
        if room is None:return
        selected=tuple(light_id for light_id in room.light_ids)
        self._ambient_render_lights(self._hue_lights,selected)
        try:
            self._hue_config=self._ambient_config_for_ui(selected=selected,room=room)
            self._hue_store.save(self._hue_config)
            self.ambient_status_var.set(f"Testbereich ‚{room.name}‘ gespeichert: {len(selected)} Lampen ausgewählt.")
        except Exception as exc:self.ambient_status_var.set(f"Raumauswahl konnte nicht gespeichert werden: {exc}")

    def _ambient_save_selection(self) -> None:
        if self._long_plan is not None or self._ambient_original_state:
            self.ambient_status_var.set("Hue-Einstellungen während eines laufenden Tests gesperrt")
            return
        try:
            if self._hue_store.load_pending_restore():
                self.ambient_status_var.set("Offene Hue-Wiederherstellung vor Änderungen abschließen")
                return
        except Exception as exc:
            self.ambient_status_var.set("Hue-Konfiguration unbestätigt")
            return
        selected=self._ambient_selected_ids()
        if not selected:
            messagebox.showwarning("Hue-Testgruppe","Bitte mindestens eine erreichbare Lampe markieren.",parent=self); return
        try:
            self._hue_config=self._ambient_config_for_ui(selected=selected)
            self._hue_store.save(self._hue_config)
            self.ambient_status_var.set(f"Testgruppe gespeichert: Nur {len(selected)} markierte Lampen werden verwendet.")
        except Exception as exc:messagebox.showerror("Hue-Testgruppe",str(exc),parent=self)

    def _ambient_enabled_changed(self) -> None:
        previous=self._hue_config
        if self._long_plan is not None or self._ambient_original_state:
            self.ambient_enabled_var.set(previous.enabled)
            self.ambient_status_var.set("Hue-Einstellungen während eines laufenden Tests gesperrt")
            return
        try:
            if self._hue_store.load_pending_restore():
                self.ambient_enabled_var.set(previous.enabled)
                self.ambient_status_var.set("Offene Hue-Wiederherstellung vor Änderungen abschließen")
                return
        except Exception:
            self.ambient_enabled_var.set(previous.enabled)
            self.ambient_status_var.set("Hue-Konfiguration unbestätigt")
            return
        enabled=bool(self.ambient_enabled_var.get())
        if enabled and not previous.username:
            self.ambient_enabled_var.set(previous.enabled)
            messagebox.showinfo("Hue-Umgebungslicht","Bitte JoLight zuerst einmalig über die Bridge-Taste verbinden.",parent=self)
            return
        try:
            proposed=self._ambient_config_for_ui(enabled=enabled)
            self._hue_store.save(proposed)
            self._hue_config=proposed
        except Exception as exc:
            self.ambient_enabled_var.set(previous.enabled)
            self.ambient_status_var.set(f"Einstellung konnte nicht gespeichert werden: {exc}")

    def _ambient_restore_last_session(self):
        if self._long_plan is not None:
            messagebox.showwarning("Hue","Bitte laufenden Test zuerst beenden.",parent=self)
            return
        try:
            snapshot=self._hue_store.load_pending_restore() or self._hue_store.load_last_restore()
            if not snapshot:
                messagebox.showinfo("Hue","Kein gespeicherter früherer Zustand vorhanden.",parent=self)
                return
            if not set(snapshot)<=set(self._hue_config.selected_light_ids):
                raise HueBridgeError("Gespeicherte Testgruppe stimmt nicht mit der aktuellen Auswahl überein")
            if not messagebox.askyesno("Hue-Wiederherstellung",
                  f"Die ursprünglichen Zustände von {len(snapshot)} ausgewählten Lampen wiederherstellen?",parent=self):
                return
            client=HueBridgeClient(self._hue_config.host,self._hue_config.username)
            client.authorize_control(self._hue_config.bridge_id,snapshot.keys(),local_operator_confirmed=True)
            try:
                self._hue_store.save_pending_restore(snapshot)
                report=client.restore_state(snapshot,max_attempts=4,verification_reads=2)
                self._hue_store.clear_pending_restore()
                self.ambient_status_var.set(f"Frühere Zustände wiederhergestellt ({report.verification_reads} Prüflesungen).")
            except HueRestoreError as exc:
                failed={k:snapshot[k] for k in exc.report.failed_lights if k in snapshot}
                if failed:self._hue_store.save_pending_restore(failed)
                raise
            finally:
                client.revoke_control()
        except Exception as exc:
            self.ambient_status_var.set("Hue-Wiederherstellung nicht bestätigt")
            messagebox.showerror("Hue-Wiederherstellung",str(exc),parent=self)

    def _ambient_discover(self) -> None:
        if self._long_plan is not None or self._ambient_original_state:
            self.ambient_status_var.set("Hue-Einstellungen während eines laufenden Tests gesperrt")
            return
        try:
            if self._hue_store.load_pending_restore():
                self.ambient_status_var.set("Offene Hue-Wiederherstellung vor Änderungen abschließen")
                return
        except Exception as exc:
            self.ambient_status_var.set("Hue-Konfiguration unbestätigt")
            return
        self.ambient_status_var.set("Suche Hue Bridge im lokalen Netzwerk …"); self.update_idletasks()
        bridges=discover_hue_bridges(timeout=1.8)
        if not bridges:
            self.ambient_status_var.set("Keine Bridge automatisch gefunden. Die lokale IP kann rechts neben ‚Bridge‘ eingetragen werden.")
            return
        answer=simpledialog.askinteger("Hue-Bridge auswählen","\n".join(f"{i+1}: {b.name} – {b.host}" for i,b in enumerate(bridges)),
                                     minvalue=1,maxvalue=len(bridges),parent=self)
        if answer is None:return
        bridge=bridges[answer-1]; self.ambient_host_var.set(bridge.host)
        self.ambient_status_var.set(f"Bridge gefunden: {bridge.host}. Jetzt Bridge-Taste drücken und verbinden.")

    def _ambient_pair(self) -> None:
        if self._long_plan is not None or self._ambient_original_state:
            self.ambient_status_var.set("Hue-Einstellungen während eines laufenden Tests gesperrt")
            return
        try:
            if self._hue_store.load_pending_restore():
                self.ambient_status_var.set("Offene Hue-Wiederherstellung vor Änderungen abschließen")
                return
        except Exception as exc:
            self.ambient_status_var.set("Hue-Konfiguration unbestätigt")
            return
        host=self.ambient_host_var.get().strip()
        if not host:
            messagebox.showinfo("Hue verbinden","Bitte zuerst die Bridge suchen oder ihre lokale IP eintragen.",parent=self); return
        self.ambient_status_var.set("Kopplung läuft …"); self.update_idletasks()
        try:
            if self._hue_store.load_pending_restore():
                raise HueBridgeError("Zuerst offene Zustandswiederherstellung abschließen")
            if not messagebox.askyesno("Hue verbinden","Bridge-Taste an genau der ausgewählten Bridge gedrückt? Dort koppeln?",parent=self):
                return
            client=HueBridgeClient(host); username=client.pair(local_operator_confirmed=True)
            info=client.bridge_info(); lights=client.lights(); rooms=client.rooms()
            self._hue_client=client; self._hue_lights=lights
            chosen=None
            selected=()
            self._hue_config=HueConfig(
                host=host,username=username,bridge_id=info.bridge_id,enabled=False,
                selected_light_ids=selected,room_id=chosen.group_id if chosen else "",
                room_name=chosen.name if chosen else "",
            )
            self._hue_store.save(self._hue_config); self.ambient_enabled_var.set(False)
            self._ambient_update_rooms(rooms); self._ambient_render_lights(lights,selected)
            reachable=sum(item.reachable for item in lights)
            if chosen:
                self.ambient_status_var.set(f"Verbunden mit {info.name}: Testbereich ‚{chosen.name}‘ mit {len(selected)} Lampen ausgewählt.")
            else:
                self.ambient_status_var.set(f"Verbunden mit {info.name}: {reachable} Lampen erreichbar. Bitte Testbereich oder Lampen auswählen.")
        except Exception as exc:
            self.ambient_status_var.set(str(exc))
            messagebox.showerror("Hue verbinden",str(exc),parent=self)

    def _ambient_render_lights(self, lights: list[HueLight], selected: tuple[str,...] | None=None) -> None:
        if not hasattr(self,"ambient_list"):return
        selected_ids=set(self._hue_config.selected_light_ids if selected is None else selected)
        self.ambient_list.delete(0,"end"); self._ambient_list_ids=[]
        for item in lights:
            state="erreichbar" if item.reachable else "nicht erreichbar"
            capabilities=[]
            if item.supports_color:capabilities.append("Farbe")
            if item.supports_temperature:capabilities.append("Weißton")
            suffix=" / ".join(capabilities) or item.light_type or "Licht"
            self.ambient_list.insert("end",f"{item.name} – {state} – {suffix}")
            self._ambient_list_ids.append(item.light_id)
            if item.reachable and item.light_id in selected_ids:self.ambient_list.selection_set("end")

    def _ambient_refresh(self, silent: bool=False) -> None:
        if self._long_plan is not None or self._ambient_original_state:
            self.ambient_status_var.set("Hue-Einstellungen während eines laufenden Tests gesperrt")
            return
        try:
            if self._hue_store.load_pending_restore():
                self.ambient_status_var.set("Offene Hue-Wiederherstellung vor Änderungen abschließen")
                return
        except Exception as exc:
            self.ambient_status_var.set("Hue-Konfiguration unbestätigt")
            return
        host=self.ambient_host_var.get().strip() or self._hue_config.host
        if not host or not self._hue_config.username:
            if not silent:self.ambient_status_var.set("Noch nicht gekoppelt.")
            return
        if not silent:
            self.ambient_status_var.set("Lade Lampen von der Bridge …"); self.update_idletasks()
        try:
            if host!=self._hue_config.host:
                raise HueBridgeError("Andere Bridge muss ausdrücklich neu gekoppelt werden")
            client=HueBridgeClient(host,self._hue_config.username)
            info=client.bridge_info()
            if info.bridge_id!=self._hue_config.bridge_id:
                raise HueBridgeError("Bridge-Identität geändert")
            lights=client.lights(); rooms=client.rooms()
            self._hue_client=client; self._hue_lights=lights
            chosen=preferred_room(rooms,self._hue_config.room_id,self._hue_config.room_name)
            selected=tuple(self._hue_config.selected_light_ids)
            self._hue_config=HueConfig(
                host=host,username=self._hue_config.username,bridge_id=info.bridge_id,
                enabled=bool(self.ambient_enabled_var.get()),
                selected_light_ids=selected,room_id=chosen.group_id if chosen else self._hue_config.room_id,
                room_name=chosen.name if chosen else self._hue_config.room_name,
            )
            self._hue_store.save(self._hue_config); self._ambient_update_rooms(rooms)
            self._ambient_render_lights(lights,selected)
            reachable=sum(item.reachable for item in lights)
            active=sum(item.reachable and item.light_id in set(selected) for item in lights)
            room_text=f" im Testbereich ‚{chosen.name}‘" if chosen else ""
            self.ambient_status_var.set(f"{info.name}: {active} ausgewählte Lampen{room_text} erreichbar ({reachable} insgesamt).")
            if self._hue_store.load_pending_restore():
                self.ambient_status_var.set("Offene Hue-Wiederherstellung: ausdrücklich bestätigen.")
        except Exception as exc:
            self._hue_client=None
            self.ambient_status_var.set(f"Hue momentan nicht erreichbar: {exc}")
            if not silent:messagebox.showwarning("Hue-Umgebungslicht",str(exc),parent=self)

    def _ambient_recover_pending(self):
        # Recovery is never an implicit side effect of a read-only refresh.
        if self._hue_store.load_pending_restore():
            self.ambient_status_var.set("Offene Hue-Wiederherstellung: ausdrücklich bestätigen.")

    def _build_profiles(self):
        f=self.tab_profiles
        ttk.Label(f,text="Gemessene Geräteprofile",font=("Segoe UI",13,"bold")).pack(anchor="w")
        ttk.Label(f,text="Diese Werte beschreiben, was die Kamera tatsächlich gesehen hat. Kanalbelegungen werden dadurch nicht automatisch geändert; der Erkennungs-Datensammler bleibt zusätzlich vom Lichtmodell getrennt.",wraplength=430,justify="left").pack(anchor="w",pady=(4,8))
        self.profile_list=tk.Listbox(f,height=9); self.profile_list.pack(fill="x"); self.profile_list.bind("<<ListboxSelect>>",lambda e:self._profile_selected())
        self.profile_text=tk.Text(f,wrap="word",state="disabled"); self.profile_text.pack(fill="both",expand=True,pady=(8,0))
        ttk.Button(f,text="Liste aktualisieren",command=self._refresh_profiles).pack(anchor="e",pady=6)
        self._refresh_profiles()

    def _camera_source_record(self):
        value=self._active_camera_identity
        return camera_source_record(value)

    def _discover(self):
        if not camera_available():
            messagebox.showerror("Vision Lab","OpenCV fehlt. Bitte JoLight/requirements-camera-opencv.txt installieren."); return
        source=self.cam_var.get().strip()
        scan_usb=source.startswith("USB/Webcam")
        self.cam_status.config(text=("Suche USB-, CalCam- und ONVIF-Kameras …" if scan_usb
                                     else "Suche CalCam- und ONVIF-Kameras; USB-Suche bleibt aus …"))
        self.update_idletasks()
        # Media Foundation writes one console warning per empty camera index.
        # A CalCam/ONVIF user does not need this probe at all, so it is only
        # performed when a USB source was explicitly selected.
        cams=discover_cameras(8) if scan_usb else []
        vals=[f"USB/Webcam {i}" for i in cams]
        if not vals:
            vals=["USB/Webcam 0"]
        vals.extend([
            "JoLight CalCam (automatisch)",
            "JoLight CalCam (IP manuell)",
            "Sony A6000 (IP manuell)",
            "Netzwerkkamera (ONVIF / automatisch)",
            "Netzwerkkamera (RTSP manuell)",
        ])
        self._calcam_sources={}
        try:
            calcams=discover_calcams(timeout=.55)
        except Exception as exc:
            calcams=[]
            self.log(f"CalCam-Suche: {exc}")
        for dev in calcams:
            label=dev.label
            base=label; n=2
            while label in self._calcam_sources:
                label=f"{base} #{n}"; n+=1
            self._calcam_sources[label]=dev
            vals.append(label)
        self._onvif_sources={}
        try:
            devices=discover_onvif_devices(timeout=1.0)
        except Exception as exc:
            devices=[]
            self.log(f"ONVIF-Suche: {exc}")
        for dev in devices:
            label=dev.label
            base=label; n=2
            while label in self._onvif_sources:
                label=f"{base} #{n}"; n+=1
            self._onvif_sources[label]=dev
            vals.append(label)
        self.cam_combo["values"]=vals
        if self.cam_var.get() not in vals:
            self.cam_var.set(vals[0])
        adapters=list_local_ipv4_interfaces()
        usb_text=f"{len(cams)} USB" if scan_usb else "USB-Suche übersprungen"
        self.cam_status.config(text=f"{usb_text}, {len(calcams)} CalCam, {len(devices)} ONVIF, {len(adapters)} Netzwerkadapter")

    def _start_camera(self):
        if not self._stop_camera():return
        source=self.cam_var.get().strip()
        try:
            if source in self._calcam_sources or source.startswith("JoLight CalCam"):
                dev=self._calcam_sources.get(source)
                if source == "JoLight CalCam (IP manuell)":
                    host=simpledialog.askstring("JoLight CalCam","IP-Adresse oder Hostname der CalCam:",initialvalue="",parent=self)
                    if not host:
                        self.cam_status.config(text="CalCam-Verbindung abgebrochen"); return
                    dev=CalCamDevice(host=host.strip(),name="JoLight CalCam")
                elif dev is None:
                    self.cam_status.config(text="Suche JoLight CalCam …"); self.update_idletasks()
                    calcams=discover_calcams(timeout=1.0)
                    if not calcams:
                        raise CalCamError("Keine JoLight CalCam gefunden. IP manuell testen oder Firmware/WLAN prüfen.")
                    dev=self._choose_calcam(calcams)
                    if dev is None:
                        self.cam_status.config(text="CalCam-Verbindung abgebrochen"); return
                self.cap=open_calcam_camera(dev.host,label=dev.name)
                self.analyzer=FrameAnalyzer(); self._camera_failures=0
                summary=getattr(self.cap,"network_summary",dev.label)
                self._active_camera_identity=self.cap.camera_identity
                self.cam_status.config(text=f"CalCam aktiv • {summary}")
            elif source.startswith("Sony A6000"):
                endpoint,interface_ip,interface_name=self._choose_sony_manual_endpoint()
                if not endpoint:
                    self.cam_status.config(text="Sony-Verbindung abgebrochen")
                    return
                self.cap=open_sony_wifi_camera(endpoint=endpoint,interface_ip=interface_ip,interface_name=interface_name)
                self.analyzer=FrameAnalyzer(); self._camera_failures=0
                summary=getattr(self.cap,"network_summary",endpoint)
                self._active_camera_identity=self.cap.camera_identity
                self.cam_status.config(text=f"Sony A6000 aktiv • {summary}")
            elif source in self._onvif_sources or source == "Netzwerkkamera (ONVIF / automatisch)":
                dev=self._onvif_sources.get(source)
                if dev is None:
                    self.cam_status.config(text="Suche ONVIF-Kameras …"); self.update_idletasks()
                    devices=discover_onvif_devices(timeout=1.4)
                    if not devices:
                        raise NetworkCameraError("Keine ONVIF-Kamera gefunden. Prüfe Netzwerk/ONVIF oder nutze 'RTSP manuell'.")
                    dev=self._choose_onvif_device(devices)
                    if dev is None:
                        self.cam_status.config(text="ONVIF-Verbindung abgebrochen")
                        return
                self.cap=self._open_onvif_camera(dev)
                self.analyzer=FrameAnalyzer(); self._camera_failures=0
                summary=getattr(self.cap,"network_summary",dev.label)
                self._active_camera_identity=self.cap.camera_identity
                self.cam_status.config(text=f"Netzwerkkamera aktiv • {summary}")
            elif source == "Netzwerkkamera (RTSP manuell)":
                uri=simpledialog.askstring(
                    "RTSP-Netzwerkkamera",
                    "RTSP-Adresse eingeben. Beispiel:\nrtsp://BENUTZER:PASSWORT@KAMERA-IP:554/stream1\n\nFür Reolink z. B. /Preview_01_sub.",
                    initialvalue="rtsp://",show="*",
                    parent=self,
                )
                if uri is None:
                    self.cam_status.config(text="RTSP-Verbindung abgebrochen")
                    return
                uri=normalize_rtsp_url(uri)
                self.cam_status.config(text="Öffne RTSP-Stream …"); self.update_idletasks()
                self.cap=NetworkCameraCapture(uri,label="RTSP-Kamera")
                self.analyzer=FrameAnalyzer(); self._camera_failures=0
                summary=getattr(self.cap,"network_summary",f"RTSP • {sanitize_rtsp_url(uri)}")
                self._active_camera_identity=self.cap.camera_identity
                self.cam_status.config(text=f"Netzwerkkamera aktiv • {summary}")
            else:
                idx=camera_source_record(source)
                if type(idx) is not int: raise ValueError("Bitte eine Kamera ausdrücklich auswählen")
                self.cap=open_camera(idx); self.analyzer=FrameAnalyzer(); self._camera_failures=0
                self._active_camera_identity=f"USB/Webcam {idx}"
                self.cam_status.config(text=f"USB/Webcam {idx} aktiv")
            self._camera_open_time=time.monotonic()
        except Exception as exc:
            self._release_camera()
            messagebox.showerror("Kamera","Kamera konnte nicht geöffnet werden.",parent=self)

    def _choose_calcam(self, devices: list[CalCamDevice]):
        lines=[f"{i+1}: {d.name} – {d.host} – FW {d.fw}" for i,d in enumerate(devices)]
        answer=simpledialog.askstring("CalCam wählen","Gefundene JoLight CalCams:\n\n"+"\n".join(lines)+"\n\nNummer eingeben:",parent=self)
        if answer is None:return None
        try:
            idx=int(answer.strip())-1
            if 0<=idx<len(devices):return devices[idx]
        except ValueError:pass
        messagebox.showerror("CalCam","Ungültige Auswahl.",parent=self); return None

    def _calcam_lock(self):
        if self.cap is None or not hasattr(self.cap,"lock_measurement"):
            messagebox.showinfo("CalCam","Bitte zuerst eine JoLight CalCam starten.",parent=self); return
        try:
            if self._test_owned:raise RuntimeError("Aktiven Test zuerst beenden")
            self.cap.lock_measurement()
            self._measurement_lock=True
            self.last_frame=None; self._last_frame_arrival=None; self._camera_open_time=time.monotonic()
            self.cam_status.config(text="CalCam Messmodus FIX • Exposure/Gain/WB gesperrt")
        except Exception as exc:messagebox.showerror("CalCam",str(exc),parent=self)

    def _calcam_auto(self):
        if self.cap is None or not hasattr(self.cap,"enable_auto"):
            messagebox.showinfo("CalCam","Bitte zuerst eine JoLight CalCam starten.",parent=self); return
        try:
            if self._test_owned:raise RuntimeError("Aktiven Test zuerst beenden")
            self._measurement_lock=False
            self.last_frame=None; self._last_frame_arrival=None; self._camera_open_time=time.monotonic()
            self.cap.enable_auto(); self.cam_status.config(text="CalCam Automatik aktiv – vor Messung wieder fixieren")
        except Exception as exc:messagebox.showerror("CalCam",str(exc),parent=self)

    def _choose_onvif_device(self, devices: list[OnvifDevice]):
        lines=[f"{i+1}: {d.friendly_name} – {d.host}" for i,d in enumerate(devices)]
        answer=simpledialog.askstring(
            "ONVIF-Kamera wählen",
            "Gefundene Netzwerkkameras:\n\n"+"\n".join(lines)+"\n\nNummer eingeben:",
            parent=self,
        )
        if answer is None:
            return None
        try:
            idx=int(answer.strip())-1
            if 0<=idx<len(devices):
                return devices[idx]
        except ValueError:
            pass
        messagebox.showerror("ONVIF","Ungültige Auswahl.",parent=self)
        return None

    def _ask_network_credentials(self, host: str):
        username=simpledialog.askstring("ONVIF-Anmeldung",f"Benutzername für {host}:",initialvalue="admin",parent=self)
        if username is None:
            return None,None
        password=simpledialog.askstring("ONVIF-Anmeldung",f"Passwort für {username}@{host}:",show="*",parent=self)
        if password is None:
            return None,None
        return username.strip(),password

    def _open_onvif_camera(self, dev: OnvifDevice):
        username,password=self._ask_network_credentials(dev.host)
        if username is None:
            raise NetworkCameraError("ONVIF-Anmeldung abgebrochen")
        self.cam_status.config(text=f"Lese ONVIF-Profile von {dev.host} …"); self.update_idletasks()
        try:
            profiles=resolve_onvif_profiles(dev,username,password)
        except Exception as exc:
            use_fallback=messagebox.askyesno(
                "ONVIF-Stream nicht automatisch ermittelt",
                f"{exc}\n\nSoll JoLight typische RTSP-Pfade (Reolink/Tapo/Generic) anbieten?",
                parent=self,
            )
            if not use_fallback:
                raise
            candidates=common_rtsp_candidates(dev.host,username,password)
            lines=[f"{i+1}: {label}" for i,(label,_uri) in enumerate(candidates)]
            answer=simpledialog.askstring("RTSP-Pfad wählen","\n".join(lines)+"\n\nNummer:",parent=self)
            if answer is None:
                raise NetworkCameraError("RTSP-Auswahl abgebrochen")
            try:
                idx=int(answer.strip())-1
                if not 0<=idx<len(candidates):raise ValueError("invalid index")
                label,uri=candidates[idx]
            except Exception as choose_exc:
                raise NetworkCameraError("Ungültige RTSP-Auswahl") from choose_exc
            self.cam_status.config(text=f"Teste {label} …"); self.update_idletasks()
            return NetworkCameraCapture(uri,label=f"{dev.friendly_name} / {label}")

        if len(profiles)==1:
            profile=profiles[0]
        else:
            lines=[f"{i+1}: {p.label}" for i,p in enumerate(profiles)]
            answer=simpledialog.askstring(
                "ONVIF-Stream wählen",
                "Verfügbare Videoprofile:\n\n"+"\n".join(lines)+"\n\nNummer eingeben:",
                initialvalue=str(len(profiles)),
                parent=self,
            )
            if answer is None:
                raise NetworkCameraError("ONVIF-Profilauswahl abgebrochen")
            try:
                idx=int(answer.strip())-1
                if not 0<=idx<len(profiles):raise ValueError("invalid index")
                profile=profiles[idx]
            except Exception as exc:
                raise NetworkCameraError("Ungültiges ONVIF-Profil") from exc
        self.cam_status.config(text=f"Öffne {profile.name} über RTSP/TCP …"); self.update_idletasks()
        return NetworkCameraCapture(profile.rtsp_uri,label=f"{dev.friendly_name} / {profile.name}")

    def _choose_sony_interface(self):
        interfaces=list_local_ipv4_interfaces()
        if not interfaces:
            messagebox.showerror("Sony-Netzwerk","Keine nutzbare lokale IPv4-Adresse gefunden.")
            return None,None
        lines=[f"{i+1}: {item.name}  –  {item.ipv4}" for i,item in enumerate(interfaces)]
        answer=simpledialog.askstring(
            "Sony-Netzwerkadapter",
            "Welcher Adapter ist mit dem DIRECT-/Sony-WLAN der A6000 verbunden?\n\n"
            + "\n".join(lines)
            + "\n\nNummer oder lokale IPv4-Adresse eingeben:",
            parent=self,
        )
        if answer is None:
            return None,None
        answer=answer.strip()
        try:
            idx=int(answer)-1
            if 0<=idx<len(interfaces):
                item=interfaces[idx]; return item.ipv4,item.name
        except ValueError:
            pass
        item=next((x for x in interfaces if x.ipv4==answer),None)
        if item:
            return item.ipv4,item.name
        messagebox.showerror("Sony-Netzwerk","Die Eingabe passt zu keinem gefundenen lokalen Adapter.")
        return None,None

    def _choose_sony_manual_endpoint(self):
        interfaces=list_local_ipv4_interfaces()
        interface_ip=None; interface_name=None
        if interfaces:
            lines=[f"{i+1}: {item.name} – {item.ipv4}" for i,item in enumerate(interfaces)]
            answer=simpledialog.askstring(
                "Sony – lokaler Adapter",
                "Optional den Sony-WLAN-Adapter auswählen. Leer lassen = Windows-Routing.\n\n"
                + "\n".join(lines)
                + "\n\nNummer/IP oder leer:",
                parent=self,
            )
            if answer is None:
                return None,None,None
            answer=answer.strip()
            if answer:
                try:
                    idx=int(answer)-1
                    if 0<=idx<len(interfaces):
                        item=interfaces[idx]; interface_ip=item.ipv4; interface_name=item.name
                except ValueError:
                    item=next((x for x in interfaces if x.ipv4==answer),None)
                    if item: interface_ip=item.ipv4; interface_name=item.name
                if not interface_ip:
                    messagebox.showerror("Sony-Netzwerk","Unbekannte lokale Adapteradresse.")
                    return None,None,None
        value=simpledialog.askstring(
            "Sony A6000 – IP",
            "Kamera-IP oder komplette Camera-API-URL eingeben.\nBeispiel: KAMERA-IP",
            parent=self,
        )
        if not value:
            return None,None,None
        self.cam_status.config(text="Prüfe manuelle Sony-Adresse…"); self.update_idletasks()
        endpoint=resolve_manual_endpoint(value,interface_ip=interface_ip)
        return endpoint,interface_ip,interface_name

    def _release_camera(self):
        self.last_frame=None; self.last_metric=None
        self._last_frame_id=None; self._last_frame_arrival=None; self._active_camera_identity=None
        self._camera_releasing=True
        self._measurement_lock=False
        if self.cap is not None:
            try:
                result=self.cap.release()
                if result is False or (result is None and self.cap.isOpened()):
                    self.cam_status.config(text="Kamerastopp unbestätigt – Stop erneut auswählen")
                    return False
            except Exception:
                self.cam_status.config(text="Kamerastopp unbestätigt – Stop erneut auswählen")
                return False
        self.cap=None
        self._camera_releasing=False
        self.cam_status.config(text="Nicht verbunden")
        return True

    def _stop_camera(self):
        if self._observer_active:
            try:self._toggle_observer()
            except Exception:
                self._observer_active=False
                self.observe_status.config(text="Beobachtungsabschluss unbestätigt – Kamera wird trotzdem gestoppt.")
                self.log("Showbeobachtung konnte beim Kamerastopp nicht gespeichert werden.")
            finally:self._observer=None
        if self._research is not None and not self._research.get("paused"):
            self._pause_fixture_research("Kamera gestoppt – Forschungsstand gespeichert.",is_error=False)
        if self._long_plan is not None or self._loc_active or self._cal is not None or self._rig_active or self._autolearn_active or self._test_owned:
            self._cancel_active_fixture_tests("Kamera gestoppt – aktiver Lampentest sicher beendet.")
        self._release_owned_test()
        self._camera_failures=0
        self.vision_dmx_status.config(text="GESPERRT – Kamera und Show-Beobachter senden kein Test-DMX")
        return self._release_camera()

    def _vision_dmx_unlock_changed(self):
        if not bool(self.vision_dmx_unlock.get()):
            if self._research is not None and not self._research.get("paused"):
                self._pause_fixture_research("Vision-DMX gesperrt – Forschungsstand gespeichert.",is_error=False)
            self._cancel_active_fixture_tests("Vision-DMX wieder gesperrt – aktiver Lampentest beendet.")
            self.vision_dmx_status.config(text="GESPERRT – Kamera und Show-Beobachter senden kein Test-DMX")
            return
        self.vision_dmx_status.config(text="Gewählt – konkrete Testfreigabe erfolgt beim Start")

    def _cancel_active_fixture_tests(self, reason: str = "Lampentest beendet."):
        self._invalidate_autolearn_callbacks()
        if self._research is not None and not self._research.get("paused"):
            self._pause_fixture_research(reason,is_error=False)
        if self._long_plan is not None:
            self._finish_long_learning("failed",reason)
        self._loc_active=False; self._locator=None; self._loc_phases=[]; self._loc_index=-1
        self._cal=None; self._cal_steps=[]; self._cal_index=-1
        self._cal_reference_frames=[]; self._cal_reference=None; self._cal_noise_floor=None; self._cal_full_noise_floor=None
        self._cal_camera_locked=False; self._cal_auto_ready=False
        self._autolearn_active=False; self._autolearn_fixture=None; self._autolearn_manual_controls={}; self._autolearn_retry_reason=""
        if hasattr(self,"fixture_combo"):self.fixture_combo.configure(state="readonly")
        if hasattr(self,"autolearn_btn"):self.autolearn_btn.config(state="normal")
        if hasattr(self,"dataset_long_btn"):self._set_long_buttons(False)
        self._rig_active=False; self._rig_steps=[]; self._rig_index=-1; self._rig_locator=None; self._rig_phase=""
        self._release_owned_test()
        if hasattr(self,"loc_status"): self.loc_status.config(text=reason)
        if hasattr(self,"cal_status"): self.cal_status.config(text=reason)
        if hasattr(self,"rig_status"): self.rig_status.config(text=reason)

    def _plan_now(self):
        return self._plan_epoch+time.monotonic()

    def _fresh_camera(self):
        return (self.cap is not None and not self._camera_releasing and self.last_frame is not None
                and self._last_frame_arrival is not None
                and 0<=time.monotonic()-self._last_frame_arrival<=2.0)

    def _test_binding_current(self):
        return (self._test_owned and self._fresh_camera()
                and self.engine.test_override_owner_valid(self._test_owner)
                and not self.engine.state.show_active and not self.engine.show_stop_transition_active
                and self.vision_dmx_unlock.get()
                and (not self._test_motion or (self.motion_safe.get() and self.rig_motion_safe.get()))
                and (not self._test_raw or (self.research_lab_var.get() and self.research_effects_var.get()
                                            and self.research_physical_var.get()))
                and self._test_patch==self.engine.patch_fingerprint()
                and self._test_camera==self._camera_source_record()
                and (not (self._loc_active or self._cal is not None)
                     or self._test_active_fixture is None
                     or self._test_active_fixture==self.fixture_var.get()))

    def _claim_owned_test(self,title,fixtures,*,raw=False,hue_candidate=None):
        fixtures=tuple(dict.fromkeys(fixtures))
        allowed={patch.name for patch in self.engine.patches if patch.enabled and patch.universe==1}
        if not fixtures or not set(fixtures)<=allowed:
            return False
        if hue_candidate is not None and (raw or not self.ambient_enabled_var.get()):
            return False
        if self._test_owned:
            if (hue_candidate is None and self._test_binding_current()
                    and raw==self._test_raw and set(fixtures)<=set(self._test_scope)):
                return True
            self._release_owned_test()
        if (not self._fresh_camera() or self.engine.state.blackout
                or self.engine.state.show_active or self.engine.show_stop_transition_active or not self.engine.state.output_enabled):
            messagebox.showwarning(title,"Aktuelles Kamerabild, SHOW AUS und bewusst vorbereitete Ausgabe erforderlich.",parent=self)
            return False
        moving=any(p.enabled and p.profile in PROFILES and
                   ("position.pan" in PROFILES[p.profile].capabilities or
                    "position.tilt" in PROFILES[p.profile].capabilities) for p in self.engine.patches)
        # One explicit on-site permission for this camera, patch and fixture set.
        text=("Die folgenden Lampen werden einzeln mit bekannten Profilwerten getestet:\n"
              +", ".join(fixtures)+ "\nStrobe, Auto/Sound, Reset und Hazer bleiben gesperrt.")
        if raw:
            text=("Getrennte Rohkanal-Forschung an "+", ".join(fixtures)+
                  ".\nDie gesamte 0–255-Spanne kann Strobe, Auto, Sound, Reset und unbekannte Gerätefunktionen auslösen. "
                  "Genau eine isolierte Lampe, keine Nebel-/Lüfterausgabe.")
        if hue_candidate is not None:
            text+=("\nHue-Bridge "+hue_candidate.host+"; Lampen: "+
                   ", ".join(hue_candidate.selected_light_ids)+
                   ". Nur diese Gruppe wird kurz vermessen; ursprüngliche Zustände werden wiederhergestellt.")
        if moving:
            text+="\nFreien Bewegungsbereich ALLER angeschlossenen Moving Heads einschließlich Leitungen bestätigen."
        identity=self._camera_source_record()
        patch=self.engine.patch_fingerprint()
        camera=self.cap
        selection=self.fixture_var.get()
        hue=(bool(self.ambient_enabled_var.get()),self._hue_config)
        if not messagebox.askyesno(title,text+"\nDiesen Test bewusst starten?",parent=self):
            return False
        if (not self._fresh_camera() or self.engine.state.blackout or
                self.engine.state.show_active or self.engine.show_stop_transition_active
                or not self.engine.state.output_enabled or self.cap is not camera
                or identity!=self._camera_source_record() or patch!=self.engine.patch_fingerprint()
                or selection!=self.fixture_var.get()
                or hue!=(bool(self.ambient_enabled_var.get()),self._hue_config)
                or self._test_owned):
            return False
        if raw and not (self.research_lab_var.get() and self.research_effects_var.get()
                        and self.research_physical_var.get()):
            return False
        if hue_candidate is not None:
            try:
                if self._ambient_config_for_ui(enabled=True)!=hue_candidate:return False
            except HueBridgeError:
                return False
        try:
            if self._observer_active:
                self._toggle_observer()
            self.engine.acquire_test_override(self._test_owner,lease_timeout_s=2.0)
            self._test_owned=True
            self._test_raw=raw
            self._test_motion=moving
            self._test_scope=fixtures
            self._test_camera=identity
            self._test_patch=patch
            self.vision_dmx_unlock.set(True)
            if moving:
                self.motion_safe.set(True)
                self.rig_motion_safe.set(True)
            return True
        except (RuntimeError,PermissionError,ValueError) as exc:
            messagebox.showwarning(title,str(exc),parent=self)
            return False

    def _set_owned_override(self,frame,fixture):
        if not self._test_binding_current() or fixture not in self._test_scope:
            self._release_owned_test()
            raise PermissionError("Testbindung nicht mehr aktuell")
        self._override_generation=self.engine.set_test_override(frame,owner=self._test_owner)
        self._test_active_fixture=fixture
        self._override_deadline=time.monotonic()+1.0
        self._override_ready=False
        self._override_confirmed_at=None

    def _cancel_owned_override(self):
        if self._test_owned:
            try:self.engine.cancel_test_override(send_dark=True,owner=self._test_owner)
            except PermissionError:self._test_owned=False
        self._override_generation=None
        self._test_active_fixture=None
        self._override_ready=False

    def _release_owned_test(self):
        if self._test_owned:
            try:self.engine.release_test_override(self._test_owner,send_dark=True)
            except PermissionError:pass
            finally:self._test_owned=False
        self._test_raw=False
        self._override_generation=None
        self._test_active_fixture=None
        self._override_ready=False
        self.vision_dmx_unlock.set(False)
        self.motion_safe.set(False)
        self.rig_motion_safe.set(False)

    def _automatic_fixture_name(self):
        if self._long_plan is not None:
            target=self._long_plan.active_fixture
            return target if target in self._long_plan.settings.fixtures else None
        return self._autolearn_fixture if self._autolearn_active else None

    def _active_test_guard(self,title,*,internal=False):
        if self._research is not None or self._loc_active or self._cal is not None or self._rig_active:
            messagebox.showwarning(title,"Zuerst den laufenden Lampentest beenden.",parent=self)
            return False
        automatic=self._autolearn_active or self._long_plan is not None
        if bool(internal)!=bool(automatic):
            if automatic:
                messagebox.showwarning(title,"Automatischen Lernlauf zuerst beenden.",parent=self)
            return False
        if internal:
            target=self._automatic_fixture_name()
            if not target or self.fixture_var.get()!=target:
                messagebox.showwarning(title,"Automatische Testlampe stimmt nicht mit dem laufenden Plan überein.",parent=self)
                return False
        if self._long_plan is not None:
            fixtures=self._long_plan.settings.fixtures
        elif title=="Rig erkennen":
            fixtures=self._eligible_learning_fixtures()
        else:
            fixtures=(self.fixture_var.get().strip(),)
        return self._claim_owned_test(title,fixtures)

    def _prepare_autolearn_safety(self,profile):
        return self._claim_owned_test("Autolernen",(self.fixture_var.get().strip(),))

    def _eligible_learning_fixtures(self) -> list[str]:
        names=[]
        for patch in self.engine.patches:
            if not patch.enabled or patch.universe!=1:continue
            profile=PROFILES.get(patch.profile)
            if profile and any(x.startswith("color") or x=="dimmer" or x.startswith("position") for x in profile.capabilities):
                names.append(patch.name)
        return names

    def _prepare_long_learning_safety(self,fixtures):
        if self._research is not None:return False
        self._hue_consent=None
        cfg=None
        if self.ambient_enabled_var.get():
            try:
                if self._hue_store.load_pending_restore():
                    raise HueBridgeError("Zuerst die ausstehende Hue-Wiederherstellung abschließen")
                cfg=self._ambient_config_for_ui(enabled=True)
                if not cfg.username or not cfg.bridge_id or not cfg.selected_light_ids:
                    raise HueBridgeError("Bridge und einzelne Testlampen ausdrücklich auswählen")
            except Exception as exc:
                messagebox.showwarning("Hue-Langzeittest",str(exc),parent=self)
                return False
        if not self._claim_owned_test("Langzeitlernen",fixtures,hue_candidate=cfg):return False
        if cfg is not None:
            try:
                self._hue_store.save(cfg)
                self._hue_config=cfg
                self._hue_consent=cfg
            except Exception as exc:
                self._release_owned_test()
                messagebox.showwarning("Hue-Langzeittest",str(exc),parent=self)
                return False
        return True

    def _set_long_buttons(self, active: bool) -> None:
        state="disabled" if active else "normal"
        if hasattr(self,"fixture_combo"):
            self.fixture_combo.configure(state="disabled" if active else "readonly")
        for name in ("autolearn_btn","single_long_btn","rig_btn","rig_long_btn","dataset_long_btn","cal_btn"):
            widget=getattr(self,name,None)
            if widget is not None:widget.config(state=state)
        stop=getattr(self,"dataset_stop_btn",None)
        if stop is not None:stop.config(state="normal" if active else "disabled")

    def _start_mobile_monitor(self, *, silent: bool=False) -> bool:
        if self._mobile_server is not None and self._mobile_server.running:return True
        try:
            self._mobile_token=load_or_create_monitor_token(self.private_root/"monitor-token.json")
            server=MobileMonitorServer(self._mobile_state,host="127.0.0.1",port=8765,
                                       token=self._mobile_token,share_frames=False)
            server.start(); self._mobile_server=server
            stable=server.stable_url(); fallback=server.url()
            self.mobile_status_var.set(f"Feste Handy-Adresse: {stable}  •  IP-Ersatz: {fallback}")
            self.mobile_btn.config(text="Handy-Monitor stoppen")
            self._mobile_state.update(status=self._mobile_last_status)
            return True
        except Exception as exc:
            self._mobile_server=None; self.mobile_status_var.set(f"Handy-Monitor konnte nicht starten: {exc}")
            self._record_long_error("mobile_monitor_start",str(exc))
            if not silent:messagebox.showerror("Handy-Monitor",str(exc),parent=self)
            return False

    def _stop_mobile_monitor(self) -> None:
        server=self._mobile_server; self._mobile_server=None
        if server is not None:
            try:server.stop()
            except Exception as exc:self.log(f"Handy-Monitor konnte nicht sauber stoppen: {exc}")
        self.mobile_status_var.set("Handy-Monitor aus"); self.mobile_btn.config(text="Handy-Monitor starten")

    def _toggle_mobile_monitor(self) -> None:
        if self._mobile_server is not None and self._mobile_server.running:self._stop_mobile_monitor()
        else:self._start_mobile_monitor()

    def _copy_mobile_url(self) -> None:
        if self._mobile_server is None or not self._mobile_server.running:
            return
        try:
            url=self._mobile_server.stable_url(); self.clipboard_clear(); self.clipboard_append(url)
            self.mobile_status_var.set(f"Feste Adresse kopiert: {url}  •  IP-Ersatz: {self._mobile_server.url()}")
        except Exception as exc:messagebox.showerror("Handy-Monitor",str(exc),parent=self)

    def _update_mobile_monitor(self, message: str | None=None, *, running: bool | None=None) -> None:
        if message is not None:self._mobile_last_status=str(message)
        plan=self._long_plan
        if plan is None:
            values={"status":self._mobile_last_status,"running":bool(running),"fixture":""}
        else:
            remaining_s=plan.remaining_s(self._plan_now())
            progress=0.0
            if plan.settings.duration_s is not None:
                progress=min(100.0,max(0.0,(self._plan_now()-plan.started_at)/max(1.0,float(plan.settings.duration_s))*100.0))
            mode_names={MODE_SINGLE:"Einzellampe",MODE_RIG:"Rig",MODE_DATASET:"Datensammler"}
            values={
                "status":self._mobile_last_status,"running":True if running is None else bool(running),
                "mode":mode_names.get(plan.settings.mode,plan.settings.mode),
                "fixture":plan.active_fixture or self.fixture_var.get().strip(),"cycle":plan.cycle,
                "completed_runs":plan.completed_runs,"accepted_runs":plan.accepted_runs,
                "diagnostic_runs":plan.diagnostic_runs,"locator_failures":plan.locator_failures,
                "progress_percent":round(progress,2),
                "remaining":("Restzeit "+format_duration(remaining_s)) if remaining_s is not None else "Läuft bis Stop",
                "hue":self.ambient_status_var.get(),
            }
        self._mobile_state.update(**values)

    def _invalidate_autolearn_callbacks(self):
        # Invalidate first; even if Tk has already dispatched a callback,
        # its captured generation/token cannot affect a replacement run.
        self._autolearn_generation=object()
        for id_name,token_name in (("_autolearn_after_id","_autolearn_after_token"),
                                   ("_long_after_id","_long_after_token")):
            timer=getattr(self,id_name)
            setattr(self,id_name,None);setattr(self,token_name,None)
            if timer is not None:
                try:self.after_cancel(timer)
                except tk.TclError:pass

    def _schedule_autolearn_step(self, delay_ms, action):
        generation=self._autolearn_generation
        fixture=self._automatic_fixture_name()
        token=object(); self._autolearn_after_token=token
        if self._autolearn_after_id is not None:
            try:self.after_cancel(self._autolearn_after_id)
            except tk.TclError:pass
        def invoke():
            if (self._closed or not self._autolearn_active
                    or self._autolearn_generation is not generation
                    or self._autolearn_after_token is not token
                    or not fixture or self._automatic_fixture_name()!=fixture):
                return
            self._autolearn_after_id=None; self._autolearn_after_token=None
            self.fixture_var.set(fixture)
            action()
        self._autolearn_after_id=self.after(delay_ms,invoke)

    def _long_schedule(self, delay_s: float=.2) -> None:
        generation=self._autolearn_generation
        plan=self._long_plan
        token=object(); self._long_after_token=token
        if self._long_after_id is not None:
            try:self.after_cancel(self._long_after_id)
            except tk.TclError:pass
        def invoke():
            if (self._closed or not self._autolearn_active or plan is None
                    or self._long_plan is not plan or self._autolearn_generation is not generation
                    or self._long_after_token is not token):
                return
            self._long_after_id=None; self._long_after_token=None
            self._long_learning_pump()
        self._long_after_id=self.after(max(50,int(max(0.0,float(delay_s))*1000)),invoke)

    def _long_status(self, message: str) -> None:
        plan=self._long_plan
        if plan is None:return
        self._update_mobile_monitor(message,running=True)
        remaining=plan.remaining_s(self._plan_now())
        duration="Restzeit " + format_duration(remaining) if remaining is not None else "läuft bis Stop"
        summary=(f"{message}\nZyklus {plan.cycle} · abgeschlossene Läufe {plan.completed_runs} · "
                 f"Qualitätsläufe {plan.accepted_runs} · Diagnosen {plan.diagnostic_runs} · {duration}")
        if hasattr(self,"dataset_status"):self.dataset_status.config(text=summary)
        if plan.settings.mode==MODE_SINGLE:self.cal_status.config(text=summary)
        else:self.rig_status.config(text=summary)
        if plan.settings.duration_s is None:
            self.dataset_prog["value"]=0
        else:
            elapsed=max(0.0,self._plan_now()-plan.started_at)
            self.dataset_prog["value"]=min(100.0,elapsed/max(1.0,float(plan.settings.duration_s))*100.0)

    def _record_long_error(self, stage: str, message: str, fatal: bool=False) -> None:
        """Keep relevant long-run problems inside the later support ZIP."""
        entry={
            "created_at":time.time(),
            "stage":str(stage or "unknown")[:120],
            "message":str(message or "ohne Fehlertext")[:2000],
            "fatal":bool(fatal),
        }
        self._long_errors.append(entry); self._long_errors=self._long_errors[-100:]
        self._mobile_state.update(last_error=f"{entry['stage']}: {entry['message']}")
        plan=self._long_plan
        if plan is None:return
        try:
            fixture=plan.active_fixture or self.fixture_var.get().strip()
            self.sessions.append_detection_sample(plan.session_id,"error",fixture,entry)
        except Exception:
            # The in-memory copy is still added to the support bundle. Never
            # recurse through the normal logger from this error handler.
            pass

    def _ambient_sample(self, kind: str, payload: dict, fixture: str="") -> None:
        plan=self._long_plan
        if plan is None:return
        try:self.sessions.append_detection_sample(plan.session_id,kind,fixture,payload)
        except Exception as exc:
            self.log(f"Hue-Messprobe konnte nicht gespeichert werden: {exc}")

    def _prepare_ambient_session(self) -> bool:
        """Snapshot only selected reachable Hue lights and start non-blocking mapping."""
        self._ambient_original_state={}; self._ambient_restore_target={}; self._ambient_influences={}
        self._ambient_map_state=None; self._ambient_planner=None
        self._ambient_scene_key=None; self._ambient_scene_ready_at=0.0
        self._ambient_restore_attempted=False
        if not bool(self.ambient_enabled_var.get()):return False
        if self._hue_consent is None or self._hue_consent!=self._hue_config:
            self._record_long_error("ambient_prepare","Hue-Betreiberfreigabe passt nicht zur Testgruppe",fatal=True)
            return False
        changed_possible=False
        client=None
        try:
            client=HueBridgeClient(self._hue_config.host,self._hue_config.username)
            pending=self._hue_store.load_pending_restore()
            if pending:
                raise HueBridgeError("Zuerst offene ursprüngliche Zustände ausdrücklich wiederherstellen")
            lights=client.lights()
            selected=set(self._hue_config.selected_light_ids)
            reachable=[item for item in lights if item.reachable and item.light_id in selected]
            if not selected or {item.light_id for item in reachable}!=selected:
                raise HueBridgeError("Nicht alle ausdrücklich ausgewählten Hue-Lampen sind erreichbar")
            self._hue_client=client; self._hue_lights=lights
            client.authorize_control(self._hue_config.bridge_id,
                                     (item.light_id for item in reachable),local_operator_confirmed=True)
            self._ambient_original_state=client.capture_state(item.light_id for item in reachable)
            self._ambient_restore_target=self._ambient_original_state
            self._hue_store.save_last_restore(self._ambient_restore_target)
            if set(self._ambient_restore_target)!=selected:
                raise HueBridgeError("Ursprüngliche Zustände nicht vollständig erfasst")
            self._hue_store.save_pending_restore(self._ambient_restore_target)
            changed_possible=True
            client.all_off(item.light_id for item in reachable)
            self._ambient_map_state={
                "phase":"baseline_wait","index":0,"level_index":0,
                "due":time.monotonic()+1.0,"baseline":None,"lights":reachable,
            }
            self._ambient_sample("ambient_session",{
                "adapter":"hue_local_v1","reachable_lights":len(reachable),
                "configured_lights":len(lights),"probe_levels_percent":list(DEFAULT_PROBE_LEVELS),
                "maximum_percent":max(DEFAULT_PROBE_LEVELS),"cloud_required":False,
                "room_id":self._hue_config.room_id,"room_name":self._hue_config.room_name,
                "selected_light_ids":[item.light_id for item in reachable],
                "original_state_summary":summarize_hue_snapshot(self._ambient_original_state),
            })
            self.ambient_status_var.set(f"Langzeittest: {len(reachable)} Raumlampen werden automatisch vermessen …")
            return True
        except Exception as exc:
            if changed_possible:
                self._restore_ambient_session()
            elif client is not None:
                client.revoke_control()
                self._ambient_original_state={}
                self._ambient_restore_target={}
            self._record_long_error("ambient_prepare",str(exc),fatal=True)
            self.ambient_status_var.set(f"Hue-Grundbeleuchtung übersprungen: {exc}")
            return False

    def _ambient_mapping_pump(self) -> bool:
        """Advance one OFF/ON camera probe and return True while mapping owns the pump."""
        state=self._ambient_map_state
        if state is None:return False
        if self._hue_consent!=self._hue_config or not self._test_binding_current():
            self._finish_long_learning("failed","Hue/Testbindung geändert.")
            return True
        now=time.monotonic()
        if now<float(state.get("due",0)) or (self._last_frame_arrival or 0)<float(state.get("due",0)):
            wait=max(.05,float(state["due"])-now)
            self._long_status(f"Hue-Raumlampen werden selbstständig kartiert ({state['index']+1}/{len(state['lights'])}) …")
            self._long_schedule(min(.5,wait)); return True
        lights=list(state["lights"]); index=int(state["index"])
        if index>=len(lights):
            influences=list(self._ambient_influences.values())
            self._ambient_planner=AmbientScenarioPlanner(lights,influences)
            self._ambient_map_state=None
            separation=self._ambient_planner.separability
            self._ambient_sample("ambient_map_complete",{
                "lights":len(lights),"visible_lights":sum(item.visible for item in influences),
                "scenes":[scene.name for scene in self._ambient_planner.scenes],
                "spatial_separability":separation.to_dict(),
            })
            spatial=("räumlich trennbar" if separation.separable else "nur als gemeinsame Grundbeleuchtung nutzbar")
            self.ambient_status_var.set(
                f"Hue-Kartierung fertig: {sum(item.visible for item in influences)} von {len(lights)} Lampen wirksam; {spatial}."
            )
            return False
        light=lights[index]; levels=DEFAULT_PROBE_LEVELS
        level_index=max(0,min(len(levels)-1,int(state.get("level_index",0))))
        try:
            if state["phase"]=="baseline_wait":
                if self.last_frame is None:
                    state["due"]=now+.25; self._long_schedule(.25); return True
                state["baseline"]=self.last_frame.copy()
                self._hue_client.set_light(light.light_id,percent=levels[level_index],tone="neutral")
                state["phase"]="probe_wait"; state["due"]=time.monotonic()+1.15
                self._long_schedule(.5); return True
            if self.last_frame is None:raise HueBridgeError("Kein Kamerabild für Hue-Einflussmessung")
            result=analyze_ambient_influence(state["baseline"],self.last_frame,light,levels[level_index])
            self._ambient_sample("ambient_map",result.to_dict())
            if should_retry_probe(result) and level_index+1<len(levels):
                self._hue_client.set_light(light.light_id,percent=0)
                state.update({"phase":"baseline_wait","level_index":level_index+1,"due":time.monotonic()+.75,"baseline":None})
                self._long_schedule(.5); return True
            self._ambient_influences[light.light_id]=result
            self._hue_client.set_light(light.light_id,percent=0)
            state.update({"phase":"baseline_wait","index":index+1,"level_index":0,"due":time.monotonic()+.75,"baseline":None})
            self._long_schedule(.5); return True
        except Exception as exc:
            self._record_long_error("ambient_mapping",f"{light.name}: {exc}")
            self._ambient_sample("ambient_map_error",{"light_id":light.light_id,"name":light.name,"message":str(exc)})
            self._finish_long_learning("failed","Hue-Kartierung unbestätigt – ursprüngliche Zustände wiederherstellen.")
            return True

    def _ambient_scene_ready(self, plan, fixture: str) -> bool:
        if self._ambient_planner is None or self._hue_client is None:return True
        if self._hue_consent!=self._hue_config or not self._test_binding_current():
            self._finish_long_learning("failed","Hue/Testbindung geändert.")
            return False
        key=f"{plan.completed_runs}:{plan.cycle}:{fixture}"
        now=time.monotonic()
        if self._ambient_scene_key==key:
            if now<self._ambient_scene_ready_at or (self._last_frame_arrival or 0)<self._ambient_scene_ready_at:
                self._long_schedule(max(.05,min(.5,self._ambient_scene_ready_at-now))); return False
            return True
        scene=self._ambient_planner.for_run(plan.completed_runs,variable=(plan.settings.mode==MODE_DATASET))
        try:
            self._hue_client.apply_scene(scene)
            self._ambient_sample("ambient_scene",{
                "name":scene.name,"variable_dataset_scene":bool(plan.settings.mode==MODE_DATASET),
                "states":scene.states,"fixture":fixture,"completed_runs_before":plan.completed_runs,
            },fixture)
            self._ambient_scene_key=key; self._ambient_scene_ready_at=time.monotonic()+1.25
            self._long_status(f"Grundbeleuchtung ‚{scene.name}‘ stabilisiert sich; danach wird {fixture} gemessen …")
            self._long_schedule(.5); return False
        except Exception as exc:
            self._record_long_error("ambient_scene",str(exc))
            self._finish_long_learning("failed","Hue-Szene unbestätigt; ursprünglichen Zustand wiederherstellen.")
            return False

    def _restore_ambient_session(self) -> None:
        if self._ambient_restore_attempted:return
        self._ambient_restore_attempted=True
        target=self._ambient_restore_target or self._ambient_original_state
        self._hue_consent=None
        if not target or self._hue_client is None:return
        try:
            report=self._hue_client.restore_state(target)
            self._hue_store.clear_pending_restore()
            self._ambient_sample("ambient_restore",{
                **report.to_dict(),"lights":len(target),"restore_policy":"original_snapshot",
                "forced_full_brightness":False,"original_state_restored":True,
                "target_state_summary":summarize_hue_snapshot(target),
            })
            self.ambient_status_var.set(
                f"Frühere Hue-Zustände wiederhergestellt und {report.verification_reads}× geprüft."
            )
        except HueRestoreError as exc:
            failed={key:target[key] for key in exc.report.failed_lights if key in target}
            if failed:self._hue_store.save_pending_restore(failed)
            payload={**exc.report.to_dict(),"lights":len(target),"message":str(exc),
                     "restore_policy":"original_snapshot","forced_full_brightness":False,
                     "original_state_restored":False,"target_state_summary":summarize_hue_snapshot(target)}
            self._record_long_error("ambient_restore",str(exc),fatal=True)
            self._ambient_sample("ambient_restore",payload)
            failed_names="; ".join(exc.report.failed_lights.values())
            self.ambient_status_var.set(f"Hue-Wiederherstellung unvollständig: {failed_names}")
        except Exception as exc:
            self._record_long_error("ambient_restore",str(exc),fatal=True)
            self._ambient_sample("ambient_restore",{"success":False,"lights":len(target),"message":str(exc),
                                                      "restore_policy":"original_snapshot","forced_full_brightness":False})
            self.ambient_status_var.set("Frühere Hue-Zustände konnten nicht vollständig wiederhergestellt werden – Fehler steht im Support-ZIP.")
        finally:
            if self._hue_client is not None:self._hue_client.revoke_control()
            self._ambient_original_state={}; self._ambient_restore_target={}; self._ambient_map_state=None
            self._ambient_planner=None; self._ambient_scene_key=None

    def _start_long_learning(self, mode: str) -> None:
        if self._long_plan is not None or self._autolearn_active or self._loc_active or self._cal is not None or self._rig_active or self._research is not None:
            messagebox.showinfo("Langzeitlernen","Es läuft bereits eine Kamera-Lernsitzung.",parent=self); return
        if self.cap is None:
            messagebox.showwarning("Langzeitlernen","Bitte zuerst ausdrücklich eine Kamera auswählen und starten.",parent=self); return
        eligible=self._eligible_learning_fixtures()
        if mode==MODE_SINGLE:
            selected=self.fixture_var.get().strip()
            fixtures=[selected] if selected in eligible else []
        else:fixtures=self._selected_multi_fixtures(mode,eligible)
        if not fixtures:
            messagebox.showwarning("Langzeitlernen","Keine geeignete aktive Lampe im Patch gefunden.",parent=self); return
        if self._observer_active:
            self._toggle_observer()
        try:duration_s=duration_label_to_seconds(self.long_duration_var.get())
        except ValueError as exc:
            messagebox.showerror("Langzeitlernen",str(exc),parent=self); return
        if not self._prepare_long_learning_safety(fixtures):return
        settings=LongLearningSettings(
            mode=mode,fixtures=tuple(fixtures),duration_s=duration_s,
            fixture_cooldown_s=0.0,inter_fixture_pause_s=0.0,cycle_pause_s=0.0,
            max_quality_attempts=3,
            save_detection_images=bool(mode==MODE_DATASET and self.dataset_images_var.get()),
        )
        self._invalidate_autolearn_callbacks()
        self._long_plan=LongLearningPlan.create(settings,self._plan_now())
        self._long_camera_controls={}; self._long_reconnect_attempts=0
        self._long_errors=[]; self._last_support_bundle=""
        self._long_camera_host=getattr(self.cap,"host",None)
        self._autolearn_active=True; self._autolearn_max_attempts=settings.max_quality_attempts
        self._autolearn_attempt=0; self._autolearn_locator_attempt=0
        self._set_long_buttons(True)
        try:
            self._long_last_dataset_path=str(self.sessions.start_autonomy_session(self._long_plan,self._camera_source_record(),self._plan_now()))
        except Exception as exc:
            self._invalidate_autolearn_callbacks()
            self._release_owned_test()
            plan=self._long_plan; self._long_plan=None; self._autolearn_active=False; self._set_long_buttons(False)
            messagebox.showerror("Langzeitlernen",f"Sitzungsdatensatz konnte nicht angelegt werden: {exc}",parent=self)
            return
        if self.ambient_enabled_var.get() and not self._prepare_ambient_session():
            self._finish_long_learning("failed","Hue-Sitzungsstart unbestätigt; Test beendet.")
            return
        if bool(self.mobile_auto_var.get()):self._start_mobile_monitor(silent=True)
        mode_name={MODE_SINGLE:"Einzellampen-Langzeit",MODE_RIG:"Rig-Langzeit",MODE_DATASET:"Erkennungs-Datensammler"}[mode]
        self._long_status(f"{mode_name} startet mit {len(fixtures)} Lampe(n).")
        self._long_schedule(.15)

    def _long_learning_pump(self) -> None:
        self._long_after_id=None; plan=self._long_plan
        if plan is None:return
        if self.engine.state.blackout:
            self._finish_long_learning("failed","BLACKOUT aktiviert – Langzeittest sofort beendet."); return
        if self.cap is None:
            self._finish_long_learning("failed","Kamera nicht verbunden – Langzeittest sicher beendet."); return
        if self._ambient_mapping_pump():return
        if not self._test_binding_current():
            self._finish_long_learning("failed","Testbindung nicht aktuell."); return
        if self._loc_active or self._cal is not None:return
        if plan.active_fixture is not None and plan.remaining_s(self._plan_now())==0:
            self._finish_long_learning("stopped","Lerndauer erreicht."); return
        fixture=plan.active_fixture or plan.next_fixture(self._plan_now())
        try:self.sessions.checkpoint_autonomy_session(plan,self._plan_now())
        except Exception as exc:
            self._finish_long_learning("failed",f"Langzeit-Checkpoint unbestätigt: {exc}"); return
        if fixture is None:
            if not plan.is_running:
                self._finish_long_learning("completed",plan.last_message or "Langzeitlernen abgeschlossen."); return
            wait=plan.seconds_until_ready(self._plan_now())
            self._long_status(f"Nächster kontrollierter Test wird vorbereitet ({max(0,int(round(wait)))} s).")
            try:self._cancel_owned_override()
            except Exception:pass
            self._long_schedule(min(5.0,max(.25,wait)))
            return
        self.fixture_var.set(fixture)
        if not self._ambient_scene_ready(plan,fixture):return
        self._autolearn_attempt=0; self._autolearn_locator_attempt=1; self._autolearn_retry_reason=""
        self._autolearn_manual_controls=dict(self._long_camera_controls.get(fixture,{}) or {})
        hint=self.sessions.recognition_hint(fixture,self._camera_source_record())
        # Every third cycle deliberately starts from the complete image to avoid
        # a self-confirming detector that never notices a moved fixture.
        if hint and plan.cycle%3!=0:
            roi=hint.get("suggested_roi")
            self._roi=tuple(float(x) for x in roi) if isinstance(roi,(list,tuple)) and len(roi)==4 else (0,0,1,1)
        else:self._roi=(0,0,1,1)
        self._long_status(f"Suche und lerne {fixture} …")
        self._start_fixture_locator(internal=True)
        if not self._loc_active and self._long_plan is not None:
            self._long_complete_item(False,False,"Lampensuche konnte nicht gestartet werden")

    def _pause_long_for_camera_loss(self,detail=""):
        if self._long_plan is None:return
        self._record_long_error("camera_loss",detail or "Kamerabild unterbrochen")
        self._release_owned_test()
        self._finish_long_learning("failed","Kamera unterbrochen; bitte Kamera und Test bewusst neu starten.")
        self._release_camera()

    def _long_complete_item(self, accepted: bool, locator_found: bool, reason: str) -> None:
        plan=self._long_plan
        if plan is None:return
        self._invalidate_autolearn_callbacks()
        fixture=plan.active_fixture or self.fixture_var.get().strip()
        if fixture and self._autolearn_manual_controls:
            self._long_camera_controls[fixture]=dict(self._autolearn_manual_controls)
        try:plan.complete_current(accepted=accepted,locator_found=locator_found,reason=reason,now=self._plan_now())
        except (ValueError,RuntimeError) as exc:
            self._finish_long_learning("failed",str(exc)); return
        self._autolearn_attempt=0; self._autolearn_locator_attempt=0; self._autolearn_manual_controls={}
        self._ambient_scene_key=None
        try:self._cancel_owned_override()
        except Exception:pass
        try:self.sessions.checkpoint_autonomy_session(plan,self._plan_now())
        except Exception as exc:
            self._finish_long_learning("failed",f"Langzeit-Checkpoint unbestätigt: {exc}"); return
        if not plan.is_running:
            self._finish_long_learning("completed",plan.last_message); return
        self._long_status(reason+" Nächster Lernschritt startet direkt.")
        self._long_schedule(min(5.0,max(.05,plan.seconds_until_ready(self._plan_now()))))

    def _finish_long_learning(self, status: str, reason: str) -> None:
        plan=self._long_plan
        if plan is None:return
        self._invalidate_autolearn_callbacks()
        self._release_owned_test()
        if self.cap is not None and hasattr(self.cap,"diagnostics"):
            try:self._ambient_sample("camera_diagnostics",dict(self.cap.diagnostics()))
            except Exception as exc:self._record_long_error("camera_diagnostics",str(exc))
        self._restore_ambient_session()
        if status=="failed":plan.fail(reason)
        elif status=="stopped":plan.stop(reason)
        elif plan.status=="running":plan.status="completed"; plan.active_fixture=None; plan.last_message=reason
        try:path=self.sessions.finish_autonomy_session(plan,reason,self._plan_now())
        except Exception as exc:
            path=self._long_last_dataset_path; self.log(f"Langzeit-Abschlussdatei fehlgeschlagen: {exc}")
            try:self.sessions.abandon_autonomy_session(plan)
            except Exception:pass
            reason="Sitzungsabschluss unbestätigt – Archiv bleibt als unterbrochen sichtbar"
            self._long_errors.append({
                "created_at":time.time(),"stage":"session_finish",
                "message":str(exc)[:2000],"fatal":True,
            })
        support_path=""; support_error=""
        try:
            session_dir=path if os.path.isdir(path) else os.path.dirname(path)
            bundle=build_support_bundle(
                session_dir,app_version=APP_VERSION,output_dir=self.private_root/"support",max_image_bytes=0,extra_errors=self._long_errors,
            )
            support_path=bundle.path; self._last_support_bundle=support_path
            self.log(f"JoLight-Support-ZIP erstellt: {support_path}")
        except Exception as exc:
            support_error=str(exc); self.log(f"Support-ZIP konnte nicht erstellt werden: {exc}")
        self._loc_active=False; self._locator=None; self._loc_phases=[]; self._loc_index=-1
        self._cal=None; self._cal_steps=[]; self._cal_index=-1
        self._cal_reference_frames=[]; self._cal_reference=None; self._cal_noise_floor=None; self._cal_full_noise_floor=None
        try:self._cancel_owned_override()
        except Exception:pass
        summary=(f"{reason}\n\nModus: {plan.settings.mode}\nZyklen: {max(0,plan.cycle-1)}\n"
                 f"Abgeschlossene Lampenläufe: {plan.completed_runs}\nQualitätsläufe: {plan.accepted_runs}\n"
                 f"Diagnoseläufe: {plan.diagnostic_runs}\nNicht gefundene Lampenreaktionen: {plan.locator_failures}\n"
                 f"Datensatz/Manifest: {path}\n"
                 + (f"\nLokales Support-ZIP erstellt:\n{support_path}\n"
                    f"Vor jeder freiwilligen Weitergabe Inhalt prüfen."
                    if support_path else f"\nSupport-ZIP konnte nicht erstellt werden: {support_error}"))
        if hasattr(self,"dataset_text"):self._set_text(self.dataset_text,summary)
        if hasattr(self,"dataset_status"):self.dataset_status.config(text=reason)
        self.cal_status.config(text=reason); self.rig_status.config(text=reason)
        self._update_mobile_monitor(reason,running=False)
        self._mobile_state.update(fixture="",hue=self.ambient_status_var.get())
        self._long_plan=None; self._autolearn_active=False; self._autolearn_fixture=None; self._autolearn_manual_controls={}
        self.vision_dmx_unlock.set(False)
        self.vision_dmx_status.config(text="GESPERRT – Langzeitsitzung beendet; aktive Lampentests erneut freigeben")
        self.motion_safe.set(False); self.rig_motion_safe.set(False)
        self._set_long_buttons(False)

    def _start_autolearn(self):
        """One-click fixture learning after one explicit physical safety consent."""
        if self._autolearn_active or self._long_plan is not None or self._loc_active or self._cal is not None or self._rig_active or self._research is not None:
            messagebox.showinfo("Autolernen","Der Autopilot läuft bereits.",parent=self); return
        if self.cap is None:
            self.cal_status.config(text="Autolernen wartet auf eine ausdrücklich gewählte und gestartete Kamera.")
            return
        name=self.fixture_var.get().strip()
        patch=next((p for p in self.engine.patches if p.name==name and p.enabled),None)
        if patch is None:
            messagebox.showwarning("Autolernen","Bitte eine aktive Lampe auswählen.",parent=self); return
        profile=PROFILES[patch.profile]
        if not any(x.startswith("color") or x=="dimmer" or x.startswith("position") for x in profile.capabilities):
            messagebox.showinfo("Autolernen","Für dieses Geräteprofil gibt es keine kamerabasierten Lernschritte.",parent=self); return
        if not self._prepare_autolearn_safety(profile):
            self.cal_status.config(text="Autolernen nicht gestartet – Sicherheitsfreigabe fehlt.")
            return
        self._invalidate_autolearn_callbacks()
        self._autolearn_active=True; self._autolearn_fixture=name
        if hasattr(self,"fixture_combo"):self.fixture_combo.configure(state="disabled")
        self._autolearn_attempt=0; self._autolearn_locator_attempt=1
        self._autolearn_manual_controls={}; self._autolearn_retry_reason=""
        self._roi=(0.0,0.0,1.0,1.0)
        self.autolearn_btn.config(state="disabled")
        self.cal_status.config(text=f"Autopilot startet für {name}: Kamera und Lichtreaktion werden gesucht …")
        self._start_fixture_locator(internal=True)
        if not self._loc_active:
            self._end_autolearn("Autolernen konnte die Lampensuche nicht starten.")

    def _end_autolearn(self, message: str):
        self._invalidate_autolearn_callbacks()
        if self._long_plan is not None:
            self._finish_long_learning("failed",message or "Langzeitlernen unerwartet beendet.")
            return
        self._autolearn_active=False; self._autolearn_fixture=None; self._autolearn_manual_controls={}; self._autolearn_retry_reason=""
        if hasattr(self,"fixture_combo"):self.fixture_combo.configure(state="readonly")
        if hasattr(self,"autolearn_btn"):self.autolearn_btn.config(state="normal")
        if message:self.cal_status.config(text=message)

    def _autolearn_begin_attempt(self):
        if not self._autolearn_active:return
        self._autolearn_attempt+=1
        self.cal_status.config(text=f"Autopilot: Qualitätsversuch {self._autolearn_attempt}/{self._autolearn_max_attempts} wird vorbereitet …")
        self._start_calibration(internal=True)
        if self._cal is None and self._autolearn_active:
            self._end_autolearn("Autolernen konnte den Messlauf nicht starten.")

    def _prepare_autolearn_retry(self, plan) -> bool:
        self._autolearn_retry_reason=plan.reason
        if abs(float(plan.exposure_scale)-1.0)<1e-6 and int(plan.gain_delta)==0:
            return True
        if self.cap is None or not hasattr(self.cap,"device_status") or not hasattr(self.cap,"set_control"):
            return False
        try:
            status=self.cap.device_status()
            current_exp=int(self._autolearn_manual_controls.get("aec_value",status.get("aec_value",490)))
            current_gain=int(self._autolearn_manual_controls.get("agc_gain",status.get("agc_gain",2)))
            new_exp=max(40,min(1200,int(round(current_exp*float(plan.exposure_scale)))))
            new_gain=max(0,min(30,current_gain+int(plan.gain_delta)))
            self._autolearn_manual_controls={"agc_gain":new_gain,"aec_value":new_exp}
            self.log(f"Autolernen Kamera-Nachregelung: Exposure {current_exp}->{new_exp}, Gain {current_gain}->{new_gain} ({plan.reason})")
            return True
        except Exception as exc:
            self.log(f"Autolernen konnte Kamera-Nachregelung nicht vorbereiten: {exc}")
            self._record_long_error("camera_adjustment",str(exc))
            return False

    def _apply_autolearn_camera_controls(self):
        if not self._autolearn_active or not self._autolearn_manual_controls:return
        if self.cap is None or not hasattr(self.cap,"set_control"):
            raise CalCamError("CalCam unterstützt die automatische Belichtungsnachregelung nicht")
        # Gain first, then exposure. Both automatics are already off at this point.
        for var in ("agc_gain","aec_value"):
            self.cap.set_control(var,int(self._autolearn_manual_controls[var]))
        status=self.cap.device_status() if hasattr(self.cap,"device_status") else {}
        for var,value in self._autolearn_manual_controls.items():
            if var in status and int(status[var])!=int(value):
                raise CalCamError(f"CalCam hat {var}={value} nicht übernommen")
        self.cam_status.config(text=(f"CalCam FIX • Autopilot Exposure {self._autolearn_manual_controls['aec_value']} "
                                     f"• Gain {self._autolearn_manual_controls['agc_gain']}"))

    def _canvas_to_frame(self,x: float,y: float) -> tuple[float,float]:
        dx,dy,dw,dh=self._display_rect
        return (max(0.0,min(1.0,(x-dx)/max(1.0,dw))),max(0.0,min(1.0,(y-dy)/max(1.0,dh))))

    def _manual_roi_available(self):
        # Automatic optical decisions may update the ROI between steps.
        # Operator drags must never mix crops into a running measurement.
        return not (self._research is not None or self._test_owned or self._loc_active
                    or self._cal is not None or self._rig_active or self._autolearn_active
                    or self._long_plan is not None or self._observer_active)

    def _roi_begin(self,e):
        if not self._manual_roi_available():
            self._roi_drag=None;return
        x,y=self._canvas_to_frame(e.x,e.y); self._roi_drag=(x,y,x,y)
    def _roi_move(self,e):
        if not self._manual_roi_available():
            self._roi_drag=None;return
        if self._roi_drag:
            x,y=self._canvas_to_frame(e.x,e.y); self._roi_drag=(self._roi_drag[0],self._roi_drag[1],x,y)
    def _roi_end(self,e):
        if not self._manual_roi_available():
            self._roi_drag=None;return
        if not self._roi_drag:return
        x0,y0,_,_=self._roi_drag; x1,y1=self._canvas_to_frame(e.x,e.y)
        xa,xb=sorted((max(0,min(1,x0)),max(0,min(1,x1)))); ya,yb=sorted((max(0,min(1,y0)),max(0,min(1,y1))))
        if xb-xa>.03 and yb-ya>.03:self._roi=(xa,ya,xb,yb)
        self._roi_drag=None
    def _roi_full(self):
        self._roi_drag=None
        if self._manual_roi_available():self._roi=(0,0,1,1)

    def _show_frame(self,frame):
        if cv2 is None:return
        cw=max(320,self.canvas.winfo_width()); ch=max(240,self.canvas.winfo_height())
        # letterbox fit
        h,w=frame.shape[:2]; scale=min(cw/w,ch/h); nw=max(1,int(w*scale)); nh=max(1,int(h*scale))
        dx=(cw-nw)/2.0; dy=(ch-nh)/2.0; self._display_rect=(dx,dy,float(nw),float(nh))
        img=cv2.resize(frame,(nw,nh)); rgb=cv2.cvtColor(img,cv2.COLOR_BGR2RGB)
        # Tk supports raw PPM; avoids an additional Pillow dependency.
        ppm=f"P6 {nw} {nh} 255\n".encode()+rgb.tobytes()
        try:
            self._photo=tk.PhotoImage(data=ppm,format="PPM")
            self.canvas.delete("frame"); self.canvas.create_image(dx,dy,image=self._photo,anchor="nw",tags="frame")
            self.canvas.tag_lower("frame")
        except tk.TclError: return
        self.canvas.delete("roi")
        x0,y0,x1,y1=self._roi
        self.canvas.create_rectangle(dx+x0*nw,dy+y0*nh,dx+x1*nw,dy+y1*nh,outline="#ff9f1a",width=2,tags="roi")
        if self.last_metric and self.last_metric.centroid_x is not None:
            cx=dx+(x0+(x1-x0)*self.last_metric.centroid_x)*nw; cy=dy+(y0+(y1-y0)*self.last_metric.centroid_y)*nh
            self.canvas.create_oval(cx-5,cy-5,cx+5,cy+5,outline="#00ff99",width=2,tags="roi")

    def _read_next_frame(self):
        if self.cap is None or self._camera_releasing:return False,None
        if hasattr(self.cap,"read_fresh"):
            ok,frame,frame_id=self.cap.read_fresh(after_frame_id=self._last_frame_id or 0,timeout=0.)
            if not ok or frame is None or type(frame_id) is not int or frame_id<=(self._last_frame_id or 0):
                return False,None
            self._last_frame_id=frame_id
            return True,frame
        return self.cap.read()

    def _measurement_ready(self):
        if not self._test_owned or self._override_generation is None:
            return False
        receipt=self.engine.test_override_receipt_time(self._override_generation,self._test_owner)
        if receipt is None:
            if time.monotonic()>=self._override_deadline:
                self._cancel_active_fixture_tests("Testframe-Übertragung unbestätigt")
            return False
        if not self._override_ready:
            # First fresh frame observed after the exact output receipt is not
            # used as a measurement. All subsequent timings start here.
            self._override_ready=True
            self._override_confirmed_at=receipt
            now=time.monotonic()
            if self._loc_active:self._loc_started=now
            if self._cal is not None:self._cal_step_started=now
            if self._rig_active:self._rig_step_started=now
            if self._research is not None:self._research["step_started"]=now
            return False
        return True

    def _tick(self):
        if self._closed:return
        self._tick_id=None
        active=(self._loc_active or self._cal is not None or self._rig_active
                or self._autolearn_active or self._long_plan is not None
                or (self._research is not None and not self._research.get("paused")))
        if self._test_owned and not active:
            self._release_owned_test()
        try:
            if active and not self._test_binding_current():
                self._cancel_active_fixture_tests("Testbindung nicht mehr aktuell – Test beendet")
            if self.cap is not None and not self._camera_releasing:
                ok,frame=self._read_next_frame()
                if ok and frame is not None:
                    self._last_frame_arrival=time.monotonic()
                    self._camera_failures=0
                    self.last_frame=frame
                    self.last_metric=self.analyzer.analyze(frame,self._roi)
                    if self._test_owned:
                        if not self._test_binding_current():
                            self._cancel_active_fixture_tests("Testbindung geändert")
                        else:
                            try:self.engine.renew_test_override(self._test_owner)
                            except PermissionError:
                                self._cancel_active_fixture_tests("Testfreigabe abgelaufen")
                    self._frame_counter+=1
                    self._show_frame(frame)
                    self._update_live(self.last_metric)
                    if self._mobile_server is not None and self._mobile_server.running and self._frame_counter%30==0:
                        self._update_mobile_monitor()
                    if self._measurement_ready():
                        if self._loc_active:self._fixture_locator_tick(frame)
                        elif self._cal is not None:self._calibration_tick(self.last_metric,frame)
                        elif self._rig_active:self._rig_mapping_tick(frame)
                        elif self._research is not None:self._fixture_research_frame_tick()
                    if self._observer_active and not active and not self._test_owned and self._frame_counter%2==0:
                        feat=self.get_features()
                        scene=getattr(self.engine.latest_intent,"scene","")
                        self._observer.add(self.last_metric,beat=bool(getattr(feat,"beat",False)),scene=scene)
                else:
                    first_frame=self._last_frame_arrival is None
                    reference=self._camera_open_time if first_frame else self._last_frame_arrival
                    budget=2.0
                    if first_frame and not active and not self._test_owned:
                        startup=getattr(self.cap,"startup_timeout_s",2.0)
                        if type(startup) in (float,int) and 2.0<=startup<=10.0:
                            budget=float(startup)
                    if reference is not None and time.monotonic()-reference>budget:
                        self._stop_camera()
                        self.cam_status.config(text=("Keine erste Kameravorschau" if first_frame
                                                   else "Keine frischen Kamerabilder – Test beendet"))
        except Exception as exc:
            self._record_long_error("camera_or_test",type(exc).__name__)
            self._stop_camera()
        finally:
            if not self._closed:self._tick_id=self.after(30,self._tick)

    def _update_live(self,m):
        self.live_vars["brightness"].set(f"{m.brightness*100:.1f} %")
        self.live_vars["color"].set("RGB %d / %d / %d"%m.dominant_rgb)
        self.live_vars["coverage"].set(f"{m.bright_fraction*100:.1f} %")
        self.live_vars["motion"].set(f"{m.motion*100:.1f} %")
        self.live_vars["over"].set(f"{m.overexposed_fraction*100:.2f} %")

    def _moving_test_policy(self, profile, allow_motion: bool) -> tuple[bool, bool]:
        """Return (okay, preserve_selected_position) for a camera-driven fixture test.

        DMX is universe-wide: even when testing a static effect, other patched moving
        heads receive the packet. Therefore the safety decision must consider *all*
        enabled moving fixtures, not only the selected one.
        """
        selected_moving=("position.pan" in profile.capabilities or "position.tilt" in profile.capabilities)
        any_moving=False
        for patch in self.engine.patches:
            if not patch.enabled or patch.universe!=1: continue
            prof=PROFILES.get(patch.profile)
            if prof and ("position.pan" in prof.capabilities or "position.tilt" in prof.capabilities):
                any_moving=True; break
        if not any_moving:
            return True, False
        if allow_motion:
            return True, False
        if self.engine.has_position_reference:
            return True, selected_moving
        messagebox.showwarning(
            "Moving Head – Position unbekannt",
            "JoLight hat seit dem Start noch keine echte Pan/Tilt-Position an die Anlage gesendet. "
            "Ein DMX-Test könnte den Moving Head deshalb bewegen.\n\n"
            "Entweder:\n• 'Freier Bewegungsbereich geprüft' aktivieren, oder\n"
            "• zuerst bewusst eine Showposition senden und danach wieder auf AUS schalten."
        )
        return False, False

    def _locator_intent(self, on: bool, allow_motion: bool) -> ShowIntent:
        kw=dict(intensity=.45 if on else 0.0,primary=(255,255,255),secondary=(255,255,255),
                strobe=0,movement=0,movement_speed=0,haze=0,position="static")
        if allow_motion:
            kw.update(target_pan=.5,target_tilt=.5)
        return ShowIntent(**kw)

    def _start_fixture_locator(self,*,internal=False):
        if not self._active_test_guard("Lampe finden",internal=internal):
            return
        if self.cap is None:
            messagebox.showinfo("Lampe finden","Bitte zuerst eine Kamera starten."); return
        if not self.engine.state.output_enabled:
            messagebox.showwarning("Lampe finden","Für die automatische OFF↔ON-Erkennung muss die DMX-Ausgabe im Hauptfenster freigegeben sein."); return
        name=self.fixture_var.get(); p=next((p for p in self.engine.patches if p.name==name and p.enabled),None)
        if p is None: return
        profile=PROFILES[p.profile]
        if not ("dimmer" in profile.capabilities or any(x.startswith("color") for x in profile.capabilities)):
            messagebox.showinfo("Lampe finden","Dieses Gerät erzeugt in seinem Profil kein direkt kamerataugliches Lichtsignal."); return
        ok,preserve=self._moving_test_policy(profile,bool(self.motion_safe.get()))
        if not ok:return
        primary_roi=tuple(float(v) for v in self._roi)
        primary_strategy=("recovery_roi" if self._autolearn_locator_attempt>=3
                          else "primary_full_frame" if primary_roi==(0.0,0.0,1.0,1.0)
                          else "primary_roi")
        candidates=[(primary_strategy,primary_roi)]
        if self._long_plan is not None:
            # Reuse the same captured frames for a broad relocation check and
            # the learned detail area. This improves tiny-lamp detection without
            # adding DMX flashes or silently trusting only an old position.
            hint=self.sessions.recognition_hint(name,self._camera_source_record())
            hint_roi=(hint or {}).get("suggested_roi")
            if isinstance(hint_roi,(list,tuple)) and len(hint_roi)==4:
                candidates.append(("known_roi",tuple(float(v) for v in hint_roi)))
            candidates.append(("full_frame",(0.0,0.0,1.0,1.0)))
        self._locator=FixtureLocatorBank(candidates)
        self._loc_active=True; self._loc_index=-1
        # Two OFF/ON cycles make the detector much more robust against room noise and
        # webcam auto-exposure than a single absolute brightness measurement.
        self._loc_phases=[("off",False),("on",True),("off",False),("on",True)]
        self._loc_preserve_position=preserve
        self.loc_status.config(text=f"Suche {name}: kontrollierter OFF↔ON-Test läuft …")
        self._next_locator_phase()

    def _next_locator_phase(self):
        self._loc_index+=1
        if self._loc_index>=len(self._loc_phases):
            self._finish_fixture_locator(); return
        _,on=self._loc_phases[self._loc_index]
        try:
            intent=self._locator_intent(on,bool(self.motion_safe.get()))
            frame=self.engine.fixture_test_frame(self.fixture_var.get(),intent,preserve_position=bool(self._loc_preserve_position),allow_position_takeover=bool(self.motion_safe.get()))
            self._set_owned_override(frame,self.fixture_var.get())
        except Exception as exc:
            self._abort_fixture_locator(); messagebox.showerror("Lampe finden",str(exc)); return
        self._loc_started=time.monotonic()

    def _fixture_locator_tick(self,frame):
        if not self._loc_active or self._locator is None:return
        age=time.monotonic()-self._loc_started
        phase,_=self._loc_phases[self._loc_index]
        if .28 <= age <= .72:
            if phase=="off": self._locator.add_off(frame)
            else: self._locator.add_on(frame)
        elif age>.82:
            self._next_locator_phase()

    def _finish_fixture_locator(self):
        if self._locator is None:return
        locator=self._locator
        candidates=locator.evaluate()
        best=FixtureLocatorBank.best(candidates)
        result=best.result; raw_suggested=best.suggested_roi
        screen_x,screen_y=best.screen_centroid; screen_bbox=best.screen_bbox
        source_roi=best.source_roi
        image_strategy=("full_frame" if any(x.strategy in ("full_frame","primary_full_frame") for x in candidates)
                        else best.strategy)
        dataset_images=locator.dataset_images(image_strategy)
        self._loc_active=False
        try:self._cancel_owned_override()
        except Exception:pass
        patch=next((p for p in self.engine.patches if p.name==self.fixture_var.get() and p.enabled),None)
        profile=PROFILES.get(patch.profile) if patch else None
        moving=bool(profile and ("position.pan" in profile.capabilities or "position.tilt" in profile.capabilities))
        locator_action=plan_fixture_locator_action(result,self._autolearn_locator_attempt)
        found=bool(raw_suggested is not None and locator_action=="accept")
        suggested=(self._expanded_roi(raw_suggested,.75 if moving else .34,.75 if moving else .34)
                   if found and raw_suggested is not None else None)
        if found:
            self._roi=suggested
            self.loc_status.config(text=(f"✓ Lampe/Lichtreaktion gefunden bei x={screen_x:.2f}, y={screen_y:.2f} "
                                         f"· Konfidenz {result.confidence*100:.0f} % · Suche {best.strategy}. "
                                         f"Messbereich wurde {'für den Beamweg erweitert' if moving else 'automatisch gesetzt'}."))
        else:
            self.loc_status.config(text=(f"Keine sichere lokale Reaktion erkannt (Konfidenz {result.confidence*100:.0f} %). "
                                         "Kamera möglichst fest lassen, Lampe gut im Bild halten oder den Bereich grob per Maus eingrenzen."))
        if self._long_plan is not None:
            rejection_reason=("" if found else
                              result.note if result.centroid_x is None else
                              f"Lokale Änderung vorhanden, Konfidenz {result.confidence:.3f} unter Grenze {LOCATOR_ACCEPT_CONFIDENCE:.2f}")
            candidate_rows=[]
            for candidate in candidates:
                cx,cy=candidate.screen_centroid; bbox=candidate.screen_bbox; r=candidate.result
                candidate_rows.append({
                    "strategy":candidate.strategy,"source_roi":list(candidate.source_roi),
                    "screen_x":cx,"screen_y":cy,"bbox":list(bbox) if bbox is not None else None,
                    "brightness":round(float(r.peak_change),5),"coverage":round(float(r.changed_fraction),5),
                    "confidence":round(float(r.confidence),4),
                    "passes_threshold":plan_fixture_locator_action(r,3)=="accept",
                    "selected":bool(candidate is best),
                    "note":r.note,
                })
            observation={
                "screen_x":screen_x,"screen_y":screen_y,
                "bbox":list(screen_bbox) if screen_bbox is not None else None,
                "brightness":round(float(result.peak_change),5),"coverage":round(float(result.changed_fraction),5),
                "confidence":round(float(result.confidence),4),"note":result.note,"accepted":found,
                "acceptance_threshold":LOCATOR_ACCEPT_CONFIDENCE,"rejection_reason":rejection_reason,
                "search_strategy":best.strategy,"candidate_count":len(candidates),"candidate_results":candidate_rows,
                "suggested_roi":list(suggested) if suggested is not None else None,
                "source_roi":list(source_roi),"coordinate_space":"full_frame_v2",
                "image_strategy":image_strategy,
                "cycle":self._long_plan.cycle,"locator_attempt":self._autolearn_locator_attempt,
            }
            try:
                images=(dataset_images if self._long_plan.settings.mode==MODE_DATASET and
                        self._long_plan.settings.save_detection_images else None)
                receipt=self.sessions.record_locator(self._long_plan,observation,self._plan_now(),
                                                    source_roi=source_roi,images=images)
                if receipt.candidate_status!="recorded" or receipt.image_status=="image_unconfirmed":
                    self._record_long_error("locator_persistence","Teilbeleg unbestätigt")
            except Exception as exc:
                self.log(f"Erkennungsdatensatz konnte Locator-Probe nicht speichern: {exc}")
                self._record_long_error("locator_persistence",str(exc))
        self._locator=None
        if self._autolearn_active:
            if found:
                self.cal_status.config(text="Autopilot: Lichtreaktion gefunden. Qualitätsmessung startet automatisch …")
                self._schedule_autolearn_step(500,self._autolearn_begin_attempt)
            elif locator_action=="retry_full":
                self._autolearn_locator_attempt+=1; self._roi=(0.0,0.0,1.0,1.0)
                self.cal_status.config(text="Autopilot: erste Lampensuche unsicher – zweiter OFF/ON-Versuch mit ganzem Bild …")
                self._schedule_autolearn_step(700,lambda:self._start_fixture_locator(internal=True))
            elif locator_action=="retry_target" and raw_suggested is not None:
                self._autolearn_locator_attempt+=1
                self._roi=self._expanded_roi(raw_suggested,.46 if moving else .28,.46 if moving else .28)
                self.cal_status.config(text=(f"Autopilot: Lichtänderung knapp unter der Sicherheitsgrenze "
                                             f"({result.confidence*100:.0f} %) – gezielter Kontrollversuch …"))
                self._schedule_autolearn_step(700,lambda:self._start_fixture_locator(internal=True))
            else:
                if self._long_plan is not None:
                    self._long_complete_item(False,False,"Keine sichere Lampenreaktion gefunden; Diagnose gespeichert.")
                else:
                    self._end_autolearn("Autolernen beendet: Keine sichere Lampenreaktion gefunden. Lampe/Beam sichtbarer ausrichten und erneut starten.")

    @staticmethod
    def _expanded_roi(roi: tuple[float,float,float,float], min_width: float, min_height: float) -> tuple[float,float,float,float]:
        x0,y0,x1,y1=roi; cx=(x0+x1)/2; cy=(y0+y1)/2
        width=max(x1-x0,min(1.0,min_width)); height=max(y1-y0,min(1.0,min_height))
        x0=max(0.0,min(1.0-width,cx-width/2)); y0=max(0.0,min(1.0-height,cy-height/2))
        return (x0,y0,min(1.0,x0+width),min(1.0,y0+height))

    def _abort_fixture_locator(self):
        self._loc_active=False; self._locator=None; self._loc_phases=[]; self._loc_index=-1
        try:self._cancel_owned_override()
        except Exception:pass
        if hasattr(self,"loc_status"): self.loc_status.config(text="Lampensuche abgebrochen.")
        if self._autolearn_active:self._end_autolearn("Autolernen abgebrochen. Normale Showsteuerung wieder aktiv.")

    def _start_calibration(self,*,internal=False):
        # Validate the passive prerequisites *before* arming any DMX gate. In
        # earlier builds a missing camera could make the button look as if the
        # learner did nothing after several safety prompts.
        if self.cap is None:
            messagebox.showinfo("Lampenlernen","Bitte zuerst eine Kamera starten.",parent=self)
            self.cal_status.config(text="Lernlauf wartet auf Kamera.")
            return
        name=self.fixture_var.get().strip()
        p=next((p for p in self.engine.patches if p.name==name and p.enabled),None)
        if not p:
            messagebox.showwarning("Lampenlernen","Bitte zuerst eine aktive Lampe auswählen.",parent=self)
            self.cal_status.config(text="Keine aktive Lampe ausgewählt.")
            return
        profile=PROFILES[p.profile]; caps=profile.capabilities
        if not any(x.startswith("color") or x=="dimmer" or x.startswith("position") for x in caps):
            messagebox.showinfo("Lampenlernen","Für dieses Profil gibt es aktuell keine kamerabasierten Lernschritte (z. B. Hazer).",parent=self)
            return

        self.cal_status.config(text=f"Lernlauf {name} wird vorbereitet …")
        if not self._active_test_guard("Lampenlernen",internal=internal):
            self.cal_status.config(text="Lernlauf nicht gestartet – Sicherheitsfreigabe fehlt.")
            return

        mode="reference_box" if self.learning_mode_var.get().startswith("JoCal") else "open"
        self._cal_camera_locked=self._measurement_lock
        self._cal_auto_ready=False
        if hasattr(self.cap,"enable_auto") and not self._measurement_lock:
            try:
                self.cap.enable_auto(); self._cal_auto_ready=True
                self.cam_status.config(text="CalCam AUTO • Lampe wird ausgeschaltet, danach werden Belichtung und Weißabgleich fixiert")
            except Exception as exc:
                self.log(f"CalCam-Automatik konnte vor dem Lernlauf nicht aktiviert werden: {exc}")
                self._record_long_error("camera_auto",str(exc))
                if self._autolearn_active:
                    self._end_autolearn(f"Autolernen beendet: CalCam-Automatik konnte nicht aktiviert werden ({exc}).")
                    return
                if not messagebox.askyesno("Lampenlernen – Kamera nicht fixiert",
                                           "Die CalCam-Automatik konnte nicht vorbereitet werden. Der Lauf kann als Diagnose gespeichert werden, wird aber nicht ins Langzeitmodell übernommen. Trotzdem fortfahren?",
                                           parent=self):
                    self.cal_status.config(text="Lernlauf abgebrochen – Kameraautomatik nicht bereit."); return

        selected_moving=("position.pan" in caps or "position.tilt" in caps)
        if selected_moving and not self.motion_safe.get():
            # Make the previously easy-to-miss checkbox part of the guided start.
            # 'Yes' means exactly the same explicit physical safety confirmation.
            allow=messagebox.askyesno(
                "Lampenlernen – Pan/Tilt",
                "Für einen vollständigen Lernlauf muss der Moving Head deutlich nach links/rechts und hoch/runter fahren.\n\n"
                "Ist der Bewegungsbereich ALLER angeschlossenen Moving Heads frei, sind Kabel sicher und darf JoLight jetzt Testbewegungen ausführen?",
                parent=self,
            )
            if allow:
                self.motion_safe.set(True)
            elif not self.engine.has_position_reference:
                messagebox.showwarning(
                    "Lampenlernen – Position unbekannt",
                    "Ohne Bewegungsfreigabe und ohne bereits bekannte reale Pan/Tilt-Position kann JoLight keinen sicheren Testframe erzeugen. "
                    "Bitte den Bewegungsbereich prüfen und den Lernlauf erneut starten.",
                    parent=self,
                )
                self.cal_status.config(text="Lernlauf nicht gestartet – Pan/Tilt-Sicherheitsfreigabe fehlt.")
                return

        ok,preserve=self._moving_test_policy(profile,bool(self.motion_safe.get()))
        if not ok:
            self.cal_status.config(text="Lernlauf nicht gestartet – Moving-Head-Position nicht sicher freigegeben.")
            return
        self._cal_preserve_position=preserve
        allow_motion=bool(self.motion_safe.get())
        expected_pan=bool(allow_motion and "position.pan" in caps)
        expected_tilt=bool(allow_motion and "position.tilt" in caps)
        self._cal_target_by_label={}; self._cal_target_metrics=[]; self._cal_target_observations=[]
        self._cal_test_target=None; self._cal_photometric_roi=self._roi; self._cal_gobo_frames={}
        self._cal=FixtureLearner(name,p.profile,self._camera_source_record(),self._roi,
                                 learning_mode=mode,camera_locked=self._cal_camera_locked,
                                 expected_color=any(x.startswith("color") for x in caps),
                                 expected_pan=expected_pan,expected_tilt=expected_tilt)
        self._cal_reference_frames=[]; self._cal_reference=None; self._cal_noise_floor=None; self._cal_full_noise_floor=None
        self._cal_reference_roi=tuple(self._roi)
        self._cal_latency_dark_frames=0; self._cal_latency_dark_confirmed=False
        self._cal_latency_observed_dark=False; self._cal_latency_probe_invalid=False
        steps=[]
        center_kw={"target_pan":.5,"target_tilt":.5} if allow_motion else {}
        # Each step: label, user text, semantic intent, settle seconds, capture seconds.
        blackout_intent=ShowIntent(intensity=0,primary=(0,0,0),secondary=(0,0,0),strobe=0,movement=0,haze=0,position="static",**center_kw)
        # First let camera automation adapt to the actual room with this fixture
        # OFF.  Locking on the previous bright show made later measurements dark
        # and irreproducible.
        if (not self._measurement_lock
                or (self._autolearn_active and self._autolearn_manual_controls)):
            text=("CalCam bei ausgeschalteter Lampe nachregeln" if self._measurement_lock
                  else "Kamera bei ausgeschalteter Lampe einregeln")
            steps.append(("prepare_auto",text,blackout_intent,1.10,0.0))
        steps.append(("blackout","Dunkelreferenz",blackout_intent,.35,.55))
        photometric_capable=("dimmer" in caps or any(x.startswith("color") for x in caps))
        if allow_motion and photometric_capable:
            attempt=max(1,min(3,int(self._autolearn_attempt or 1)))
            target_level=(.10,.15,.20)[attempt-1]
            hint=None
            candidates=plan_beam_target_candidates(hint)
            for index,candidate in enumerate(candidates,1):
                label=f"target_search_{index:02d}"
                self._cal_target_by_label[label]=candidate
                target_intent=ShowIntent(
                    intensity=target_level,primary=(255,255,255),secondary=(255,255,255),
                    target_pan=candidate.pan,target_tilt=candidate.tilt,
                    strobe=0,movement=0,movement_speed=.55,haze=0,position="static",
                )
                steps.append((label,
                              f"Sichtbaren Testpunkt suchen {index}/{len(candidates)} · {int(target_level*100)} %",
                              target_intent,1.45,.45))
        if photometric_capable:
            # Search may leave a visible beam. Verify a new OFF interval in
            # the selected measurement ROI before timing any subsequent ON.
            steps.append(("latency_dark","Dunkelzustand vor Reaktionsprobe",blackout_intent,.55,.65))
            for label,inten in (("white20",.2),("white50",.5),("white80",.8)):
                steps.append((label,f"Weiß / Helligkeit {int(inten*100)} %",ShowIntent(intensity=inten,primary=(255,255,255),secondary=(255,255,255),strobe=0,movement=0,haze=0,position="static",**center_kw),.70,.50))
            if any(x.startswith("color") for x in caps):
                for label,rgb in (("red",(255,0,0)),("green",(0,255,0)),("blue",(0,0,255))):
                    steps.append((label,f"Farbreaktion {label}",ShowIntent(intensity=.5,primary=rgb,secondary=rgb,strobe=0,movement=0,haze=0,position="static",**center_kw),.70,.50))
            if "gobo" in caps:
                steps.append(("gobo_open","Gobo offen – Referenz",ShowIntent(
                    intensity=.40,primary=(255,255,255),secondary=(255,255,255),accent=0.0,
                    strobe=0,movement=0,haze=0,position="static",**center_kw),.75,.55))
                steps.append(("gobo_pattern_1","Erstes sicher bekanntes Gobo",ShowIntent(
                    intensity=.40,primary=(255,255,255),secondary=(255,255,255),accent=1.0,
                    strobe=0,movement=0,haze=0,position="static",**center_kw),.75,.55))
        if allow_motion and (expected_pan or expected_tilt):
            pan_degrees=float(getattr(profile,"pan_degrees",360.0) or 360.0)
            tilt_degrees=float(getattr(profile,"tilt_degrees",180.0) or 180.0)
            attempt=max(1,int(self._autolearn_attempt or 1))
            probes=plan_movement_probes(
                pan_degrees,tilt_degrees,attempt=attempt,
                include_pan=expected_pan,include_tilt=expected_tilt,
                learning=dict(getattr(self,"_motion_probe_learning",{}).get(p.profile) or {}),
            )
            for probe in probes:
                self._cal.register_movement_probe(probe)
                level=int(round(probe.intensity*100))
                if probe.axis=="pan":
                    tilt_offset=(probe.orthogonal_position-.5)*tilt_degrees
                    pose=f"Tilt {tilt_offset:+.0f}°"
                    low_intent=ShowIntent(intensity=probe.intensity,primary=(255,255,255),secondary=(255,255,255),
                                          target_pan=probe.low_position,target_tilt=probe.orthogonal_position,
                                          strobe=0,movement=0,movement_speed=probe.movement_speed)
                    high_intent=ShowIntent(intensity=probe.intensity,primary=(255,255,255),secondary=(255,255,255),
                                           target_pan=probe.high_position,target_tilt=probe.orthogonal_position,
                                           strobe=0,movement=0,movement_speed=probe.movement_speed)
                    steps += [
                        (probe.low_label,f"Pan-Automatik {pose} · {level}% · Start",low_intent,probe.settle_s,probe.capture_s),
                        (probe.high_label,f"Pan-Automatik {pose} · {level}% · Ziel",high_intent,probe.settle_s,probe.capture_s),
                    ]
                else:
                    pan_offset=(probe.orthogonal_position-.5)*pan_degrees
                    pose=f"Pan {pan_offset:+.0f}°"
                    low_intent=ShowIntent(intensity=probe.intensity,primary=(255,255,255),secondary=(255,255,255),
                                          target_pan=probe.orthogonal_position,target_tilt=probe.low_position,
                                          strobe=0,movement=0,movement_speed=probe.movement_speed)
                    high_intent=ShowIntent(intensity=probe.intensity,primary=(255,255,255),secondary=(255,255,255),
                                           target_pan=probe.orthogonal_position,target_tilt=probe.high_position,
                                           strobe=0,movement=0,movement_speed=probe.movement_speed)
                    steps += [
                        (probe.low_label,f"Tilt-Automatik {pose} · {level}% · Start",low_intent,probe.settle_s,probe.capture_s),
                        (probe.high_label,f"Tilt-Automatik {pose} · {level}% · Ziel",high_intent,probe.settle_s,probe.capture_s),
                    ]
        self._cal_steps=steps; self._cal_index=-1; self._cal_motion_timeout_labels=[]
        self.cal_status.config(text=f"Lernlauf startet: {len(steps)} Schritte für {name} …")
        self._next_cal_step()

    def _next_cal_step(self):
        if 0<=self._cal_index<len(self._cal_steps):
            current=self._cal_steps[self._cal_index][0]
            if current=="prepare_auto" and not self._lock_camera_after_prepare():
                self._abort_calibration()
                self.cal_status.config(text="Lernlauf abgebrochen – CalCam konnte nicht fixiert werden.")
                return
            if current=="blackout" and self._cal_reference is None:
                if not self._prepare_dark_reference():
                    self._abort_calibration()
                    messagebox.showerror("Lampenlernen","Die Dunkelreferenz konnte nicht sicher aufgenommen werden. Kamera fest aufstellen, Lampe ausgeschaltet lassen und erneut starten.",parent=self)
                    return
        self._cal_index+=1
        if self._cal_index>=len(self._cal_steps):self._finish_calibration();return
        label,text,intent,settle,capture=self._cal_steps[self._cal_index]
        try:
            movement_step=label.startswith(("pan_","tilt_"))
            if (self._cal_test_target is not None and not movement_step and
                    not label.startswith("target_search_") and label not in ("prepare_auto","blackout")):
                intent=replace(intent,target_pan=self._cal_test_target[0],target_tilt=self._cal_test_target[1])
                self._cal_steps[self._cal_index]=(label,text,intent,settle,capture)
            frame=self.engine.fixture_test_frame(self.fixture_var.get(),intent,preserve_position=(self._cal_preserve_position and not movement_step),allow_position_takeover=bool(self.motion_safe.get())); self._set_owned_override(frame,self.fixture_var.get())
        except Exception as exc:
            self._abort_calibration(); messagebox.showerror("Lampenlernen",str(exc));return
        self._cal_step_started=time.monotonic(); self._cal_samples=[]
        if label=="latency_dark":
            self._cal_latency_dark_frames=0; self._cal_latency_dark_confirmed=False
        if label=="white20":
            self._cal_latency_observed_dark=False; self._cal_latency_probe_invalid=False
        self._cal_motion_history=[]; self._cal_motion_capture_started=None
        if label.startswith("target_search_"):self._cal_target_metrics=[]
        self._cal_prev_metric=self.last_metric; self._cal_response_seen=False
        self.cal_status.config(text=f"Schritt {self._cal_index+1}/{len(self._cal_steps)}: {text}")
        self.cal_prog["value"]=self._cal_index/max(1,len(self._cal_steps))*100

    def _lock_camera_after_prepare(self) -> bool:
        """Freeze CalCam only after its automation saw the dark room reference."""
        if self._cal is None:
            return False
        if not hasattr(self.cap,"lock_measurement"):
            self._cal_camera_locked=False; self._cal.set_camera_locked(False)
            return True
        already_locked=bool(self._measurement_lock and self._cal_camera_locked)
        try:
            self.cap.lock_measurement()
            self._measurement_lock=True
            self._cal_camera_locked=bool(self._cal_auto_ready or already_locked)
            self._cal.set_camera_locked(self._cal_camera_locked)
            self._apply_autolearn_camera_controls()
            suffix="" if self._cal_camera_locked else " • nur Diagnose (AUTO-Vorbereitung fehlte)"
            if not (self._autolearn_active and self._autolearn_manual_controls):
                self.cam_status.config(text=f"CalCam Messmodus FIX • Exposure/Gain/WB gesperrt{suffix}")
            return True
        except Exception as exc:
            self._measurement_lock=False
            self._cal_camera_locked=False; self._cal.set_camera_locked(False)
            self.log(f"CalCam konnte nach der Dunkelphase nicht fixiert werden: {exc}")
            self._record_long_error("camera_lock",str(exc))
            if self._autolearn_active:
                self.cal_status.config(text=f"Autolernen beendet: CalCam konnte nicht sicher fixiert/nachgeregelt werden ({exc}).")
                return False
            return messagebox.askyesno(
                "Lampenlernen – Kamera nicht fixiert",
                "Die CalCam-Einstellungen konnten nach der Dunkelphase nicht fixiert werden. Der Lauf wird nur als Diagnose gespeichert. Trotzdem fortfahren?",
                parent=self,
            )

    def _rebuild_cal_dark_reference(self, roi) -> bool:
        if self._cal is None or self._cal_reference is None or len(self._cal_reference_frames)<3:
            return False
        try:
            # Use only the original full dark frame stack. A target search
            # selects a new crop, not a new illuminated reference.
            stability=self.response_analyzer.background_stability(self._cal_reference_frames,self._cal_reference,roi)
            noise=self.response_analyzer.background_noise(self._cal_reference_frames,self._cal_reference,roi)
            metrics=[self.response_analyzer.analyze(frame,self._cal_reference,roi,
                       noise_floor=noise,compensate_global_shift=False)
                     for frame in self._cal_reference_frames]
            self._cal.set_environment(stability)
            self._cal.samples.pop("blackout",None)
            for metric in metrics:self._cal.add("blackout",metric)
            self._cal_reference_roi=tuple(roi)
            self._cal_noise_floor=noise
            return True
        except Exception as exc:
            self.log(f"Dunkelreferenz fehlgeschlagen: {exc}")
            self._record_long_error("dark_reference",str(exc))
            return False

    def _prepare_dark_reference(self) -> bool:
        if self._cal is None or len(self._cal_reference_frames)<3:
            return False
        try:
            self._cal_reference=self.response_analyzer.median_reference(self._cal_reference_frames)
            self._cal_full_noise_floor=self.response_analyzer.background_noise(
                self._cal_reference_frames,self._cal_reference,(0.0,0.0,1.0,1.0))
            return self._rebuild_cal_dark_reference(self._cal_reference_roi)
        except Exception as exc:
            self.log(f"Dunkelreferenz fehlgeschlagen: {exc}")
            self._record_long_error("dark_reference",str(exc))
            return False

    def _finish_beam_target_step(self, label: str) -> None:
        candidate=self._cal_target_by_label.get(label)
        if candidate is None:return
        assessment=assess_beam_target(candidate,list(self._cal_target_metrics))
        payload={**assessment.to_dict(),"fixture":self.fixture_var.get().strip(),
                 "profile":next((p.profile for p in self.engine.patches
                                  if p.name==self.fixture_var.get().strip()),""),
                 "search_order":len(self._cal_target_observations)+1,
                 "first_acceptable_policy":True,"created_at":time.time()}
        self._cal_target_observations.append(payload)
        self._ambient_sample("beam_target",payload,self.fixture_var.get().strip())
        try:
            if self._long_plan is None or self._long_plan.settings.mode!=MODE_DATASET:
                self.store.save_beam_target_observation(self.fixture_var.get().strip(),payload)
        except Exception as exc:self._record_long_error("beam_target_persistence",str(exc))
        remaining=any(step[0].startswith("target_search_")
                      for step in self._cal_steps[self._cal_index+1:])
        chosen=assessment if assessment.accepted else None
        if chosen is None and not remaining and self._cal_target_observations:
            best=max(self._cal_target_observations,key=lambda item:float(item.get("score",0) or 0))
            if best.get("centroid_x") is not None and best.get("centroid_y") is not None:
                chosen=type(assessment)(
                    str(best.get("label") or "best_effort"),float(best["pan"]),float(best["tilt"]),
                    False,float(best.get("score",0) or 0),float(best.get("brightness",0) or 0),
                    float(best.get("signal_to_noise",0) or 0),float(best.get("overexposed_fraction",0) or 0),
                    float(best.get("coverage",0) or 0),float(best["centroid_x"]),float(best["centroid_y"]),
                    tuple(best.get("suggested_roi") or ()) or None,
                    "Kein Treffer erfüllte alle Grenzen; stärkster Diagnosepunkt wird verwendet",
                )
        if chosen is None:return
        self._cal_test_target=(float(chosen.pan),float(chosen.tilt))
        if chosen.suggested_roi is not None:
            roi=tuple(float(value) for value in chosen.suggested_roi)
            if roi!=self._cal_reference_roi and not self._rebuild_cal_dark_reference(roi):
                self._abort_calibration()
                return
            self._cal_photometric_roi=roi
            if self._cal is not None:self._cal.roi=roi
        if assessment.accepted:
            self._cal_steps=(self._cal_steps[:self._cal_index+1]+
                             [step for step in self._cal_steps[self._cal_index+1:]
                              if not step[0].startswith("target_search_")])
            self.cal_status.config(text=(f"Sichtbarer Testpunkt gefunden: Pan {chosen.pan:.2f}, Tilt {chosen.tilt:.2f}. "
                                         "Dimmer-, Farb- und Gobo-Prüfung folgen an diesem Punkt."))
        elif not remaining:
            self._record_long_error("beam_target_not_accepted",chosen.reason)

    def _calibration_tick(self,m,frame):
        if self._cal is None or self._cal_index<0:return
        label,text,intent,settle,capture=self._cal_steps[self._cal_index]
        age=time.monotonic()-self._cal_step_started
        response=None
        target_step=label.startswith("target_search_")
        movement_step=label.startswith(("pan_","tilt_"))
        analysis_roi=((0.0,0.0,1.0,1.0) if (target_step or movement_step)
                      else (self._cal_photometric_roi or self._roi))
        if label not in ("prepare_auto","blackout") and self._cal_reference is not None:
            try:
                response=self.response_analyzer.analyze(
                    frame,self._cal_reference,analysis_roi,
                    noise_floor=(self._cal_full_noise_floor if (target_step or movement_step)
                                 else self._cal_noise_floor),
                    compensate_global_shift=not self._cal_camera_locked,
                )
                if (label=="white20" and not self._cal_response_seen
                        and self._cal_latency_dark_confirmed and not self._cal_latency_probe_invalid
                        and response.reference_used):
                    dark=response.brightness<=.018 and response.signal_to_noise<3.0
                    if dark:
                        self._cal_latency_observed_dark=True
                    elif not self._cal_latency_observed_dark:
                        # An already-lit first usable frame cannot establish
                        # when the transition occurred. Leave timing unknown.
                        self._cal_latency_probe_invalid=True
                    elif self._override_confirmed_at is not None and self._last_frame_arrival is not None:
                        elapsed=(self._last_frame_arrival-self._override_confirmed_at)*1000.0
                        if 20.0<=elapsed<=5000.0:
                            self._cal.add_response_time(elapsed); self._cal_response_seen=True
            except Exception as exc:
                self.log(f"Referenzmessung {label} fehlgeschlagen: {exc}")
                self._record_long_error("reference_measurement",f"{label}: {exc}")
        if label=="latency_dark":
            dark=(response is not None and response.reference_used
                  and response.brightness<=.018 and response.signal_to_noise<3.0)
            if settle<=age<=settle+capture:
                self._cal_latency_dark_frames=self._cal_latency_dark_frames+1 if dark else 0
            elif age>settle+capture:
                self._cal_latency_dark_confirmed=bool(dark and self._cal_latency_dark_frames>=2)
                self._next_cal_step()
            return
        if target_step:
            if settle<=age<=settle+capture and response is not None:
                self._cal_target_metrics.append(response)
            elif age>settle+capture:
                self._finish_beam_target_step(label)
                if self._cal is not None:self._next_cal_step()
            return
        if movement_step:
            if response is not None and response.centroid_x is not None and response.centroid_y is not None:
                self._cal_motion_history.append((age,float(response.centroid_x),float(response.centroid_y)))
                self._cal_motion_history=[x for x in self._cal_motion_history if age-x[0]<=.65]
            if self._cal_motion_capture_started is None and age>=settle:
                stable=motion_centroid_stable(self._cal_motion_history,age)
                if stable or age>=settle+2.20:
                    self._cal_motion_capture_started=age
                    if not stable:
                        self.log(f"Bewegung {label}: Stabilität nicht sicher messbar, begrenzter Aufnahme-Timeout verwendet")
                        self._cal_motion_timeout_labels.append(label)
                        self._record_long_error("motion_stability_timeout",label)
            if self._cal_motion_capture_started is None:
                return
            capture_age=age-float(self._cal_motion_capture_started)
            if capture_age<=capture:
                if response is not None:self._cal.add(label,response)
            else:
                self._next_cal_step()
            return
        if settle<=age<=settle+capture:
            if label=="blackout":
                self._cal_reference_frames.append(frame.copy())
            elif response is not None:
                self._cal.add(label,response)
                if label in ("gobo_open","gobo_pattern_1"):
                    frames=self._cal_gobo_frames.setdefault(label,[])
                    if len(frames)<12:frames.append(frame.copy())
        elif age>settle+capture:
            self._next_cal_step()

    def _finish_calibration(self):
        if self._cal is None:return
        self._cancel_owned_override()
        result=self._cal.result()
        result_record=result.to_dict()
        gobo_assessment=None
        if "gobo_open" in self._cal_gobo_frames or "gobo_pattern_1" in self._cal_gobo_frames:
            gobo_assessment=assess_gobo_change(
                self._cal_gobo_frames.get("gobo_open",[]),
                self._cal_gobo_frames.get("gobo_pattern_1",[]),
                self._cal_photometric_roi or self._roi,
            )
        result_record["beam_target_search"]={
            "performed":bool(self._cal_target_observations),
            "selected_target":list(self._cal_test_target) if self._cal_test_target is not None else None,
            "photometric_roi":list(self._cal_photometric_roi) if self._cal_photometric_roi is not None else None,
            "candidates_tested":len(self._cal_target_observations),
            "first_acceptable_policy":True,"observations":list(self._cal_target_observations),
        }
        result_record["capability_tests"]={
            "dimmer":bool(result.brightness_samples),"color":bool(result.color_samples),
            "gobo":gobo_assessment or {"tested":False,"reason":"Profil besitzt keinen sicher bekannten Gobo-Kanal"},
        }
        current=dict(getattr(self,"_motion_probe_learning",{}).get(result.profile) or {})
        learned=update_movement_probe_learning(current,result_record,self._cal_motion_timeout_labels)
        self._motion_probe_learning[result.profile]=learned
        result_record["motion_probe_learning"]={
            "profile":result.profile,"strategies":learned,
            "timeouts_this_run":list(self._cal_motion_timeout_labels),
        }
        try:
            if self._long_plan is None or self._long_plan.settings.mode!=MODE_DATASET:
                self.store.save_motion_probe_learning(self._motion_probe_learning)
        except Exception as exc:self._record_long_error("motion_probe_learning",str(exc))
        if self._long_plan is not None:
            result_record.update({
                "cycle":self._long_plan.cycle,
                "quality_attempt":self._autolearn_attempt,
                "locator_attempts":self._autolearn_locator_attempt,
                "quality_gate_version":2,
                "motion_probe_plan_version":3,
                "beam_target_plan_version":1,
            })
        persistence_error=""
        try:
            receipt=persist_calibration_result(self.sessions,self._long_plan,result_record,self._plan_now())
            path=receipt.candidate_path or self._long_last_dataset_path
            dataset_only=receipt.dataset_only
            if receipt.status=="candidate_unconfirmed":
                raise RuntimeError("Verknüpfter Kandidatenbeleg unbestätigt")
        except Exception as exc:
            path=""; dataset_only=bool(self._long_plan is not None and self._long_plan.settings.mode==MODE_DATASET)
            persistence_error=str(exc)
            self.log(f"Lernprobe konnte nicht gespeichert werden: {exc}")
            self._record_long_error("calibration_persistence",str(exc),fatal=True)
        auto_plan=plan_autolearn_retry(result,self._autolearn_attempt,self._autolearn_max_attempts) if self._autolearn_active else None
        model=self.store.model_result(result.profile)
        self._cancel_owned_override()
        self._cal=None; self.cal_prog["value"]=100
        if dataset_only:
            decision=("✓ Hochwertige Erkennungsprobe gespeichert – Lichtmodell unverändert" if result.accepted_for_learning
                      else "△ Diagnoseprobe im Erkennungsdatensatz gespeichert – Lichtmodell unverändert")
        else:
            decision="✓ Lauf als Modellkandidat gespeichert" if result.accepted_for_learning else "△ Lauf nur als Diagnose gespeichert"
        accepted_runs=int((model or {}).get("accepted_runs",0))
        assessment=("angenommen" if result.accepted_for_learning else
                    "abgelehnt: "+("; ".join(result.rejection_reasons) or "Qualitätsgrenzen nicht erreicht"))
        txt=(f"{decision}\nKonfidenz: {result.confidence*100:.0f} %\n"
             f"Qualitätsentscheidung: {assessment}\n"
             f"Dunkelreferenz: {'ja' if result.reference_used else 'nein'} · Hintergrundstabilität: {result.background_stability if result.background_stability is not None else '—'}\n"
             f"Signal/Rauschen: {result.signal_to_noise if result.signal_to_noise is not None else '—'} · akzeptierte Modellläufe: {accepted_runs}\n"
             f"Überbelichtete Lichtfläche: {result.overexposed_fraction*100:.1f} %\n"
             f"Dimmkurve (visuell): γ {result.brightness_gamma if result.brightness_gamma else '—'} · Stufenfolge: {'plausibel' if result.brightness_monotonic else 'nicht eindeutig'}\n"
             f"Pan im Kamerabild: {result.pan_screen_direction}, Span {result.pan_span_px:.0f} rel. px · Strategie {result.pan_probe_strategy or '—'}\n"
             f"Tilt im Kamerabild: {result.tilt_screen_direction}, Span {result.tilt_span_px:.0f} rel. px · Strategie {result.tilt_probe_strategy or '—'}\n"
             f"Kamera-beobachtete Reaktionszeit ab Software-Ausgabe: {result.response_time_ms if result.response_time_ms is not None else '—'} ms\n"
             f"Farben: {result.color_samples} · Trennbarkeit: {result.color_accuracy if result.color_accuracy is not None else '—'}\n" + ("\nHinweise:\n- "+"\n- ".join(result.notes) if result.notes else ""))
        if self._cal_target_observations:
            target_text=(f"Pan {self._cal_test_target[0]:.2f} / Tilt {self._cal_test_target[1]:.2f}"
                         if self._cal_test_target is not None else "kein brauchbarer Punkt")
            txt+=f"\nAutomatischer Testpunkt: {target_text} · {len(self._cal_target_observations)} Suchposition(en) geprüft."
        if gobo_assessment is not None:
            txt+=(f"\nGobo: {'sichtbar unterschieden' if gobo_assessment.get('visible') else 'geschaltet, aber visuell noch nicht eindeutig'} "
                  f"· Konfidenz {float(gobo_assessment.get('confidence',0))*100:.0f} %.")
        status=(f"Kandidaten: {accepted_runs} qualitätsgeprüfte Läufe für {result.profile}." if result.accepted_for_learning
                else "Messung beendet, wegen Qualitätsgrenzen noch nicht ins Langzeitmodell übernommen.")
        self._set_text(self.metric_text,txt); self.cal_status.config(text=status); self._refresh_profiles(); self.log(f"Vision-Profil gemessen: {result.fixture} ({result.confidence*100:.0f}% Konfidenz, übernommen={result.accepted_for_learning})")
        self._cal_reference_frames=[]; self._cal_reference=None; self._cal_noise_floor=None; self._cal_full_noise_floor=None
        self._cal_target_by_label={}; self._cal_target_metrics=[]; self._cal_target_observations=[]
        self._cal_test_target=None; self._cal_photometric_roi=None; self._cal_gobo_frames={}
        self._cal_camera_locked=False; self._cal_auto_ready=False
        if persistence_error:
            message=f"Lernprobe konnte nicht dauerhaft gespeichert werden: {persistence_error}"
            if self._long_plan is not None:self._finish_long_learning("failed",message)
            elif self._autolearn_active:self._end_autolearn(message)
            else:self.cal_status.config(text=message)
            return
        if auto_plan is not None:
            if result.accepted_for_learning:
                if self._long_plan is not None:
                    result_text=("Qualitätsgeprüfte Erkennungsprobe gespeichert; Lichtsteuerung unverändert."
                                 if dataset_only else f"Qualitätslauf als Kandidat gespeichert; Historie enthält {accepted_runs} akzeptierte Läufe.")
                    self._long_complete_item(True,True,result_text)
                else:
                    self._end_autolearn(f"✓ Autopilot fertig: Qualitätslauf {self._autolearn_attempt} als Kandidat gespeichert. Historie enthält {accepted_runs} akzeptierte Läufe.")
            elif auto_plan.retry and self._prepare_autolearn_retry(auto_plan):
                controls=(f" Exposure {self._autolearn_manual_controls.get('aec_value')} / Gain {self._autolearn_manual_controls.get('agc_gain')}."
                          if self._autolearn_manual_controls else "")
                self.cal_status.config(text=(f"Autopilot: Versuch {self._autolearn_attempt} war noch nicht gut genug. "
                                             f"{auto_plan.reason}.{controls} Nächster Versuch startet automatisch …"))
                self._schedule_autolearn_step(900,self._autolearn_begin_attempt)
            else:
                hint=(result.notes[0] if result.notes else auto_plan.reason)
                if self._long_plan is not None:
                    self._long_complete_item(False,True,f"Qualitätsgrenzen nicht erreicht: {hint}")
                else:
                    self._end_autolearn(f"Autopilot beendet, ohne Qualitätsgrenzen zu lockern: {hint}")

    def _abort_calibration(self):
        self._cal=None; self._cal_steps=[]; self._cal_index=-1
        self._cal_reference_frames=[]; self._cal_reference=None; self._cal_noise_floor=None; self._cal_full_noise_floor=None
        self._cal_target_by_label={}; self._cal_target_metrics=[]; self._cal_target_observations=[]
        self._cal_test_target=None; self._cal_photometric_roi=None; self._cal_gobo_frames={}
        self._cal_camera_locked=False; self._cal_auto_ready=False
        try:self._cancel_owned_override()
        except Exception:pass
        self.cal_status.config(text="Lernlauf abgebrochen. Normale Showsteuerung wieder aktiv.")
        if self._autolearn_active:self._end_autolearn("Autolernen abgebrochen. Normale Showsteuerung wieder aktiv.")

    def _abort_all_learning(self):
        if self._long_plan is not None:
            self._loc_active=False; self._locator=None; self._loc_phases=[]; self._loc_index=-1
            self._cal=None; self._cal_steps=[]; self._cal_index=-1
            self._cal_reference_frames=[]; self._cal_reference=None; self._cal_noise_floor=None; self._cal_full_noise_floor=None
            self._finish_long_learning("stopped","Langzeitsitzung vom Benutzer sicher beendet. Alle Lampen bleiben dunkel.")
            return
        self._cancel_active_fixture_tests("Lernlauf vom Benutzer sicher beendet; Testausgabe gesperrt.")


    def _start_rig_mapping(self):
        if not self._active_test_guard("Rig erkennen"):
            return
        if self.cap is None:
            messagebox.showinfo("Rig erkennen","Bitte zuerst eine Kamera starten."); return
        if not self.engine.state.output_enabled:
            messagebox.showwarning("Rig erkennen","Für die automatische Zuordnung muss die DMX-Ausgabe im Hauptfenster freigegeben sein."); return
        steps=[]; has_moving=False
        for p in self.engine.patches:
            if not p.enabled or p.universe!=1: continue
            prof=PROFILES[p.profile]; caps=prof.capabilities
            if not ("dimmer" in caps or any(x.startswith("color") for x in caps)): continue
            moving=("position.pan" in caps or "position.tilt" in caps)
            has_moving = has_moving or moving
            steps.append((p.name,moving))
        if not steps:
            messagebox.showinfo("Rig erkennen","Keine kameratauglichen Lampen im Patch gefunden."); return
        if has_moving and not self.rig_motion_safe.get() and not self.engine.has_position_reference:
            messagebox.showwarning(
                "Rig erkennen – Moving Heads",
                "Mindestens ein Moving Head ist gepatcht, aber JoLight kennt noch keine reale Pan/Tilt-Position. "
                "Damit ein Identifikationstest keine unerwartete Bewegung auslöst, bitte entweder 'Moving Heads dürfen ... Mittelposition' aktivieren "
                "oder zuerst bewusst eine Showposition senden und danach wieder auf AUS schalten."
            ); return
        self._rig_preserve_position=bool(has_moving and not self.rig_motion_safe.get())
        self._rig_roi=tuple(self._roi)
        self._rig_steps=steps; self._rig_index=-1; self._rig_results=[]; self._rig_active=True
        self._next_rig_step()

    def _rig_intent(self,on: bool,moving: bool) -> ShowIntent:
        kw=dict(intensity=.42 if on else 0.0,primary=(255,255,255),secondary=(255,255,255),
                strobe=0,movement=0,movement_speed=0,haze=0,position="static")
        if moving and self.rig_motion_safe.get(): kw.update(target_pan=.5,target_tilt=.5)
        return ShowIntent(**kw)

    def _next_rig_step(self):
        self._rig_index+=1
        if self._rig_index>=len(self._rig_steps): self._finish_rig_mapping(); return
        name,moving=self._rig_steps[self._rig_index]
        self._rig_locator=FixtureLocator(self._rig_roi); self._rig_phase="off"; self._rig_step_started=time.monotonic()
        try:
            frame=self.engine.fixture_test_frame(name,self._rig_intent(False,moving),preserve_position=(moving and self._rig_preserve_position),allow_position_takeover=bool(self.rig_motion_safe.get()))
            self._set_owned_override(frame,name)
        except Exception as exc:
            self._abort_rig_mapping(); messagebox.showerror("Rig erkennen",str(exc)); return
        self.rig_status.config(text=f"Suche {name}: Dunkelreferenz …")
        self.rig_prog["value"]=self._rig_index/max(1,len(self._rig_steps))*100

    def _rig_mapping_tick(self,frame):
        if self._rig_locator is None:return
        age=time.monotonic()-self._rig_step_started
        name,moving=self._rig_steps[self._rig_index]
        if self._rig_phase=="off":
            if .28<=age<=.72:self._rig_locator.add_off(frame)
            elif age>.82:
                try:
                    test=self.engine.fixture_test_frame(name,self._rig_intent(True,moving),preserve_position=(moving and self._rig_preserve_position),allow_position_takeover=bool(self.rig_motion_safe.get()))
                    self._set_owned_override(test,name)
                except Exception as exc:
                    self._abort_rig_mapping(); messagebox.showerror("Rig erkennen",str(exc)); return
                self._rig_phase="on"; self._rig_step_started=time.monotonic(); self.rig_status.config(text=f"Suche {name}: Lichtreaktion …")
        else:
            if .28<=age<=.72:self._rig_locator.add_on(frame)
            elif age>.82:
                r=self._rig_locator.result()
                if r.centroid_x is not None and r.centroid_y is not None:
                    sx,sy=FixtureLocationCandidate("rig",self._rig_roi,r,None).screen_centroid
                    self._rig_results.append({"fixture":name,"screen_x":round(sx,4),"screen_y":round(sy,4),
                                              "coordinate_space":"full_frame_v2","source_roi":list(self._rig_roi),
                                              "brightness":round(r.peak_change,4),"coverage":round(r.changed_fraction,4),
                                              "confidence":round(r.confidence,3),"method":"off_on_difference"})
                else:
                    self._rig_results.append({"fixture":name,"screen_x":None,"screen_y":None,"brightness":0.0,"coverage":0.0,
                                              "coordinate_space":"full_frame_v2","source_roi":list(self._rig_roi),
                                              "confidence":0.0,"method":"off_on_difference","note":r.note})
                self._rig_locator=None; self._next_rig_step()

    def _finish_rig_mapping(self):
        self._rig_active=False; self._cancel_owned_override()
        path=self.store.save_rig_map(self._rig_results,self._camera_source_record(),self._rig_roi)
        self.rig_prog["value"]=100
        lines=["Rig-Zuordnung abgeschlossen:",""]
        for r in self._rig_results:
            if r["screen_x"] is None: lines.append(f"✗ {r['fixture']}: keine sichere Reaktion erkannt")
            else: lines.append(f"✓ {r['fixture']}: Bild x={r['screen_x']:.2f}, y={r['screen_y']:.2f} · Konfidenz {r['confidence']*100:.0f} %")
        lines += ["",f"Gespeichert: {path}"]
        self._set_text(self.rig_text,"\n".join(lines)); self.rig_status.config(text="Fertig. Die Zuordnung kann später mit der 3D-Position verglichen werden.")
        self.log(f"Vision Rig-Erkennung abgeschlossen: {len(self._rig_results)} Lampen")

    def _abort_rig_mapping(self):
        if self._long_plan is not None:
            self._abort_all_learning(); return
        if not self._rig_active:return
        self._rig_active=False; self._rig_steps=[]; self._rig_index=-1; self._rig_locator=None; self._rig_phase=""
        try:self._cancel_owned_override()
        except Exception: pass
        if hasattr(self,"rig_status"): self.rig_status.config(text="Rig-Erkennung abgebrochen. Normale Showsteuerung wieder aktiv.")

    def _toggle_observer(self):
        if not self._observer_active:
            if (self._test_owned or self._loc_active or self._cal is not None or self._rig_active
                    or self._autolearn_active or self._long_plan is not None
                    or (self._research is not None and not self._research.get("paused"))):
                messagebox.showinfo("Show beobachten","Während Lampentests ist die Showbeobachtung gesperrt, damit Testbilder nicht als normale Showdaten gespeichert werden.",parent=self); return
            if self.cap is None:messagebox.showinfo("Show beobachten","Bitte zuerst eine Kamera starten.");return
            self._observer=ShowObserver(); self._observer_active=True
            self.observe_btn.config(text="Beobachtung beenden & auswerten")
            self.observe_status.config(text="Beobachtung läuft…" + " Rohvideo wird nicht gespeichert.")
        else:
            self._observer_active=False; self.observe_btn.config(text="Beobachtung starten")
            summary=self._observer.summary() if self._observer else {"frames":0,"score":0}
            path=self.store.save_show_session(summary,{"mode":getattr(self.engine.latest_intent,"mode",""),"scene":getattr(self.engine.latest_intent,"scene","")})
            align=summary.get("beat_alignment"); align_txt="—" if align is None else f"{align*100:.0f} %"
            txt=(f"Vision-Score: {summary.get('score',0):.1f}/100\nFrames: {summary.get('frames',0)} · Dauer: {summary.get('duration_s',0):.1f} s\n"
                 f"Ø Helligkeit: {summary.get('brightness_mean',0)*100:.1f} %\nØ Abdeckung: {summary.get('coverage_mean',0)*100:.1f} %\n"
                 f"Ø Bewegung: {summary.get('motion_mean',0)*100:.1f} % · P95 {summary.get('motion_p95',0)*100:.1f} %\n"
                 f"Sichtbare Flashs: {summary.get('visual_flashes_per_min',0):.1f}/min\nBeat-Ausrichtung der sichtbaren Akzente: {align_txt}\n"
                 f"Ø Überbelichtung: {summary.get('overexposed_mean',0)*100:.2f} %\nFarbdynamik: {summary.get('color_variation',0):.3f}\n\nMessdaten: {path}")
            self._set_text(self.show_summary,txt); self.observe_status.config(text="Sitzung ausgewertet. Nur Messwerte/Metadaten gespeichert, kein Rohvideo."); self.log(f"Vision-Showanalyse: {summary.get('score',0):.1f}/100")

    def _refresh_profiles(self):
        self._profiles=self.store.all_profiles(); self.profile_list.delete(0,"end")
        for name,data in sorted(self._profiles.items()):
            runs=int(data.get("accepted_runs",0) or 0); mark="✓" if data.get("accepted_for_learning") else "△"
            self.profile_list.insert("end",f"{mark} {name}  •  {data.get('confidence',0)*100:.0f} %  •  {runs} Läufe")
    def _profile_selected(self):
        sel=self.profile_list.curselection()
        if not sel:return
        name=sorted(self._profiles)[sel[0]]; self._set_text(self.profile_text,json.dumps(self._profiles[name],ensure_ascii=False,indent=2))
    @staticmethod
    def _set_text(widget,text):
        widget.config(state="normal"); widget.delete("1.0","end"); widget.insert("1.0",text); widget.config(state="disabled")

    def _help(self):
        messagebox.showinfo("Vision Lab – Hilfe",
            "Kamera ausdrücklich auswählen und starten. Passive Beobachtung sendet kein Test-DMX. "
            "Aktive sichere Profiltests benötigen vorbereitete Ausgabe, aktuelles Kamerabild und eine konkrete lokale Freigabe.\n\n"
            "Langzeitlernen speichert private Messwerte oder Kandidaten; der Datensammler verändert das aktive Modell nicht. "
            "Rohkanaltests ausschließlich an einer isolierten Lampe mit separater Laborfreigabe. Hazer/Lüfter bleiben manuell. "
            "Pausierte Forschung kann nur im selben Fenster mit unverändertem Patch und Kamera fortgesetzt werden.\n\n"
            "Hue nur für die gewählte Gruppe mit ausdrücklicher Freigabe; ursprüngliche Zustände werden wiederhergestellt. "
            "Unbestätigte Wiederherstellungen bleiben lokal vorgemerkt. Monitor ausschließlich Loopback, keine Bilder. "
            "Bilder nur ausdrücklich im Datensammler, kein Video. Supportberichte bleiben im privaten Arbeitsordner.\n\n"
            "BLACKOUT, veränderte Testbindung oder fehlende frische Bilder beenden die Testausgabe.",
            parent=self)

    def _close(self):
        if self._closed:return True
        self._invalidate_autolearn_callbacks()
        stopped=self._stop_camera()
        if self._research is not None:
            self.sessions.abandon_fixture_research(self._research["folder"])
            self._research=None
        self._stop_mobile_monitor()
        self._release_owned_test()
        if not stopped:
            return False
        self._closed=True
        if self._tick_id is not None:
            try:self.after_cancel(self._tick_id)
            except tk.TclError:pass
            self._tick_id=None
        self.destroy()
        return True
