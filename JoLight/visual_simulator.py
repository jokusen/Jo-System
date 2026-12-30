"""JoLight Virtual Venue playback: bundled synthetic scenarios, detached setups."""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from .brain import LightingBrain
from .offline_frames import OfflineFrameRenderer
from .recipes import RecipeEngine, RecipeLibrary
from .simulator import SCENARIOS, _audio_for, spatial_snapshot
from .setup_model import select_virtual_setup
from .venue3d import Venue3DRenderer

PATTERNS = ("Auto", "static", "slow_fan", "fan_out", "cross", "cross_sweep",
            "orbit_slow", "dancefloor_center", "room_wash", "stage")
FPS = 30
# Per-frame fixture dictionaries are retained for deterministic seeking.
MAX_TIMELINE_FIXTURE_FRAMES = 200_000


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in rgb)


def _seconds(value):
    if type(value) not in (int, float) or not 0 <= value <= 1e9 or not math.isfinite(value):
        raise ValueError("invalid playback time")
    return float(value)


class VisualTimeline:
    """Precompute the chronological virtual render; seek never reruns a stateful brain."""

    def __init__(self, scenario_name: str, pattern="Auto", *, setup=None):
        scenario = next((s for s in SCENARIOS if s.name == scenario_name), None)
        if scenario is None or pattern not in PATTERNS:
            raise ValueError("unknown scenario or pattern")
        self.scenario = scenario
        self.pattern = pattern
        self.duration = scenario.duration
        self.frame_count = int(scenario.duration * FPS)
        self._cursor = 0.0
        self.playing = False
        self.speed = 1.0
        patch, self.room, self.setup_scope, self.fixture_counts = select_virtual_setup(setup)
        if any(p.name not in self.room.fixtures for p in patch):
            raise ValueError("visual timeline requires a room pose for every displayed fixture")
        if self.frame_count * len(patch) > MAX_TIMELINE_FIXTURE_FRAMES:
            raise ValueError("virtual timeline exceeds the precomputed fixture-frame budget")
        # Explicit public profiles and recipes only, no learned overlay.
        root = Path(__file__).parent / "examples" / "recipe_reference"
        recipes = RecipeEngine(RecipeLibrary.from_root(root, include_overlay=False))
        engine = OfflineFrameRenderer(patch, room=self.room, recipes=recipes)
        engine.fps = FPS
        with TemporaryDirectory() as temp:
            brain = LightingBrain(str(Path(temp) / "preferences.json"))
            brain.set_mode(scenario.mode)
            frames = []
            for index in range(self.frame_count):
                t = index / FPS
                feat = _audio_for(scenario, t, FPS)
                intent = brain.update(feat, now=t)
                if pattern != "Auto":
                    intent = replace(intent, position=pattern)
                frame = engine.render_frame(intent, t)
                snaps = spatial_snapshot(self.room, patch, frame)
                for item in snaps:
                    fi = engine.last_fixture_intents[item["name"]]
                    pose = self.room.fixtures[item["name"]]
                    # The target is decoded from the virtual frame. Color and
                    # intensity are semantic requests, not measured output.
                    p = next(p for p in patch if p.name == item["name"])
                    item.update(kind=pose.kind, rgb=fi.secondary if p.side == "right" else fi.primary,
                                intensity=fi.intensity, recipe=fi.recipe)
                frames.append({"time": t, "mode": intent.mode, "section": feat.section,
                               "bpm": feat.bpm, "energy": feat.energy,
                               "recipes": sorted({x["recipe"] for x in snaps if x["recipe"]}),
                               "fixtures": snaps, "hardware_verified": False,
                               "setup_scope":self.setup_scope})
        self._frames = tuple(frames)

    @property
    def speed(self):
        return self._speed

    @speed.setter
    def speed(self, value):
        if type(value) not in (int, float) or value not in (.5, 1, 2, 4):
            raise ValueError("unsupported playback speed")
        self._speed = float(value)

    @property
    def index(self):
        return min(self.frame_count - 1, int(self._cursor * FPS + 1e-8))

    def current(self):
        return deepcopy(self._frames[self.index])

    def restart(self):
        self._cursor = 0.0

    def seek(self, seconds):
        self._cursor = min(_seconds(seconds), (self.frame_count - 1) / FPS)

    def advance(self, elapsed):
        elapsed = _seconds(elapsed)
        if self.playing:
            self._cursor = (self._cursor + elapsed * self.speed) % self.duration

    def trails(self):
        """Actual previous model samples; no trail persists across a seek/loop."""
        result = {}
        index = self.index
        for frame in self._frames[max(0, index - 44):index + 1]:
            for item in frame["fixtures"]:
                if item["target"] is not None:
                    result.setdefault(item["name"], []).append(tuple(item["target"]))
        return result


