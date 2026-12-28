from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
import statistics
from typing import Iterable

from .brain import LightingBrain, _load_teacher_tuning
from .offline_frames import OfflineFrameRenderer, decode_fixture_state
from .fixtures import FixturePatch, PROFILES, SpotOne11, WashQ14, CrownFX22, SuperflyXS5, Hz200
from .models import AudioFeatures
from .teacher import TeacherLibrary
from .spatial import RoomModel, Zone, FixturePose, target_point, spatial_metrics
from .collision import first_beam_hit
from .recipes import RecipeEngine
from pathlib import Path
from tempfile import TemporaryDirectory


@dataclass(frozen=True)
class Section:
    name: str
    start: float
    end: float
    energy: float
    bass: float
    mid: float
    high: float


@dataclass(frozen=True)
class Scenario:
    name: str
    mode: str
    bpm: float
    duration: float
    description: str
    sections: tuple[Section, ...]


SCENARIOS = [
    Scenario("Dinner 90 BPM", "Dinner", 90, 40,
             "Ruhiger Dinner-Verlauf mit Intro, gleichmäßigem Hauptteil und kurzem ruhigen Ausklang.",
             (Section("intro",0,8,.22,.22,.30,.18), Section("verse",8,32,.32,.28,.34,.22),
              Section("outro",32,40,.22,.20,.28,.18))),
    Scenario("Rock Songform 120 BPM", "Rock", 120, 48,
             "Intro → Verse → Chorus → Break → Chorus/Drop → Outro.",
             (Section("intro",0,8,.40,.42,.60,.30), Section("verse",8,20,.62,.50,.76,.36),
              Section("chorus",20,30,.82,.64,.86,.48), Section("break",30,36,.24,.18,.34,.24),
              Section("drop",36,44,.92,.72,.90,.56), Section("outro",44,48,.54,.44,.66,.32))),
    Scenario("Party / EDM 128 BPM", "Party", 128, 48,
             "Intro → Groove → Build → Drop → Break → zweiter Drop.",
             (Section("intro",0,8,.42,.50,.38,.48), Section("verse",8,18,.68,.76,.45,.62),
              Section("build",18,28,.76,.72,.50,.70), Section("drop",28,36,.94,.92,.54,.78),
              Section("break",36,42,.20,.12,.24,.20), Section("drop",42,48,.96,.94,.55,.82))),
    Scenario("Break + Drop Stress", "Party", 128, 36,
             "Technischer Kontrasttest: stabil → langer Break → harter Drop.",
             (Section("verse",0,16,.72,.78,.45,.62), Section("break",16,24,.18,.10,.22,.18),
              Section("drop",24,36,.94,.90,.52,.76))),
]


def _section_at(s: Scenario, t: float) -> Section:
    return next((x for x in s.sections if x.start <= t < x.end), s.sections[-1])


