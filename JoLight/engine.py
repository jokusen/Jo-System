from __future__ import annotations
import math
import threading
import time
from dataclasses import replace
from typing import Optional
from pathlib import Path

from .outputs import OutputBackend
from .fixtures import PROFILES, FixturePatch
from .models import AudioFeatures, EngineState, ShowIntent
from .scenes import SceneEngine
from .recipes import RecipeEngine, RecipeLibrary
from .spatial import RoomModel
from .spatial_planner import SpatialPlanner
from .output_ownership import OutputOwner, owner_priority


class LightingEngine:
    def __init__(self, patches: list[FixturePatch], sender: OutputBackend, room: RoomModel | None = None,
                 *, recipe_root: str | Path | None = None, live_audio_timeout_s: float | None = None):
        if (live_audio_timeout_s is not None and
                (type(live_audio_timeout_s) not in (int,float) or
                 not math.isfinite(live_audio_timeout_s) or live_audio_timeout_s <= 0)):
            raise ValueError("invalid live audio timeout")
        self._live_audio_timeout_s = live_audio_timeout_s
        self.patches = patches
        self.sender = sender
        self.scene_engine = SceneEngine()
        # The public repository ships one explicit reference recipe library.
        # Do not silently import a learned overlay from the host environment.
        root = Path(recipe_root) if recipe_root is not None else Path(__file__).parent / "examples" / "recipe_reference"
        self.recipe_engine = RecipeEngine(RecipeLibrary.from_root(str(root), include_overlay=False))
        self.room = room
        self.spatial_planner = SpatialPlanner(room) if room is not None else None
        self.state = EngineState(fixture_count=sum(1 for p in patches if p.enabled))
        self.latest_features = AudioFeatures(timestamp=time.monotonic())
        # True dark/idle startup. The engine thread may run, but until show_active is
        # explicitly armed it must not create or transmit a normal show frame.
        self.latest_intent = ShowIntent(
            mode="Aus", scene="Aus", section="idle", primary=(0, 0, 0), secondary=(0, 0, 0),
            intensity=0.0, movement=0.0, movement_speed=0.0, strobe=0.0,
            accent=0.0, haze=0.0, saturation=0.0, position="static",
            notes="Show aus – noch kein Modus gestartet",
        )
        self._lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self.fps = 30.0
        self._last_render_time: float | None = None
        self._movement_phase = 0.0
        self._smooth_movement: float | None = None
        self._smooth_speed: float | None = None
        self.last_fixture_intents: dict[str, ShowIntent] = {}
        self._smooth_targets: dict[str, tuple[float,float]] = {}
        # Optional safe manual frame used by calibration tools such as Vision Lab.
        # It never bypasses the normal output_enabled gate.
        self._test_override: bytes | None = None
        self._test_override_owner: object | None = None
        self._test_lease_timeout_s = None
        self._test_lease_deadline = None
        self._test_override_generation = 0
        self._transmitted_override_generation = 0
        self._transmitted_override_time = None
        # Frames selected before a safety/ownership change must never be revived.
        self._output_generation = 0
        self._output_owner = OutputOwner.NONE
        self._transmit_condition = threading.Condition(self._lock)
        # Exact last packet actually transmitted to hardware. This is different
        # from state.last_dmx, which may also contain preview/render data.
        self._last_transmitted_dmx: bytes = bytes(512)
        # Any frame actually sent to the real output. This is intentionally
        # separate from ``state.last_dmx`` because previews/renders must never be
        # mistaken for a physical Pan/Tilt reference.
        self._has_transmitted_frame = False
        self._has_transmitted_reference = False
        self.show_fade_seconds = 1.5
        self.home_return_seconds = 3.2
        self._show_stop_transition: dict | None = None

    @property
    def output_owner(self) -> OutputOwner:
        with self._lock:
            return self._output_owner

    def _claim_output_owner_locked(self, owner: OutputOwner, *, preempt: bool = False) -> None:
        owner = OutputOwner(owner)
        current = self._output_owner
        if current is owner:
            if preempt and owner is not OutputOwner.NONE:
                raise PermissionError(f"output owner already active: {owner.value}")
            return
        if current is not OutputOwner.NONE:
            if not preempt or owner_priority(owner) <= owner_priority(current):
                raise PermissionError(f"output is owned by {current.value}")
            if current is OutputOwner.AUTONOMOUS_TEST:
                self._cancel_test_override_locked(send_dark=True, force=True)
            elif current is OutputOwner.NORMAL_SHOW:
                self.state.show_active = False
                self._show_stop_transition = None
        # A newly claimed owner must never inherit an in-flight stop frame,
        # including a transition whose former owner is already NONE.
        self._output_generation += 1
        self._show_stop_transition = None
        self._output_owner = owner

    def claim_output_owner(self, owner: OutputOwner, *, preempt: bool = False) -> None:
        with self._lock:
            self._claim_output_owner_locked(owner, preempt=preempt)

    def release_output_owner(self, owner: OutputOwner) -> None:
        owner = OutputOwner(owner)
        with self._lock:
            if self._output_owner is not owner:
                raise PermissionError(f"output is owned by {self._output_owner.value}")
            if owner is OutputOwner.BLACKOUT and self.state.blackout:
                raise PermissionError("BLACKOUT can only be released through its explicit gate")
            self._output_generation += 1
            if owner is OutputOwner.AUTONOMOUS_TEST:
                self._cancel_test_override_locked(send_dark=True, force=True)
            elif owner is OutputOwner.NORMAL_SHOW:
                self.state.show_active = False
                self._show_stop_transition = None
            self._output_owner = OutputOwner.NONE

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        # If output is live, darken the last *real* frame before shutting the
        # sender thread down. Never fabricate a raw all-zero frame.
        try:
            self.disable_output_safely()
        except Exception:
            pass
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None

    def reload_setup(self, patches: list[FixturePatch], room: RoomModel | None) -> None:
        """Hot-reload patch and virtual-room assignment without restarting the app."""
        with self._lock:
            self._output_generation += 1
            # Darken the transmitted frame using the OLD patch before changing
            # address relationships. A failed send leaves the old reference
            # available for a later safe-dark retry; do not install the new patch.
            self._cancel_test_override_locked(send_dark=False, force=True)
            self.state.show_active = False
            self._show_stop_transition = None
            self._output_owner = OutputOwner.BLACKOUT if self.state.blackout else OutputOwner.NONE
            if self.state.output_enabled and self._has_transmitted_frame:
                dark = bytes(self.safe_dark_frame())
                self.sender.send(dark)
                self._last_transmitted_dmx = dark
                self.state.last_dmx = dark
            self.state.output_enabled = False
            self.patches = patches
            self.room = room
            self.spatial_planner = SpatialPlanner(room) if room is not None else None
            self.state.fixture_count = sum(1 for p in patches if p.enabled)
            self._smooth_targets.clear()
            self._show_stop_transition = None
            self.last_fixture_intents.clear()
            # A changed patch invalidates every byte-position relationship from
            # the old patch. Never reuse a previous hardware reference.
            self._last_transmitted_dmx = bytes(512)
            self._has_transmitted_frame = False
            self._has_transmitted_reference = False
            self.state.last_dmx = bytes(512)

    def patch_fingerprint(self) -> tuple[tuple[object, ...], ...]:
        """Immutable safety-relevant identity of the patch currently in use."""
        with self._lock:
            return tuple((p.name, p.profile, p.address, p.universe, p.enabled,
                          p.invert_pan, p.invert_tilt, p.home_pan, p.home_tilt)
                         for p in self.patches)

    def set_intent(self, features: AudioFeatures, intent: ShowIntent) -> None:
        with self._lock:
            self.latest_features = features
            if not self.state.blackout:
                self.latest_intent = intent

    def _run(self) -> None:
        next_tick = time.monotonic()
        while self._running:
            now = time.monotonic()
            if now < next_tick:
                time.sleep(min(0.01, next_tick - now))
                continue
            next_tick += 1.0 / self.fps
            with self._lock:
                self._expire_test_lease_locked(now)
                intent = self.latest_intent
                override = self._test_override
                show_active = bool(self.state.show_active)
                blackout = bool(self.state.blackout)
                output_enabled = bool(self.state.output_enabled)
                stop_transition = self._show_stop_transition
                output_generation = self._output_generation
                override_generation = self._test_override_generation
                feature_timestamp = self.latest_features.timestamp

            # For explicitly configured live desktop audio output, the engine
            # itself fails dark even if the GUI or an audio callback stalls.
            # Static work light and separately owned fixture tests are not
            # audio-driven. No other existing engine caller is changed.
            if (self._live_audio_timeout_s is not None and show_active and
                    output_enabled and not blackout and intent.mode != "Arbeitslicht" and
                    (type(feature_timestamp) not in (int,float) or not math.isfinite(feature_timestamp) or
                     not 0 <= now-feature_timestamp <= self._live_audio_timeout_s)):
                self.disable_output_safely()
                continue

            # BLACKOUT is the highest-priority gate. It must win even over an
            # active Vision/calibration override. Releasing blackout must not
            # unexpectedly resume a stale test override.
            if blackout:
                if output_enabled and self._has_transmitted_frame:
                    dmx = self.safe_dark_frame()
                    should_send = True
                else:
                    dmx = None
                    should_send = False
            # Calibration overrides are explicit user actions and are allowed
            # while the normal show is inactive, but never through BLACKOUT.
            elif override is not None:
                dmx = bytearray(override)
                should_send = output_enabled
            elif show_active:
                dmx = self.render_frame(intent, now)
                should_send = output_enabled
            elif stop_transition is not None and output_enabled:
                dmx, done = self._render_show_stop_transition(stop_transition, now)
                should_send = True
                if done:
                    with self._lock:
                        if self._show_stop_transition is stop_transition:
                            self._show_stop_transition = None
            else:
                # Before the first real takeover, stay completely silent: a raw
                # zero frame could move heads. After JoLight has actually driven
                # the rig once, keep sending a position-preserving dark frame so
                # fixtures do not fall into a No-DMX Auto/Sound mode while the
                # operator merely selected Show AUS.
                if output_enabled and self._has_transmitted_frame:
                    dmx = self.safe_dark_frame()
                    should_send = True
                else:
                    should_send = False
                    dmx = None

            if dmx is not None:
                # Serialize the last gate check and handoff with BLACKOUT. The
                # generation also rejects stale frames after a quick release.
                with self._lock:
                    if (output_generation != self._output_generation
                            or blackout != bool(self.state.blackout)
                            or (should_send and not self.state.output_enabled)):
                        continue
                    self.state.last_dmx = bytes(dmx)
                    if should_send:
                        try:
                            self.sender.send(dmx)
                            self._last_transmitted_dmx = bytes(dmx)
                            self._has_transmitted_frame = True
                            if override is not None:
                                if self._transmitted_override_generation != override_generation:
                                    self._transmitted_override_time = time.monotonic()
                                self._transmitted_override_generation = override_generation
                                # The condition shares the lock already held.
                                self._transmit_condition.notify_all()
                            if show_active and override is None and not blackout:
                                self._has_transmitted_reference = True
                        except OSError:
                            pass

    def activate_show(self) -> None:
        """Allow the lighting brain to drive fixtures after explicit user action."""
        with self._lock:
            if self.state.blackout:
                return
            self._claim_output_owner_locked(OutputOwner.NORMAL_SHOW)
            self._output_generation += 1
            self._show_stop_transition = None
            self._smooth_targets.clear()
            self.state.show_active = True

    def deactivate_show(self, send_dark: bool = True) -> None:
        """Stop the show with a controlled fade and a slow return to each fixture home position."""
        now=time.monotonic()
        with self._lock:
            self._output_generation += 1
            was_active = bool(self.state.show_active)
            self.state.show_active = False
            self.latest_intent = ShowIntent(
                mode="Aus", scene="Aus", section="idle", primary=(0, 0, 0), secondary=(0, 0, 0),
                intensity=0.0, movement=0.0, movement_speed=0.0, strobe=0.0,
                accent=0.0, haze=0.0, saturation=0.0, position="static", notes="Show aus – Fade/Home läuft",
            )
            can_transition = bool(send_dark and was_active and self.state.output_enabled and self._has_transmitted_frame)
            if self._output_owner is OutputOwner.NORMAL_SHOW:
                self._output_owner = OutputOwner.NONE
            if can_transition:
                source=bytes(self._last_transmitted_dmx)
                dark=bytes(self._fade_frame(source,0.0))
                home=bytes(self.home_dark_frame(dark))
                self._show_stop_transition={
                    "start":now,"source":source,"dark":dark,"home":home,
                    "fade":max(.05,float(self.show_fade_seconds)),
                    "home_time":max(.05,float(self.home_return_seconds)),
                }
            else:
                self._show_stop_transition=None

    def _fade_frame(self, source: bytes | bytearray, factor: float) -> bytearray:
        """Fade only emitting channels; unsafe effect/strobe channels are disabled immediately."""
        k=max(0.0,min(1.0,float(factor)))
        frame=bytearray(source if len(source)==512 else bytes(512))
        for p in self.patches:
            if not p.enabled or p.universe!=1: continue
            prof=PROFILES[p.profile]; start=p.address-1
            vals=list(frame[start:start+prof.channels])
            key=getattr(prof,'key','')
            if key=='spotone_11':
                vals[6]=0; vals[7]=int(round(vals[7]*k)); vals[9]=0; vals[10]=0
            elif key=='washq_14':
                # Ch6 is dimmer/strobe: leave the strobe range immediately and fade only in dimmer range.
                cur=vals[5]
                vals[5]=int(round(8+(cur-8)*k)) if k>.001 and 8<=cur<=134 else 0
                for i in range(10,14): vals[i]=0
            elif key=='crownfx_22':
                strobe={4,9,14,18,19,20,21}
                for i in range(len(vals)):
                    vals[i]=0 if i in strobe else int(round(vals[i]*k))
            elif key=='superfly_5':
                vals[0]=int(round(vals[0]*k)); vals[2]=0; vals[4]=0
            elif key=='hz200_2':
                vals=[int(round(v*k)) for v in vals]
            elif hasattr(prof,'mapping'):
                scale_kinds={'dimmer','red','green','blue','white','amber','uv','haze','fan'}
                zero_kinds={'strobe'}
                for ch in getattr(prof,'mapping',()):
                    idx=int(getattr(ch,'number',0))-1; kind=str(getattr(ch,'kind','')).lower()
                    if not 0<=idx<len(vals): continue
                    if kind in scale_kinds: vals[idx]=int(round(vals[idx]*k))
                    elif kind in zero_kinds: vals[idx]=int(getattr(ch,'safe_value',0))
                    elif kind=='dimmer_strobe':
                        par=getattr(ch,'params',{}) or {}; dmin=int(par.get('dimmer_min',0)); dmax=int(par.get('dimmer_max',255))
                        source_level=vals[idx]
                        # Never transform a low dimmer or strobe byte into a bright flash.
                        vals[idx]=int(round(dmin+(source_level-dmin)*k)) if k>0 and dmin<=source_level<=dmax else int(getattr(ch,'safe_value',0))
            frame[start:start+prof.channels]=bytes(max(0,min(255,int(v))) for v in vals)
        return frame

    @staticmethod
    def _generic_position_axes(profile):
        """One unambiguous coarse byte and at most one fine byte per axis."""
        result = []
        for axis in ("pan", "tilt"):
            coarse = [int(ch.number)-1 for ch in getattr(profile,"mapping",())
                      if str(ch.kind).lower()==axis and 1<=int(ch.number)<=profile.channels]
            fine = [int(ch.number)-1 for ch in getattr(profile,"mapping",())
                    if str(ch.kind).lower()==axis+"_fine" and 1<=int(ch.number)<=profile.channels]
            if len(coarse)==1 and len(fine)<=1 and (not fine or coarse[0]!=fine[0]):
                result.append((coarse[0],fine[0] if fine else None))
        return result

    def home_dark_frame(self, source: bytes | bytearray | None = None) -> bytearray:
        """Dark frame with every moving fixture at its configured home pan/tilt."""
        base=self.safe_dark_frame() if source is None else self._darken_frame(source)
        frame=bytearray(base)
        now=time.monotonic()
        for p in self.patches:
            if not p.enabled or p.universe!=1: continue
            prof=PROFILES[p.profile]
            if not ('position.pan' in prof.capabilities or 'position.tilt' in prof.capabilities): continue
            intent=ShowIntent(mode='Aus',scene='Aus',intensity=0.0,movement=0.0,movement_speed=0.0,strobe=0.0,position='static',target_pan=p.home_pan,target_tilt=p.home_tilt)
            vals=list(prof.render(intent,now,0.0,p)); start=p.address-1
            # Copy only pan/tilt bytes; speed remains unchanged so our 30 Hz interpolation determines the return rate.
            if getattr(prof,'key','') in ('spotone_11','washq_14'):
                for i in (0,1,2,3): frame[start+i]=max(0,min(255,int(vals[i])))
            elif hasattr(prof,'mapping'):
                for coarse,fine in self._generic_position_axes(prof):
                    for idx in (coarse,fine):
                        if idx is not None and 0<=idx<len(vals):
                            frame[start+idx]=max(0,min(255,int(vals[idx])))
        return frame

    def _render_show_stop_transition(self, tr: dict, now: float) -> tuple[bytearray,bool]:
        age=max(0.0,float(now)-float(tr['start'])); fade=float(tr['fade']); home_time=float(tr['home_time'])
        # Light fade and mechanical home return overlap; effects are already made safe by _fade_frame.
        light_k=max(0.0,1.0-age/fade)
        frame=self._fade_frame(tr['source'],light_k)
        move_p=max(0.0,min(1.0,age/home_time)); move_p=move_p*move_p*(3.0-2.0*move_p)
        dark=tr['dark']; home=tr['home']
        for p in self.patches:
            if not p.enabled or p.universe!=1: continue
            prof=PROFILES[p.profile]; start=p.address-1
            pairs=[]
            indices=[]
            if getattr(prof,'key','') in ('spotone_11','washq_14'):
                pairs=[(0,1),(2,3)]
            elif hasattr(prof,'mapping'):
                for coarse,fine in self._generic_position_axes(prof):
                    if fine is None:
                        indices.append(coarse)
                    else:
                        pairs.append((coarse,fine))
            # Interpolate each uniquely mapped 16-bit pair numerically, not
            # each byte separately across a coarse-byte boundary.
            for a,b in pairs:
                sv=(dark[start+a]<<8)|dark[start+b]; hv=(home[start+a]<<8)|home[start+b]
                v=int(round(sv+(hv-sv)*move_p)); frame[start+a]=(v>>8)&255; frame[start+b]=v&255
            for idx in indices:
                frame[start+idx]=max(0,min(255,int(round(dark[start+idx]+(home[start+idx]-dark[start+idx])*move_p))))
        done=age>=max(fade,home_time)
        if done: frame=bytearray(home)
        return frame,done

    @property
    def has_position_reference(self) -> bool:
        """True after JoLight has actually sent at least one normal show frame."""
        return bool(self._has_transmitted_reference)

    def _preserve_position_channels(self, profile, patch: FixturePatch, values: list[int]) -> list[int]:
        """Copy Pan/Tilt/speed bytes from the last packet actually sent to hardware."""
        if not self._has_transmitted_reference:
            raise ValueError("Noch keine reale JoLight-Position bekannt. Bewegungsbereich freigeben oder zuerst kurz eine Showposition senden.")
        start = patch.address - 1
        old = list(self._last_transmitted_dmx[start:start + profile.channels])
        if len(old) != profile.channels:
            raise ValueError("Letzte DMX-Referenz ist unvollständig")
        key = getattr(profile, "key", "")
        if key == "spotone_11":
            for i in (0,1,2,3,8): values[i] = old[i]
        elif key == "washq_14":
            for i in (0,1,2,3,4): values[i] = old[i]
        elif hasattr(profile, "mapping"):
            position_kinds={"pan","pan_fine","tilt","tilt_fine","move_speed_slowfast","move_speed_fastslow"}
            for ch in getattr(profile,"mapping",()):
                idx=int(getattr(ch,"number",0))-1
                if 0 <= idx < len(values) and str(getattr(ch,"kind","")).lower() in position_kinds:
                    values[idx]=old[idx]
        return values

    def _darken_frame(self, source: bytes | bytearray) -> bytearray:
        """Darken emitting channels in *source* while preserving position channels."""
        frame = bytearray(source if len(source) == 512 else bytes(512))
        for p in self.patches:
            if not p.enabled or p.universe != 1:
                continue
            profile = PROFILES[p.profile]
            start = p.address - 1
            vals = list(frame[start:start + profile.channels])
            if len(vals) != profile.channels:
                continue
            key = getattr(profile, "key", "")
            if key == "spotone_11":
                for i in (4, 5, 6, 7, 9, 10):
                    if i < len(vals): vals[i] = 0
            elif key == "washq_14":
                for i in range(5, len(vals)): vals[i] = 0
            elif key in ("crownfx_22", "superfly_5", "hz200_2"):
                vals = [0] * len(vals)
            elif hasattr(profile, "mapping"):
                position_kinds = {"pan","pan_fine","tilt","tilt_fine","move_speed_slowfast","move_speed_fastslow"}
                previous = vals
                vals = [0] * len(previous)
                for ch in getattr(profile, "mapping", ()):
                    idx = int(getattr(ch, "number", 0)) - 1
                    if 0 <= idx < len(vals):
                        kind = str(getattr(ch, "kind", "")).lower()
                        vals[idx] = previous[idx] if kind in position_kinds else int(getattr(ch, "safe_value", 0))
            else:
                vals = [0] * len(vals)
            frame[start:start + profile.channels] = bytes(max(0,min(255,int(v))) for v in vals)
        return frame

    def safe_dark_frame(self) -> bytearray:
        """Darken the last frame *actually transmitted* to hardware.

        Preview/render data in ``state.last_dmx`` is deliberately ignored. This
        prevents a virtual Pan/Tilt position that was never sent from being used
        as a supposedly safe hardware reference.
        """
        source = self._last_transmitted_dmx if self._has_transmitted_frame else bytes(512)
        return self._darken_frame(source)

    @property
    def has_transmitted_frame(self) -> bool:
        return bool(self._has_transmitted_frame)

    @property
    def has_transmitted_reference(self) -> bool:
        """Whether physical output established a trustworthy rig position."""
        return bool(self._has_transmitted_reference)

    @property
    def show_stop_transition_active(self) -> bool:
        """Whether a stopped show still owns output for its dark/home transition."""
        with self._lock:
            return self._show_stop_transition is not None

    def neutral_dark_frame(self) -> bytearray:
        """Predictable dark takeover frame with moving fixtures at neutral center.

        Used only after the operator explicitly confirms that connected moving heads
        have free travel. This is safer than a raw zero frame when no previous DMX
        position reference exists.
        """
        frame=bytearray(512); now=time.monotonic()
        neutral=ShowIntent(mode="Test",scene="Test",primary=(255,255,255),secondary=(255,255,255),
                           intensity=0.0,movement=0.0,movement_speed=0.0,strobe=0.0,accent=0.0,haze=0.0,
                           position="static",target_pan=.5,target_tilt=.5)
        for p in self.patches:
            if not p.enabled or p.universe!=1: continue
            profile=PROFILES[p.profile]
            vals=profile.render(neutral,now,0.0,p)
            start=p.address-1
            frame[start:start+profile.channels]=bytes(max(0,min(255,int(v))) for v in vals)
        return self._darken_frame(frame)

    def acquire_test_override(self, owner: object, *, lease_timeout_s: float | None = None) -> None:
        if (lease_timeout_s is not None and
                (owner is None or type(lease_timeout_s) not in (int,float) or
                 not math.isfinite(lease_timeout_s) or not 0 < lease_timeout_s <= 30)):
            raise ValueError("invalid test-owner freshness timeout")
        with self._lock:
            self._expire_test_lease_locked(time.monotonic())
            if self._test_override_owner not in (None, owner):
                raise RuntimeError("Ein anderer Test besitzt bereits die DMX-Testausgabe")
            if self._test_override is not None and self._test_override_owner is None:
                raise RuntimeError("Eine andere Testausgabe ist bereits aktiv")
            self._claim_output_owner_locked(OutputOwner.AUTONOMOUS_TEST)
            if self._test_override_owner is owner and self._test_lease_timeout_s is not None:
                raise PermissionError("renew existing scoped lease instead of reacquiring")
            self._test_override_owner = owner
            self._test_lease_timeout_s=lease_timeout_s
            self._test_lease_deadline=(time.monotonic()+lease_timeout_s
                                      if lease_timeout_s is not None else None)

    def _expire_test_lease_locked(self, now):
        if self._test_lease_deadline is not None and now >= self._test_lease_deadline:
            self._cancel_test_override_locked(send_dark=True,force=True)

    def renew_test_override(self, owner: object) -> None:
        """Trusted caller renews only after independently validated fresh input."""
        with self._lock:
            now=time.monotonic()
            self._expire_test_lease_locked(now)
            if (owner is None or self._test_override_owner is not owner or
                    self._test_lease_timeout_s is None or not self.state.output_enabled or
                    self.state.blackout or self._output_owner is not OutputOwner.AUTONOMOUS_TEST):
                raise PermissionError("test-owner lease unavailable")
            self._test_lease_deadline=now+self._test_lease_timeout_s

    def release_test_override(self, owner: object, send_dark: bool = True) -> None:
        with self._lock:
            self._cancel_test_override_locked(send_dark=send_dark, owner=owner)
            self._test_override_owner = None
            self._test_lease_timeout_s=None
            self._test_lease_deadline=None
            if self._output_owner is OutputOwner.AUTONOMOUS_TEST:
                self._output_generation += 1
                self._output_owner = OutputOwner.NONE

    def cancel_test_override(self, send_dark: bool = True, owner: object | None = None) -> None:
        """Synchronously end any calibration override.

        This method is safe to call while closing a Vision window, stopping a
        camera or engaging BLACKOUT. It does not rely on a Tk ``after`` callback
        that may never run after a window is destroyed.
        """
        with self._lock:
            self._cancel_test_override_locked(send_dark=send_dark, owner=owner)

    def _cancel_test_override_locked(self, *, send_dark: bool,
                                     owner: object | None = None,
                                     force: bool = False) -> None:
        if not force:
            if owner is None and self._test_override_owner is not None:
                raise PermissionError("DMX-Testausgabe gehört einer anderen Sitzung")
            if owner is not None and self._test_override_owner is not owner:
                raise PermissionError("DMX-Testausgabe gehört einer anderen Sitzung")
        had_override = self._test_override is not None
        if had_override:
            self._output_generation += 1
        self._test_override = None
        if force:
            self._test_override_owner = None
            self._test_lease_timeout_s=None
            self._test_lease_deadline=None
        # The ownerless legacy call acquired a temporary autonomous owner;
        # cancelling it must release that owner, unlike a scoped session.
        if self._test_override_owner is None and self._output_owner is OutputOwner.AUTONOMOUS_TEST:
            self._output_generation += 1
            self._output_owner = OutputOwner.NONE
        if (send_dark and had_override and self.state.output_enabled
                and self._has_transmitted_frame):
            try:
                dark = self.safe_dark_frame()
                self.sender.send(dark)
                self.state.last_dmx = bytes(dark)
                self._last_transmitted_dmx = bytes(dark)
                self._has_transmitted_frame = True
            except OSError:
                pass

    def force_cancel_test_override(self, send_dark: bool = True) -> None:
        """Global safety-gate cancellation; never use for ordinary test cleanup."""
        with self._lock:
            self._cancel_test_override_locked(send_dark=send_dark, force=True)

    def set_blackout(self, active: bool) -> None:
        """Set the emergency software blackout gate.

        Activating blackout irreversibly stops the selected show/override and
        invalidates pending frames. Release requires a new show activation.
        """
        active = bool(active)
        with self._lock:
            self.state.blackout = active
            if active:
                self._output_generation += 1
                self._cancel_test_override_locked(send_dark=False, force=True)
                self._output_owner = OutputOwner.BLACKOUT
                self._show_stop_transition = None
                self.state.show_active = False
                self.latest_intent = ShowIntent(
                    mode="Aus", scene="Aus", section="idle", primary=(0,0,0), secondary=(0,0,0),
                    intensity=0.0, movement=0.0, movement_speed=0.0, strobe=0.0,
                    accent=0.0, haze=0.0, saturation=0.0, position="static",
                    notes="BLACKOUT – Show erneut freigeben",
                )
                if self.state.output_enabled and self._has_transmitted_frame:
                    try:
                        dark = self.safe_dark_frame()
                        self.sender.send(dark)
                        self.state.last_dmx = bytes(dark)
                        self._last_transmitted_dmx = bytes(dark)
                    except OSError:
                        pass
                self._transmit_condition.notify_all()
            elif self._output_owner is OutputOwner.BLACKOUT:
                self._output_generation += 1
                self._output_owner = OutputOwner.NONE

    def enable_output_safely(self) -> None:
        """Arm physical output without allowing a previously selected show/test to fire.

        Enabling the transport is deliberately a *preparation* step only. Any show
        mode selected while output was disabled is discarded, and any stale Vision
        override is cancelled. A new show mode or an explicitly unlocked Vision test
        must be chosen afterwards before the sender is allowed to transmit.
        """
        with self._lock:
            self._output_generation += 1
            self._cancel_test_override_locked(send_dark=False, force=True)
            self._show_stop_transition = None
            self._output_owner = OutputOwner.NONE
            self.state.output_enabled = True
            self.state.show_active = False
            self.latest_intent = ShowIntent(
                mode="Aus", scene="Aus", section="idle", primary=(0,0,0), secondary=(0,0,0),
                intensity=0.0, movement=0.0, movement_speed=0.0, strobe=0.0,
                accent=0.0, haze=0.0, saturation=0.0, position="static",
                notes="DMX vorbereitet – Show noch nicht freigegeben",
            )

    def disable_output_safely(self) -> None:
        """Darken the currently transmitted look, then stop network output.

        If JoLight has never transmitted a frame, no packet is fabricated: a raw
        zero frame could itself move a head.
        """
        with self._lock:
            self._output_generation += 1
            self._cancel_test_override_locked(send_dark=False, force=True)
            self._show_stop_transition = None
            self._output_owner = OutputOwner.NONE
            was_enabled = bool(self.state.output_enabled)
            self.state.output_enabled = False
            self.state.show_active = False
            self.latest_intent = ShowIntent(
                mode="Aus", scene="Aus", section="idle", primary=(0,0,0), secondary=(0,0,0),
                intensity=0.0, movement=0.0, movement_speed=0.0, strobe=0.0,
                accent=0.0, haze=0.0, saturation=0.0, position="static", notes="Ausgabe aus"
            )
            if was_enabled and self._has_transmitted_frame:
                try:
                    dark = self.safe_dark_frame()
                    self.sender.send(dark)
                    self.state.last_dmx = bytes(dark)
                    self._last_transmitted_dmx = bytes(dark)
                except OSError:
                    pass

    def set_test_override(self, frame: bytes | bytearray | None,
                          owner: object | None = None) -> int:
        """Temporarily replace the rendered frame for safe fixture calibration.

        The override is still subject to ``state.output_enabled`` in the output loop.
        Passing ``None`` returns control to the normal lighting brain.
        """
        with self._lock:
            self._expire_test_lease_locked(time.monotonic())
            if self._test_override_owner is not owner:
                raise PermissionError("DMX-Testausgabe gehört einer anderen Sitzung")
            if frame is None:
                self._cancel_test_override_locked(send_dark=True, owner=owner)
                return self._test_override_generation
            if self.state.blackout:
                raise RuntimeError("BLACKOUT ist aktiv. Lampentests sind gesperrt.")
            data = bytes(frame)
            if len(data) != 512:
                raise ValueError("Testframe muss genau 512 DMX-Kanäle enthalten")
            if owner is None:
                if self._output_owner is not OutputOwner.AUTONOMOUS_TEST:
                    self._claim_output_owner_locked(OutputOwner.AUTONOMOUS_TEST, preempt=True)
            elif self._output_owner is not OutputOwner.AUTONOMOUS_TEST:
                raise PermissionError("DMX-Testausgabe besitzt keine aktive Freigabe")
            self._output_generation += 1
            self._test_override = data
            self._test_override_generation += 1
            return self._test_override_generation

    def test_override_owner_valid(self,owner: object) -> bool:
        with self._lock:
            self._expire_test_lease_locked(time.monotonic())
            return bool(owner is not None and owner is self._test_override_owner
                        and self.state.output_enabled and not self.state.blackout
                        and self._output_owner is OutputOwner.AUTONOMOUS_TEST)

    def test_override_receipt_time(self,generation: int,owner: object) -> float | None:
        """First successful sender handoff for this exact owner and generation.

        This monotonic software timestamp is not an optical/hardware receipt.
        Repeated sends of the same override do not move the time origin.
        """
        with self._lock:
            self._expire_test_lease_locked(time.monotonic())
            if (owner is not None and owner is self._test_override_owner
                    and self.state.output_enabled and not self.state.blackout
                    and self._test_override is not None
                    and generation==self._test_override_generation==self._transmitted_override_generation):
                return self._transmitted_override_time
            return None

    def test_override_transmitted(self,generation: int,owner: object) -> bool:
        """Nonblocking exact-owner receipt for a frame submitted by a UI."""
        return self.test_override_receipt_time(generation,owner) is not None

    def wait_for_test_override_transmission(self, generation: int, timeout: float = 1.0) -> None:
        """Wait until the asynchronous sender has physically sent this override."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._transmit_condition:
            while True:
                if (self.state.blackout or not self.state.output_enabled
                        or self._test_override is None or self._test_override_generation != generation):
                    raise RuntimeError("Testübertragung durch BLACKOUT/Ausgabe AUS oder geänderte Probe abgebrochen")
                if self._transmitted_override_generation == generation:
                    return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("DMX-Testframe wurde nicht rechtzeitig übertragen")
                self._transmit_condition.wait(min(remaining, 0.02))

    def _calibration_base_frame(self, allow_position_takeover: bool) -> bytearray:
        if self._has_transmitted_reference:
            return self.safe_dark_frame()
        if allow_position_takeover is True:
            return self.neutral_dark_frame()
        position_kinds = {"pan","pan_fine","tilt","tilt_fine"}
        for patch in self.patches:
            if not patch.enabled or patch.universe != 1:
                continue
            profile = PROFILES[patch.profile]
            if ({"position.pan","position.tilt"} & set(profile.capabilities)
                    or any(str(ch.kind).lower() in position_kinds for ch in getattr(profile,"mapping",()))):
                raise PermissionError("Keine Positionsreferenz; explizite mechanische Freigabe erforderlich")
        return self.safe_dark_frame()

    def fixture_test_frame(self, fixture_name: str, intent: ShowIntent, now: float | None = None,
                           preserve_position: bool = False, allow_position_takeover: bool = False) -> bytearray:
        """Render only one fixture through its *normal safe semantic profile*.

        This deliberately does not expose raw-channel writes to the Vision Lab; Auto/Sound/Reset
        safety from the fixture profile therefore stays intact during learning.
        """
        now = time.monotonic() if now is None else float(now)
        p = next((x for x in self.patches if x.enabled and x.name == fixture_name), None)
        if p is None:
            raise ValueError(f"Fixture nicht gefunden oder deaktiviert: {fixture_name}")
        profile = PROFILES[p.profile]
        test_intent = replace(intent)
        values = profile.render(test_intent, now, 0.0, p)
        if preserve_position and ("position.pan" in profile.capabilities or "position.tilt" in profile.capabilities):
            values = self._preserve_position_channels(profile, p, list(values))
        if len(values) != profile.channels:
            raise RuntimeError(f"Profil {p.profile} lieferte {len(values)} statt {profile.channels} Kanäle")
        # Start from a position-preserving dark frame. If no real reference exists,
        # only an explicit operator movement release may create a neutral-center
        # takeover frame for all moving fixtures. Never silently fall back to raw
        # Pan/Tilt zeros during a Vision test.
        frame = self._calibration_base_frame(allow_position_takeover)
        if p.universe != 1:
            raise ValueError("Vision-Test unterstützt aktuell nur Universe 1")
        start = p.address - 1
        for i, value in enumerate(values):
            frame[start+i] = max(0, min(255, int(value)))
        return frame

    def fixture_research_frame(self, fixture_name: str, values: list[int] | tuple[int, ...], *,
                               lab_authorized: bool = False,
                               allow_position_takeover: bool = False) -> bytearray:
        """Build one explicit raw-channel frame for the isolated research lab.

        This is deliberately separate from :meth:`fixture_test_frame`. Normal
        learning and show code therefore cannot accidentally activate Reset,
        Auto/Sound or an unknown raw channel. The caller must positively assert
        the laboratory authorization for every frame.
        """
        if lab_authorized is not True:
            raise PermissionError("Fixture-Forschung benötigt die ausdrückliche Laborfreigabe")
        if self.state.blackout:
            raise RuntimeError("BLACKOUT ist aktiv. Fixture-Forschung ist gesperrt.")
        patch = next((item for item in self.patches if item.enabled and item.name == fixture_name), None)
        if patch is None:
            raise ValueError(f"Fixture nicht gefunden oder deaktiviert: {fixture_name}")
        if patch.universe != 1:
            raise ValueError("Fixture-Forschung unterstützt aktuell nur Universe 1")
        profile = PROFILES[patch.profile]
        raw = [max(0, min(255, int(value))) for value in values]
        if len(raw) != profile.channels:
            raise ValueError(f"Profil {patch.profile} erwartet {profile.channels} statt {len(raw)} Kanalwerten")
        frame = self._calibration_base_frame(allow_position_takeover)
        start = patch.address - 1
        frame[start:start + profile.channels] = bytes(raw)
        return frame

    @property
    def test_override_active(self) -> bool:
        with self._lock:
            return self._test_override is not None

    @property
    def last_transmitted_frame(self) -> bytes | None:
        """Read-only physical-state snapshot for safety audit adapters."""
        with self._lock:
            return bytes(self._last_transmitted_dmx) if self._has_transmitted_frame else None

    def render_frame(self, intent: ShowIntent, now: float) -> bytearray:
        dmx = bytearray(512)
        if self.state.blackout:
            return dmx

        # Global master remains semantic and is applied before any fixture translation.
        effective = ShowIntent(**{k: getattr(intent, k) for k in ShowIntent.__dataclass_fields__})
        master = max(0.0, min(1.0, self.state.master_intensity))
        # The hazer is manual-only; a music/show intent is never its trigger.
        effective.haze = 0.0

        # Physical movement is intentionally smoothed. A break/drop may change music energy
        # instantly, but a real moving head should not jump to a new trajectory amplitude.
        if self._last_render_time is None or now < self._last_render_time:
            self._smooth_movement = effective.movement
            self._smooth_speed = effective.movement_speed
            dt = 1.0 / self.fps
        else:
            dt = max(0.0, min(0.25, now - self._last_render_time))
            import math
            a_move = 1.0 - math.exp(-dt / 1.20)
            a_speed = 1.0 - math.exp(-dt / 1.50)
            self._smooth_movement += a_move * (effective.movement - self._smooth_movement)
            self._smooth_speed += a_speed * (effective.movement_speed - self._smooth_speed)
        self._last_render_time = now
        effective.movement = float(self._smooth_movement)
        effective.movement_speed = float(self._smooth_speed)
        # Integrate elapsed time, not absolute monotonic time times the current speed.
        self._movement_phase += dt * (0.08 + 0.48 * effective.movement_speed)
        phase = self._movement_phase
        for p in self.patches:
            if not p.enabled or p.universe != 1:
                continue  # v0.3 renderer currently emits one DMX universe; patch model already supports more.
            profile = PROFILES[p.profile]
            fixture_intent = self.scene_engine.resolve(effective, p.roles)
            if self.recipe_engine is not None:
                fixture_intent = self.recipe_engine.resolve(fixture_intent, p.roles)
            if self.spatial_planner is not None and ("position.pan" in profile.capabilities or "position.tilt" in profile.capabilities):
                fixture_intent = self.spatial_planner.apply(fixture_intent, p, phase)
                if fixture_intent.target_pan is not None and fixture_intent.target_tilt is not None:
                    target=(fixture_intent.target_pan,fixture_intent.target_tilt)
                    prev=self._smooth_targets.get(p.name,target)
                    # Smooth the *target* itself as well as motion amplitude. This prevents
                    # recipe/section transitions (break -> drop, fan -> cross) from creating
                    # an instantaneous mechanical jump.
                    import math
                    a_target=1.0-math.exp(-dt/1.15)
                    sm=(prev[0]+a_target*(target[0]-prev[0]), prev[1]+a_target*(target[1]-prev[1]))
                    self._smooth_targets[p.name]=sm
                    fixture_intent=replace(fixture_intent,target_pan=sm[0],target_tilt=sm[1])
            # Fixed-intensity role and recipe rules must not bypass the master.
            fixture_intent = replace(fixture_intent, intensity=fixture_intent.intensity * master)
            self.last_fixture_intents[p.name] = fixture_intent
            values = list(profile.render(fixture_intent, now, phase, p))
            # A generic fog channel may have a nonzero active minimum.
            # Use its declared safe value, not that active range, in normal shows.
            for channel in getattr(profile, "mapping", ()):
                if str(channel.kind).lower() in {"haze", "fan"} and 1 <= channel.number <= len(values):
                    values[channel.number - 1] = channel.safe_value
            if len(values) != profile.channels:
                raise RuntimeError(f"Profil {p.profile} lieferte {len(values)} statt {profile.channels} Kanäle")
            start = p.address - 1
            for i, value in enumerate(values):
                dmx[start + i] = max(0, min(255, int(value)))
        return dmx