def draw_2d(c, room, snaps, trails):
    c.delete("all")
    w = max(20, c.winfo_width())
    h = max(20, c.winfo_height())
    pad = min(42, w / 4, h / 4)
    scale = min((w - 2 * pad) / room.width, (h - 2 * pad) / room.depth)
    ox, oy = (w - room.width * scale) / 2, (h - room.depth * scale) / 2

    def p(x, y):
        return ox + x * scale, oy + y * scale

    c.create_rectangle(*p(0, 0), *p(room.width, room.depth), outline="#777", width=2, fill="#171717")
    for zone in room.zones.values():
        a = p(zone.x, zone.y)
        b = p(zone.x + zone.width, zone.y + zone.depth)
        stipple = "gray25" if zone.name == "dancefloor" else "gray12"
        c.create_rectangle(*a, *b, outline="#555", fill="#252525", stipple=stipple)
        c.create_text((a[0] + b[0]) / 2, a[1] + 14, text=zone.label, fill="#aaa")
    for trail in trails.values():
        if len(trail) > 1:
            c.create_line(*(v for t in trail for v in p(t[0], t[1])), fill="#555", width=1, smooth=True)
    for s in snaps:
        fx, fy = p(*s["fixture"][:2])
        col = _hex(s["rgb"])
        if s["target"] and s["intensity"] > .005:
            end = s.get("beam_hit_point") if s["beam_blocked"] and s.get("beam_hit_point") else s["target"]
            tx, ty = p(*end[:2])
            c.create_line(fx, fy, tx, ty, fill=col, width=3 if s["kind"] == "moving_spot" else 5)
            if s["beam_blocked"]:
                c.create_line(tx-7, ty-7, tx+7, ty+7, fill="#ff5b5b", width=2)
                c.create_line(tx-7, ty+7, tx+7, ty-7, fill="#ff5b5b", width=2)
                c.create_text(tx+10, ty-10, text=f"Treffer: {s.get('beam_hit_object', 'Objekt')}",
                              fill="#ff9b9b", anchor="w")
            else:
                r = max(4, s["beam_radius_m"] * scale)
                c.create_oval(tx-r, ty-r, tx+r, ty+r, outline=col, width=2)
        c.create_rectangle(fx-6, fy-6, fx+6, fy+6, fill=col, outline="white")
        c.create_text(fx, fy-14, text=s["name"], fill="#ddd")
    c.create_text(12, 12, anchor="nw", text="Draufsicht • Modellziele + 1,5-s-Trail", fill="#ddd")