def _audio_for(s: Scenario, t: float, fps: float) -> AudioFeatures:
    sec = _section_at(s, t)
    # The simulator samples an integer frame grid. A beat is the transition
    # to the next beat index, not a floating-point phase-window comparison.
    frame_index = round(t * fps)
    beat_index = math.floor(frame_index * s.bpm / (60.0 * fps))
    previous_index = math.floor((frame_index - 1) * s.bpm / (60.0 * fps))
    beat = frame_index == 0 or beat_index > previous_index
    energy, bass, mid, high = sec.energy, sec.bass, sec.mid, sec.high
    if sec.name == "build":
        progress = max(0.0, min(1.0, (t-sec.start)/max(.001,sec.end-sec.start)))
        energy = min(1.0, energy - .10 + .20*progress)
        high = min(1.0, high - .05 + .10*progress)
    wobble = .025 * math.sin(t * .73) + .015 * math.sin(t * 1.91)
    energy = max(0.0, min(1.0, energy + wobble))
    return AudioFeatures(timestamp=t, rms=energy*.65, peak=min(1.0, energy+.12),
                         energy=energy, bass=bass, mid=mid, high=high,
                         spectral_flux=.5 if beat else .08, beat=beat, bpm=s.bpm,
                         beat_confidence=.95, section=sec.name, structure_confidence=1.0,
                         bar_index=beat_index//4, beat_in_bar=beat_index%4)


def _state_from_frame(p: FixturePatch, frame: bytes | bytearray) -> dict:
    # Backward-compatible wrapper; spatial.py owns the DMX -> semantic decode in v0.6.
    return decode_fixture_state(p, frame)


def _changes(values: Iterable) -> int:
    values=list(values)
    return sum(1 for a,b in zip(values, values[1:]) if a != b)


def _range_score(value: float, lo: float, hi: float, margin: float | None=None) -> float:
    if lo <= value <= hi: return 1.0
    margin = margin if margin is not None else max(.01, (hi-lo)*.8)
    dist = lo-value if value < lo else value-hi
    return max(0.0, 1.0 - dist/max(.001,margin))


def _teacher_score(scenario: Scenario, fixture_metrics: list[dict], show_metrics: dict,
                   teacher: TeacherLibrary) -> tuple[float,list[dict]]:
    p=teacher.profile(scenario.mode).data
    items=[]
    def metric(name: str, value: float, score: float, target: str):
        items.append({"name":name,"value":value,"score":max(0.0,min(1.0,score)),"target":target})
    movers=[m for m in fixture_metrics if "motion_max_per_frame" in m]
    motion=max((m["motion_max_per_frame"] for m in movers),default=0)
    limit=float(p.get("motion_max_per_frame",.02))
    metric("Bewegungsruhe",motion,1.0 if motion<=limit else max(0,1-(motion-limit)/limit),f"≤ {limit:.3f}/Frame")
    spatial_movers=[m for m in fixture_metrics if "target_zone_hit_pct" in m]
    if spatial_movers:
        hit=min(m["target_zone_hit_pct"] for m in spatial_movers)
        hitmin=float(p.get("target_zone_hit_min_pct",70.0))
        metric("Zielzone getroffen",hit,1.0 if hit>=hitmin else max(0.0,hit/max(1.0,hitmin)),f"≥ {hitmin:.0f}%")
        escape=max(m.get("room_escape_pct",0.0) for m in spatial_movers)
        metric("Beam bleibt im Raum",escape,1.0 if escape<=1.0 else max(0.0,1.0-(escape-1.0)/20.0),"≤ 1% außerhalb")
        speed=max(m.get("target_speed_max_m_s",0.0) for m in spatial_movers)
        speedmax=float(p.get("target_speed_max_m_s",5.0))
        metric("räumliche Zielgeschwindigkeit",speed,1.0 if speed<=speedmax else max(0.0,1.0-(speed-speedmax)/max(0.1,speedmax)),f"≤ {speedmax:.1f} m/s")
        accel=max(m.get("target_accel_max_m_s2",0.0) for m in spatial_movers)
        accelmax=float(p.get("target_accel_max_m_s2",16.0))
        metric("räumliche Beschleunigung",accel,1.0 if accel<=accelmax else max(0.0,1.0-(accel-accelmax)/max(0.1,accelmax)),f"≤ {accelmax:.1f} m/s²")
        blocked=max(m.get("beam_blocked_pct",0.0) for m in spatial_movers)
        blockmax=float(p.get("beam_blocked_max_pct",5.0))
        metric("Beam-Hindernisse",blocked,1.0 if blocked<=blockmax else max(0.0,1.0-(blocked-blockmax)/30.0),f"≤ {blockmax:.0f}% blockiert")
    strobe=max((m["strobe_duty_pct"] for m in fixture_metrics),default=0)
    stmax=float(p.get("strobe_duty_max_pct",8))
    metric("Strobe-Dosierung",strobe,1.0 if strobe<=stmax else max(0,1-(strobe-stmax)/max(1,stmax+1)),f"≤ {stmax:.1f}%")
    cmin,cmax=[float(x) for x in p.get("color_changes_per_min",[0,20])]
    color=float(show_metrics.get("look_changes_per_min",0))
    metric("Look-Wechselrate",color,_range_score(color,cmin,cmax,max(1,cmax-cmin)),f"{cmin:.1f}–{cmax:.1f}/min")
    mlo,mhi=[float(x) for x in p.get("movement_mean_range",[0,1])]
    mm=float(show_metrics.get("movement_mean",0))
    metric("mittlere Bewegung",mm,_range_score(mm,mlo,mhi,.25),f"{mlo:.2f}–{mhi:.2f}")
    ilo,ihi=[float(x) for x in p.get("intensity_mean_range",[0,1])]
    im=float(show_metrics.get("intensity_mean",0))
    metric("mittlere Intensität",im,_range_score(im,ilo,ihi,.25),f"{ilo:.2f}–{ihi:.2f}")
    amax=float(p.get("accent_duty_max_pct",20))
    ad=float(show_metrics.get("accent_duty_pct",0))
    metric("Akzent-Dosierung",ad,1.0 if ad<=amax else max(0,1-(ad-amax)/max(1,amax)),f"≤ {amax:.1f}%")
    for c in show_metrics.get("section_contrasts", []):
        ratio=c["break_intensity"]/max(.01,c["pre_intensity"])
        metric("Break schafft Ruhe",ratio,1.0 if ratio<=.72 else max(0,1-(ratio-.72)/.40),"Break ≤72% des vorherigen Levels")
        items[-1]["break_section_index"] = c["break_index"]
        if c["drop_index"] is not None:
            dr=c["drop_intensity"]/max(.01,c["break_intensity"])
            metric("Drop schafft Kontrast",dr,1.0 if dr>=1.55 else max(0,dr/1.55),"Drop ≥1.55× Break")
            items[-1]["break_section_index"] = c["break_index"]
    unsafe=sum(m.get("unsafe_channel_hits",0) for m in fixture_metrics)
    metric("Sicherheitskanäle",float(unsafe),1.0 if unsafe==0 else 0.0,"0 Hits")
    weights={"Sicherheitskanäle":2.0,"Bewegungsruhe":1.5,"Strobe-Dosierung":1.5,"Look-Wechselrate":1.2,
             "Break schafft Ruhe":1.2,"Drop schafft Kontrast":1.2,"Zielzone getroffen":1.25,
             "Beam bleibt im Raum":1.5,"räumliche Zielgeschwindigkeit":1.15,"räumliche Beschleunigung":1.20,"Beam-Hindernisse":1.35}
    total=sum(x["score"]*weights.get(x["name"],1.0) for x in items)
    denom=sum(weights.get(x["name"],1.0) for x in items)
    return round(100*total/max(.001,denom),1),items


def spatial_snapshot(room, patches, frame):
    """Geometry-only snapshot; no private vision cache or photometric calibration."""
    out = []
    for p in patches:
        pose = room.fixtures.get(p.name)
        if pose is None:
            continue
        state = decode_fixture_state(p, frame)
        target = target_point(room, p, state)
        hit = first_beam_hit(room, (pose.x, pose.y, pose.z), target) if target else None
        out.append({"name": p.name, "profile": p.profile, "roles": list(p.roles),
                    "fixture": [pose.x, pose.y, pose.z], "target": list(target) if target else None,
                    "beam_blocked": bool(hit), "beam_hit_object": hit.object_name if hit else None,
                    "beam_hit_point": list(hit.point) if hit else None,
                    "target_zone": pose.target_zone, "beam_radius_m": pose.beam_radius_m})
    return out


def example_setup():
    """Entirely fictional geometry, unrelated to an installed fixture patch."""
    patch = [FixturePatch("Virtual spot", "spotone_11", 101, side="left"),
             FixturePatch("Virtual wash", "washq_14", 301, side="right", roles=("raumlicht",))]
    zone = Zone("room", "Virtual room", 0, 0, 8, 6)
    room = RoomModel("Example", 8, 6, 3, {"room": zone},
                     {p.name: FixturePose(p.name, "moving_spot" if p.profile == "spotone_11" else "moving_wash",
                                         2 if p.side == "left" else 6, 1, 2.5, "room")
                      for p in patch})
    return patch, room


def validate_teacher_tuning(tuning: dict) -> dict:
    """Detached, complete tuning document; never silently fall back to defaults."""
    defaults = _load_teacher_tuning(None)
    if not isinstance(tuning, dict) or set(tuning) != set(defaults):
        raise ValueError("complete teacher modes required")
    limits = {"activity_scale": (.65, 1.35), "accent_seconds": (0., .2),
              "strobe_scale": (0., 1.)}
    result = {}
    for mode, fields in defaults.items():
        values = tuning[mode]
        if not isinstance(values, dict) or set(values) != set(fields):
            raise ValueError("complete teacher fields required")
        result[mode] = {}
        for field, value in values.items():
            lo, hi = limits[field]
            if type(value) not in (int, float) or not lo <= value <= hi:
                raise ValueError("teacher tuning outside supported range")
            result[mode][field] = float(value)
    return result


def run_simulation(patch: list[FixturePatch], room: RoomModel, fps: float = 30.0,
                   scenarios: Iterable[Scenario] | None = None,
                   recipes: RecipeEngine | None = None,
                   tuning: dict | None = None) -> dict:
    patch = [p for p in patch if p.enabled]
    # A generic raw-channel profile has no semantic decoder. Do not assign
    # a favorable score to missing measurements or overwritten built-in keys.
    decoder_profiles = {cls.key: cls for cls in (SpotOne11, WashQ14, CrownFX22, SuperflyXS5, Hz200)}
    if any(p.profile not in decoder_profiles or type(PROFILES.get(p.profile)) is not decoder_profiles[p.profile]
           for p in patch):
        raise ValueError("scenario scoring requires a supported built-in decoder")
    light_patches = [p for p in patch if p.profile != "hz200_2"]
    if not light_patches:
        raise ValueError("scenario scoring needs at least one light fixture")
    selected = tuple(scenarios) if scenarios is not None else SCENARIOS
    if not patch or not selected or not math.isfinite(fps) or not 1 <= fps <= 60:
        raise ValueError("nonempty patch/scenarios and fps from 1 to 60 required")
    if any(not math.isfinite(s.duration) or not 1 <= s.duration <= 300 or
           not math.isfinite(s.bpm) or not 0 < s.bpm <= 60 * fps or not s.sections for s in selected):
        raise ValueError("invalid scenario duration, BPM or sections")
    for scenario in selected:
        end = 0.0
        for sec in scenario.sections:
            if not math.isfinite(sec.start) or not math.isfinite(sec.end) or sec.start != end or sec.end <= sec.start:
                raise ValueError("scenario sections must form a contiguous chronological sequence")
            end = sec.end
        if end != scenario.duration:
            raise ValueError("scenario sections must cover the declared duration")
    if tuning is not None:
        tuning = validate_teacher_tuning(tuning)
    teacher = TeacherLibrary()
    results=[]
    for scenario in selected:
        # The brain loads its preference files in the constructor. An empty
        # temporary directory keeps the example independent of personal data.
        with TemporaryDirectory() as temp:
            brain = LightingBrain(str(Path(temp) / "preferences.json"))
        if tuning is not None:
            brain.tuning = {mode: dict(values) for mode, values in tuning.items()}
        brain.set_mode(scenario.mode)
        engine = OfflineFrameRenderer(patch, room=room, recipes=recipes)
        engine.fps = fps
        histories={p.name:[] for p in patch}; resolved={p.name:[] for p in light_patches}; recipe_histories={p.name:[] for p in patch}; intents=[]; features=[]; snapshots=[]
        snapshot_times={round((sec.start+sec.end)/2.0,2):sec.name for sec in scenario.sections}
        frames=int(scenario.duration*fps)
        for i in range(frames):
            t=i/fps; feat=_audio_for(scenario,t,fps); intent=brain.update(feat, now=t)
            frame=engine.render_frame(intent,t); intents.append(intent); features.append(feat)
            for p in patch:
                histories[p.name].append(_state_from_frame(p,frame))
                fi=engine.last_fixture_intents.get(p.name)
                recipe_histories[p.name].append(fi.recipe if fi is not None else "")
                if p.name in resolved:
                    resolved[p.name].append(fi)
            for stime,sname in snapshot_times.items():
                if abs(t-stime) <= (0.5/fps):
                    snapshots.append({"time":round(t,2),"section":sname,"fixtures":spatial_snapshot(room,patch,frame)})

        fixture_metrics=[]
        for p in patch:
            h=histories[p.name]; m={"name":p.name,"profile":p.profile,"roles":list(p.roles)}
            m.update(spatial_metrics(room,p,h,fps))
            rh=recipe_histories[p.name]
            m["recipes_used"] = list(dict.fromkeys(x for x in rh if x))
            m["recipe_changes_per_min"] = (_changes(rh)/scenario.duration*60) if rh else 0.0
            if "pan" in h[0]:
                pan=[x["pan"] for x in h]; tilt=[x["tilt"] for x in h]
                deltas=[math.hypot(b-a,d-c) for a,b,c,d in zip(pan,pan[1:],tilt,tilt[1:])]
                m["motion_mean_per_frame"]=statistics.fmean(deltas) if deltas else 0
                m["motion_max_per_frame"]=max(deltas) if deltas else 0
                m["pan_range"]=[min(pan),max(pan)]; m["tilt_range"]=[min(tilt),max(tilt)]
            st=[1 if x.get("strobe",0)>0 else 0 for x in h]
            m["strobe_duty_pct"]=100*sum(st)/len(st)
            if "color" in h[0]: m["color_changes_per_min"]=_changes(x["color"] for x in h)/scenario.duration*60
            if "rgb" in h[0]:
                key="color_key" if "color_key" in h[0] else "rgb"
                m["color_changes_per_min"]=_changes(x[key] for x in h)/scenario.duration*60
            if "dimmer" in h[0]: m["dimmer_mean"]=statistics.fmean(x["dimmer"] for x in h)
            if "haze" in h[0]: m["haze_mean"]=statistics.fmean(x["haze"] for x in h)
            m["unsafe_channel_hits"]=sum(1 for x in h if x.get("reset",0) or x.get("auto",0) or x.get("sound",0))
            fixture_metrics.append(m)

        look_keys=[(x.primary,x.secondary,x.position) for x in intents]
        intent_metrics={
            "look_changes_per_min": _changes(look_keys)/scenario.duration*60,
            "movement_mean": statistics.fmean(x.movement for x in intents),
            "intensity_mean": statistics.fmean(x.intensity for x in intents),
            "accent_duty_pct": 100*sum(1 for x in intents if x.accent>.5)/len(intents),
            "strobe_request_duty_pct": 100*sum(1 for x in intents if x.strobe>.04)/len(intents),
        }
        section_means={}
        for sec in {f.section for f in features}:
            idx=[i for i,f in enumerate(features) if f.section==sec]
            if idx:
                section_means[sec]={"intensity":statistics.fmean(intents[i].intensity for i in idx),
                                    "movement":statistics.fmean(intents[i].movement for i in idx)}
        # Keep the global brain intent metrics as diagnostics. For scoring,
        # use the per-light role, recipe and master-resolved semantic histories.
        resolved_rows = tuple(resolved.values())
        flat = [item for history in resolved_rows for item in history]
        show_metrics = {
            "look_changes_per_min": statistics.fmean(
                _changes((x.primary, x.secondary, x.position) for x in history)
                for history in resolved_rows) / scenario.duration * 60,
            "movement_mean": statistics.fmean(x.movement for x in flat),
            "intensity_mean": statistics.fmean(x.intensity for x in flat),
            "accent_duty_pct": 100 * sum(x.accent > .5 for x in flat) / len(flat),
            "strobe_request_duty_pct": 100 * sum(x.strobe > .04 for x in flat) / len(flat),
        }
        # Sections are chronological instances, not grouped by label.
        resolved_section_instances = []
        for index, sec in enumerate(scenario.sections):
            indices = [i for i, feature in enumerate(features) if sec.start <= feature.timestamp < sec.end]
            samples = [history[i] for history in resolved_rows for i in indices]
            if samples:
                resolved_section_instances.append({
                    "index": index, "name": sec.name, "start": sec.start, "end": sec.end,
                    "intensity": statistics.fmean(x.intensity for x in samples),
                    "movement": statistics.fmean(x.movement for x in samples),
                })
        by_index = {sec["index"]: sec for sec in resolved_section_instances}
        contrasts = []
        for index, sec in by_index.items():
            previous, following = by_index.get(index - 1), by_index.get(index + 1)
            if sec["name"] != "break" or previous is None:
                continue
            drop = following if following is not None and following["name"] == "drop" else None
            contrasts.append({
                "pre_index": previous["index"], "pre_section": previous["name"],
                "break_index": index, "drop_index": drop["index"] if drop else None,
                "pre_intensity": previous["intensity"], "break_intensity": sec["intensity"],
                "drop_intensity": drop["intensity"] if drop else None, "break_movement": sec["movement"],
                "drop_movement": drop["movement"] if drop else None,
            })
        show_metrics["section_contrasts"] = contrasts

        checks=[]
        def check(name, ok, detail): checks.append({"name":name,"ok":bool(ok),"detail":detail})
        check("Keine Reset/Auto/Sound-Kanäle", all(m["unsafe_channel_hits"]==0 for m in fixture_metrics),
              "Die im Decoder erfassten Reset/Auto/Sound-Kanäle bleiben 0; keine Hardware-Sicherheitsprüfung.")
        if scenario.mode=="Dinner": check("Dinner ohne Strobe", all(m["strobe_duty_pct"]==0 for m in fixture_metrics), "Strobe-Anteil = 0 %.")
        movers=[m for m in fixture_metrics if "motion_max_per_frame" in m]
        teacher_motion=float(teacher.profile(scenario.mode).data.get("motion_max_per_frame",.02))
        check("Bewegung innerhalb Teacher-Grenze", all(m["motion_max_per_frame"] <= teacher_motion*1.08 for m in movers),
              f"Teacher-Grenze: ca. {teacher_motion*100:.2f}% des normierten Pan/Tilt-Bereichs pro Frame.")
        stmax=float(teacher.profile(scenario.mode).data.get("strobe_duty_max_pct",8))
        check("Strobe innerhalb Teacher-Grenze", all(m["strobe_duty_pct"] <= stmax+0.25 for m in fixture_metrics),
              f"Teacher-Ziel: höchstens {stmax:.1f}% der Zeit.")
        hz=next((m for m in fixture_metrics if m["profile"]=="hz200_2"),None)
        check("Hazer aus", hz is None or hz.get("haze_mean",0)==0, "Virtuelle Vorschau fordert keinen Nebel an.")
        sm=[m for m in fixture_metrics if "target_zone_hit_pct" in m]
        target_min=float(teacher.profile(scenario.mode).data.get("target_zone_hit_min_pct",70.0))
        check("Räumliche Zielzone", all(m.get("target_zone_hit_pct",0)>=target_min for m in sm),
              f"Virtuelle Beam-Ziele sollen ihre konfigurierte Zone zu mindestens {target_min:.0f}% treffen.")
        check("Beam bleibt im virtuellen Raum", all(m.get("room_escape_pct",0)<=1.0 for m in sm),
              "Maximal 1% der simulierten Zielpunkte außerhalb des Raumgrundrisses.")
        blockmax=float(teacher.profile(scenario.mode).data.get("beam_blocked_max_pct",5.0))
        check("Beam frei von Hindernissen", all(m.get("beam_blocked_pct",0)<=blockmax for m in sm),
              f"Planungsziel: höchstens {blockmax:.0f}% der simulierten Beam-Ziele werden vorzeitig von Raumobjekten blockiert.")
        teacher_score,teacher_metrics=_teacher_score(scenario,fixture_metrics,show_metrics,teacher)
        check("Nicht vollständig dunkel", show_metrics["intensity_mean"] > 0,
              "Mindestens eine Leuchte muss im Szenario eine positive aufgelöste Intensität anfordern.")
        check("Gestalterischer Teacher-Score",teacher_score>=78.0,f"{teacher_score:.1f}/100, Ziel ≥78.")
        results.append({"scenario":asdict(scenario),"frame_count":frames,"beat_events":sum(f.beat for f in features),"fixtures":fixture_metrics,"intent_metrics":intent_metrics,
                        "section_means":section_means,"show_metrics":show_metrics,
                        "resolved_section_instances":resolved_section_instances,"snapshots":snapshots,"teacher_score":teacher_score,
                        "teacher_metrics":teacher_metrics,"checks":checks})
    overall=all(c["ok"] for r in results for c in r["checks"])
    avg=round(statistics.fmean(r["teacher_score"] for r in results),1)
    return {"version":"offline-preview-v2","room":{"name":room.name,"width":room.width,"depth":room.depth,"height":room.height,"zones":[{"name":z.name,"label":z.label,"x":z.x,"y":z.y,"width":z.width,"depth":z.depth} for z in room.zones.values()]},"fps":fps,"overall_ok":overall,"teacher_average":avg,"teacher_sources":teacher.sources,"results":results}


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Run JoLight's actual offline scenario evaluation with fictitious fixtures.")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        print("Output already exists; choose a new file.", file=__import__("sys").stderr)
        return 1
    report = run_simulation(*example_setup())
    try:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    except OSError:
        return 1
    print(f"Offline simulation: {len(report['results'])} scenarios, score {report['teacher_average']:.1f}")
    return 0 if report["overall_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
