"""Lifecycle of the original JoLight desktop controls on the public engine.

One engine and one audio source owner. No discovery, capture, network traffic,
report upload or model promotion occurs merely by constructing this session.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, fields, replace
import ipaddress
import json
import math
import os
from pathlib import Path
import stat
from threading import Lock
import time

from .artnet import ArtNetSender
from .audio import AudioAnalyzer, DemoAudioSource
from .brain import LightingBrain
from .engine import LightingEngine
from .fixtures import FixturePatch, validate_patch
from .models import AudioFeatures
from .outputs import NullOutput
from .patch_editor import EditableSetup
from .room_editor_model import RoomEditorModel, parse_room
from .setup_model import _unique_pairs, _reject_constant
from .taste import TasteStore

MODES = ("Aus", "Auto", "Dinner", "Party", "Rock", "Arbeitslicht")
AUDIO_TIMEOUT = 3.0
REFERENCE = Path(__file__).parent / "examples" / "recipe_reference"


def _read_snapshot(path, limit=1024*1024):
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
        raise ValueError("private regular snapshot required")
    with path.open("rb") as stream:
        raw = stream.read(limit+1)
    if len(raw) > limit:
        raise ValueError("private snapshot too large")
    return json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)


def load_desktop_setup(path):
    """Read an explicit copied setup, never change the installed configuration."""
    raw = _read_snapshot(path)
    if not isinstance(raw,dict) or set(raw) != {"patch","room"}:
        raise ValueError("combined patch/room snapshot required")
    patch = raw["patch"]
    if not isinstance(patch,dict) or set(patch) != {"fixtures"}:
        raise ValueError("expected patch fixture list")
    doc = EditableSetup(patch,raw["room"])
    return setup_from_document(doc)


def setup_from_document(doc):
    """Use a detached editor copy; never overwrite its source or active setup."""
    if not isinstance(doc,EditableSetup):
        raise TypeError("explicit editable setup required")
    allowed = {f.name for f in fields(FixturePatch)}
    if any(set(row)-allowed for row in doc.fixtures):
        raise ValueError("unknown fixture field")
    rows = doc.fixtures
    patches = []
    for row,p in zip(rows,doc._patches(rows)):
        instance = row.get("device_instance_id")
        if instance is not None and (not isinstance(instance,str) or not instance.strip()
                                          or len(instance)>160 or not instance.isprintable()):
            raise ValueError("invalid device instance")
        patches.append(replace(p,device_instance_id=instance))
    room = dict(doc.room_raw, fixtures=list(doc.poses.values()))
    return patches,parse_room(room)


def write_setup_copy(doc,path):
    setup_from_document(doc)
    data = {"patch":{"fixtures":doc.fixtures},
            "room":dict(doc.room_raw,fixtures=list(doc.poses.values()))}
    raw = json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2).encode()+b"\n"
    if len(raw)>1024*1024:
        raise ValueError("setup copy too large")
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


@dataclass(frozen=True, slots=True)
class ArtNetRoute:
    target: str
    universe: int

    def __post_init__(self):
        if not isinstance(self.target,str):
            raise ValueError("numeric local IPv4 destination required")
        address = ipaddress.IPv4Address(self.target)
        networks = ("127.0.0.0/8","10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")
        if not any(address in ipaddress.IPv4Network(n) for n in networks):
            raise ValueError("numeric local IPv4 destination required")
        if type(self.universe) is not int or not 0 <= self.universe <= 32767:
            raise ValueError("invalid Art-Net universe")


class _FixedRoute:
    """Lazy socket creation; route identity never changes while engine lives."""
    def __init__(self,route,factory):
        self.route,self.factory=route,factory
        self.backend=None
        self.failed=False

    def open(self):
        if self.backend is None:
            self.backend=self.factory(self.route)
        self.failed=False

    def send(self,frame):
        if self.backend is None:
            raise OSError("Art-Net route not armed")
        try:
            self.backend.send(frame)
        except OSError:
            self.failed=True
            raise

    def close(self):
        if self.backend is not None:
            self.backend.close()
            self.backend=None


def _private_member(root,name):
    path=root/name
    try:
        info=path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
        raise ValueError("unsafe private state member")
    return path


def _feature_valid(f,now):
    if not isinstance(f,AudioFeatures) or type(f.timestamp) not in (int,float):
        return False
    if not math.isfinite(f.timestamp) or not 0 <= now-f.timestamp <= AUDIO_TIMEOUT:
        return False
    for name in ("energy","bass","mid","high","beat_confidence","structure_confidence"):
        value=getattr(f,name)
        if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=1:
            return False
    return type(f.bpm) in (float,int) and math.isfinite(f.bpm) and 0<=f.bpm<=1000


class DesktopSession:
    """Owner of the existing engine/brain/audio trio; UI methods run on Tk thread."""
    def __init__(self,root,patches,room,*,route=None,audio=None,sender_factory=None,clock=time.monotonic):
        root=Path(root)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("explicit existing private state directory required")
        root=root.resolve(strict=True)
        info=root.stat()
        if os.name!="nt" and (info.st_uid!=os.getuid() or info.st_mode & 0o077):
            raise ValueError("private state directory must be owned and mode 0700")
        self.root=root
        self._root_identity=(info.st_dev,info.st_ino)
        self.route=route
        if route is not None and not isinstance(route,ArtNetRoute):
            raise TypeError("fixed ArtNetRoute required")
        patches=list(patches)
        validate_patch(patches)
        if any(p.universe!=1 for p in patches):
            raise ValueError("desktop engine uses one logical DMX universe")
        if route is not None:
            enabled={p.name for p in patches if p.enabled}
            if not enabled or room is None or not enabled <= set(room.fixtures):
                raise ValueError("physical route needs explicit fixture positions")
        factory=sender_factory or (lambda r:ArtNetSender(r.target,universe=r.universe))
        self.output=_FixedRoute(route,factory) if route else NullOutput()
        self.engine=LightingEngine(patches,self.output,room=room,
                                   live_audio_timeout_s=AUDIO_TIMEOUT if route else None)
        self.engine.state.master_intensity=.8
        self.engine.state.haze_enabled=False
        learning=_private_member(root,"learning.json")
        if learning.exists():
            values=_read_snapshot(learning,65536)
            if (not isinstance(values,dict) or set(values)-{"Dinner","Party","Rock","Auto"}
                    or any(type(v) not in (int,float) or not .65<=v<=1.35 for v in values.values())):
                raise ValueError("invalid private learning factors")
        self.brain=LightingBrain(str(learning))
        taste=_private_member(root,"taste.json")
        if taste.exists():
            data=_read_snapshot(taste)
            if not isinstance(data,dict) or data.get("version")!=1 or not isinstance(data.get("events"),list):
                raise ValueError("invalid private taste history")
        self.taste=TasteStore(str(taste),root=str(REFERENCE))
        self.audio=audio if audio is not None else AudioAnalyzer()
        self.demo=DemoAudioSource()
        self.clock=clock
        self.mode="Aus"
        self.latest_features=AudioFeatures()
        self.demo_running=False
        self._expected=False
        self._source_started=None
        self._received=None
        self._generation=0
        self._slot=None
        self._slot_lock=Lock()
        self._closed=False
        self._started=False
        self.status="Show AUS"

    def _open(self):
        if self._closed:
            raise RuntimeError("desktop session closed")

    def start(self):
        self._open()
        if not self._started:
            self.engine.start()
            self._started=True

    def arm(self):
        self._open()
        if self.engine.state.blackout:
            raise RuntimeError("BLACKOUT active")
        if self.engine.state.output_enabled:
            return
        if self.route is not None:
            if self.demo_running:
                raise RuntimeError("synthetic features cannot drive a physical route")
            self.output.open()
        self.engine.enable_output_safely()
        self.mode="Aus"
        self.status="Ausgabe vorbereitet, Show AUS"

    def disarm(self):
        self._open()
        self.engine.disable_output_safely()
        self.mode="Aus"
        self.status="Show AUS – Ausgabe deaktiviert"
        if self.route is not None and self.output.failed:
            self.status="Art-Net-Fehler – physische Abdunklung nicht bestätigt"

    def blackout(self,active):
        self._open()
        self.engine.set_blackout(bool(active))
        self.mode="Aus"
        self.status="BLACKOUT" if active else "BLACKOUT aufgehoben – Show AUS"

    def set_master(self,value):
        self._open()
        if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=100:
            raise ValueError("invalid master")
        self.engine.state.master_intensity=value/100

    def _reset_audio(self):
        # Invalidate callbacks before stopping the worker; acknowledge only
        # termination actually reported by the audio source.
        with self._slot_lock:
            self._generation+=1
            self._slot=None
            self._expected=False
        self._received=self._source_started=None
        self.latest_features=AudioFeatures()
        self.demo_running=False
        self.disarm()
        self.audio.stop()

    def start_audio(self,source):
        self._open()
        if not isinstance(source,str) or not source or len(source)>1024:
            raise ValueError("explicit audio source required")
        self._reset_audio()
        if self.audio.capture_active:
            raise RuntimeError("previous audio worker has not exited")
        self._source_started=self.clock()
        with self._slot_lock:
            self._expected=True
            generation=self._generation

        def callback(feature):
            with self._slot_lock:
                if not self._expected or self._generation!=generation:
                    return
                # A fatal callback cannot be hidden by a subsequent packet.
                if self._slot is not None and self._slot[0]:
                    return
                error=(not isinstance(feature,AudioFeatures) or
                       type(feature.timestamp) not in (int,float) or feature.timestamp<0)
                if isinstance(feature,AudioFeatures):
                    feature=replace(feature)
                self._slot=(error,feature)

        try:
            self.audio.start(source,callback)
        except Exception:
            self._reset_audio()
            raise
        self.status="Audioquelle startet – Show AUS"

    def stop_audio(self):
        self._open()
        self._reset_audio()
        self.status="Audioaufnahme beendet" if not self.audio.capture_active else "Audioaufnahme stoppt noch"

    def toggle_demo(self):
        self._open()
        if self.route is not None:
            raise PermissionError("synthetische Vorschau nur ohne Art-Net")
        was=self.demo_running
        self._reset_audio()
        if self.audio.capture_active:
            raise RuntimeError("previous audio worker has not exited")
        self.demo_running=not was
        if self.demo_running:
            self.demo=DemoAudioSource()
        self.status="Synthetische Audio-Merkmale" if self.demo_running else "Vorschau beendet"

    def has_fresh_audio(self):
        return (self._expected and self._received is not None
                and 0<=self.clock()-self._received<=AUDIO_TIMEOUT)

    def select_mode(self,mode):
        self._open()
        if mode not in MODES:
            raise ValueError("unknown show mode")
        if mode=="Aus":
            self.engine.deactivate_show(send_dark=True)
            self.mode="Aus"
            self.status="Show AUS"
            return
        if self.engine.state.blackout:
            raise PermissionError("BLACKOUT active")
        if self.route is not None:
            if not self.engine.state.output_enabled:
                raise PermissionError("Art-Net route not armed")
            if mode!="Arbeitslicht" and not self.has_fresh_audio():
                raise RuntimeError("fresh explicitly selected audio source required")
        self.brain.set_mode(mode)
        self.engine.set_intent(self.latest_features,self.brain.update(self.latest_features,now=self.clock()))
        self.engine.activate_show()
        if not self.engine.state.show_active:
            raise RuntimeError("show not activated")
        self.mode=mode
        self.status="Show aktiv: "+mode

    def _accept(self,feature):
        self.latest_features=feature
        if self.mode!="Aus" and self.engine.state.show_active and not self.engine.state.blackout:
            intent=self.brain.update(feature,now=self.clock())
            self.engine.set_intent(feature,intent)

    def tick(self):
        self._open()
        if self.route is not None and self.output.failed and self.engine.state.output_enabled:
            self.disarm()
            return
        if self.mode!="Aus" and not self.engine.state.show_active:
            self.mode="Aus"
            self.status="Show durch Engine beendet; erneut bewusst wählen"
        now=self.clock()
        with self._slot_lock:
            slot,self._slot=self._slot,None
        if slot is not None:
            error,feature=slot
            if error:
                self._reset_audio()
                self.status="Audiofehler – Show AUS, Ausgabe deaktiviert"
                return
            if (_feature_valid(feature,now) and
                    (self._received is None or feature.timestamp>self._received)):
                self._received=feature.timestamp
                self._accept(feature)
        if self.demo_running:
            self._accept(replace(self.demo.next(),timestamp=now))
        if self._expected:
            reference=self._received if self._received is not None else self._source_started
            if reference is not None and now-reference>AUDIO_TIMEOUT:
                self._reset_audio()
                self.status="Keine aktuellen Audiodaten – Show AUS, Ausgabe deaktiviert"

    def setup_snapshot(self):
        """Detached current in-memory setup for editor handoff."""
        self._open()
        return {"patch":{"fixtures":[asdict(p)|{"roles":list(p.roles)} for p in self.engine.patches]},
                "room":RoomEditorModel(self.engine.room).snapshot()}

    def apply_document(self,document,*,expected_snapshot=None):
        self._open()
        if expected_snapshot is not None and self.setup_snapshot()!=expected_snapshot:
            raise ValueError("setup changed since editor opened; reopen from the current session")
        if (self.engine.state.output_enabled or self.engine.state.show_active or
                self.engine.test_override_active or self.engine.state.blackout):
            raise PermissionError("setup changes require fully idle output")
        patches,room=setup_from_document(document)
        if self.route is not None:
            enabled={p.name for p in patches if p.enabled}
            if not enabled or not enabled <= set(room.fixtures):
                raise ValueError("physical route needs explicit fixture positions")
        self.engine.reload_setup(patches,room)
        self.mode="Aus"
        self.status="Getrennter Setup-Entwurf in Sitzung übernommen"

    def record_taste(self,kind,note=""):
        self._open()
        info=self.root.lstat()
        if (info.st_dev,info.st_ino)!=self._root_identity or not stat.S_ISDIR(info.st_mode):
            raise ValueError("private state directory changed")
        path=_private_member(self.root,"taste.json")
        current=_read_snapshot(path) if path.exists() else {"version":1,"events":[]}
        if current!=self.taste.data:
            raise RuntimeError("local feedback changed independently; restart before editing")
        recipes=list({i.recipe for i in self.engine.last_fixture_intents.values() if i.recipe})
        previous=deepcopy(self.taste.data)
        try:
            return self.taste.add_event(kind,self.engine.latest_intent.scene,
                                        self.latest_features.section,recipes,note=note,
                                        recipe_library=self.engine.recipe_engine.library)
        except Exception:
            self.taste.data=previous
            raise

    def close(self):
        if self._closed:
            return
        try:
            self._reset_audio()
        finally:
            try:
                self.engine.stop()
            finally:
                self._closed=True
                if self.route is not None:
                    self.output.close()