def open_window(parent=None, *, setup=None):
    import tkinter as tk
    from tkinter import ttk, messagebox

    # Freeze the detached source once; a rebuild cannot drift to a live setup.
    setup = deepcopy(setup)
    playback = VisualTimeline(SCENARIOS[2].name,setup=setup)
    root = tk.Tk() if parent is None else tk.Toplevel(parent)
    root.timeline = playback
    root.title("JoLight – Virtuelle Lichtshow (Offline)")
    root.geometry("1180x760")
    root.minsize(720, 480)
    top = ttk.Frame(root, padding=8)
    top.pack(fill="x")
    sc_var = tk.StringVar(value=playback.scenario.name)
    scenario = ttk.Combobox(top, textvariable=sc_var, state="readonly",
                            values=[s.name for s in SCENARIOS], width=26)
    scenario.pack(side="left")
    play = ttk.Button(top, text="Weiter")
    play.pack(side="left", padx=5)
    restart = ttk.Button(top, text="Neu starten")
    restart.pack(side="left")
    speed_var = tk.StringVar(value="1×")
    speed = ttk.Combobox(top, textvariable=speed_var, state="readonly",
                         values=("0.5×", "1×", "2×", "4×"), width=5)
    speed.pack(side="left", padx=5)
    pattern_var = tk.StringVar(value="Auto")
    pattern = ttk.Combobox(top, textvariable=pattern_var, state="readonly",
                           values=PATTERNS, width=18)
    pattern.pack(side="left")
    show_beams = tk.BooleanVar(value=True)
    ttk.Checkbutton(top, text="3D Beams", variable=show_beams).pack(side="left", padx=5)

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True, padx=8)
    c2 = tk.Canvas(notebook, bg="#111", highlightthickness=0)
    c3 = tk.Canvas(notebook, bg="#0d0d12", highlightthickness=0)
    notebook.add(c2, text="2D")
    notebook.add(c3, text="3D")
    view = Venue3DRenderer(c3, playback.room)
    ttk.Button(top, text="Kamera Reset", command=view.reset_camera).pack(side="left", padx=5)
    bottom = ttk.Frame(root, padding=8)
    bottom.pack(fill="x")
    slider_var = tk.DoubleVar(value=0.0)
    slider = ttk.Scale(bottom, from_=0, to=playback.duration, variable=slider_var)
    slider.pack(fill="x")
    status = ttk.Label(bottom, text="")
    status.pack(anchor="w")
    scope = "Sitzungs-/Aufbaukopie" if playback.setup_scope=="local_copy" else "Fiktiver Referenzaufbau"
    ttk.Label(bottom,text=f"{scope} · {playback.fixture_counts['lights']} Leuchten, "
              f"{playback.fixture_counts['manual_excluded']} manuell ausgeschlossen · "
              "künstliche Musikmerkmale, keine Audio- oder Geräteausgabe").pack(anchor="w")
    last = time.monotonic()
    updating_slider = False

    def draw():
        nonlocal updating_slider
        frame = playback.current()
        updating_slider = True
        try:
            slider_var.set(frame["time"])
        finally:
            updating_slider = False
        text = (f'{playback.scenario.name} | {frame["time"]:.1f}/{playback.duration:.0f} s | '
                f'{frame["section"]} | {frame["bpm"]:.0f} BPM | '
                f'Energy {frame["energy"]*100:.0f}% | ' + (" / ".join(frame["recipes"]) or "kein Rezept"))
        status.configure(text=text)
        draw_2d(c2, playback.room, frame["fixtures"], playback.trails())
        view.show_beams = show_beams.get()
        view.draw(frame["fixtures"], text)

    def toggle():
        nonlocal last
        playback.playing = not playback.playing
        last = time.monotonic()
        play.configure(text="Pause" if playback.playing else "Weiter")

    def seek(value):
        nonlocal last
        if not updating_slider:
            playback.seek(float(value))
            last = time.monotonic()

    def rebuild(_event=None):
        nonlocal playback, last
        try:
            candidate = VisualTimeline(sc_var.get(), pattern_var.get(),setup=setup)
        except (ValueError,RuntimeError) as exc:
            sc_var.set(playback.scenario.name); pattern_var.set(playback.pattern)
            messagebox.showerror("Virtuelle Lichtshow",str(exc),parent=root)
            return
        candidate.playing = playback.playing
        candidate.speed = playback.speed
        playback = candidate
        root.timeline = playback
        view.set_room(playback.room)
        slider.configure(to=playback.duration)
        last = time.monotonic()

    def reset():
        nonlocal last
        playback.restart()
        last = time.monotonic()

    timer = None

    def tick():
        nonlocal last,timer
        now = time.monotonic()
        playback.advance(max(0.0, now - last))
        last = now
        draw()
        timer=root.after(33, tick)

    play.configure(command=toggle)
    restart.configure(command=reset)
    slider.configure(command=seek)
    scenario.bind("<<ComboboxSelected>>", rebuild)
    pattern.bind("<<ComboboxSelected>>", rebuild)
    speed.bind("<<ComboboxSelected>>", lambda _: setattr(playback, "speed", float(speed_var.get().rstrip("×"))))
    def cancel_timer(event):
        nonlocal timer
        if event.widget is root and timer is not None:
            try: root.after_cancel(timer)
            except tk.TclError: pass
            timer=None

    root.bind("<Destroy>",cancel_timer,add="+")
    timer=root.after_idle(tick)
    if parent is None:
        root.mainloop()
    return root


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup-copy",type=Path,help="Explicit detached patch/room JSON copy")
    args=parser.parse_args(argv)
    try:
        from tkinter import TclError
    except ImportError:
        parser.exit(2,"Tk unavailable\n")
    try:
        from .music_lab_wav import load_setup_copy
        setup=load_setup_copy(args.setup_copy) if args.setup_copy is not None else None
        open_window(setup=setup)
    except (OSError,ValueError,RuntimeError,RecursionError,TclError):
        parser.exit(2,"Local virtual setup or display unavailable\n")


if __name__ == "__main__":
    main()
