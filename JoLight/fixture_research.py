"""Pure fixture-research planning and analysis for offline use.

Raw plans include command/strobe probes and must never be treated as authorization
for physical output; this module has no output adapter or hardware I/O.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from statistics import median
from typing import Any, Iterable
import math
import time
import colorsys


RESEARCH_SCHEMA_VERSION = 1
MODE_QUICK = "quick"
MODE_FULL = "full"
MODE_FULL_INTERACTIONS = "full_interactions"
BEAM_MECHANICAL_SCAN = "mechanical_scan"
BEAM_AWAITING_VALIDATION = "awaiting_validation"
BEAM_VALIDATED = "validated"
BEAM_FULL_FRAME_FALLBACK = "full_frame_fallback"
FULL_FRAME_ROI = (0.0,0.0,1.0,1.0)
BEAM_MEASUREMENT_KINDS = frozenset({
    "color_wheel", "gobo", "strobe", "dimmer", "dimmer_strobe",
    "red", "green", "blue", "white", "uv", "color_macro", "color_speed",
})


@dataclass(frozen=True, slots=True)
class ResearchRange:
    start: int
    end: int
    label: str
    command: bool = False


@dataclass(frozen=True, slots=True)
class ResearchChannelHint:
    number: int
    name: str
    kind: str
    ranges: tuple[ResearchRange, ...] = ()
    dwell_s: float = 0.24
    dependencies: tuple[tuple[int, int], ...] = ()
    physical_output: bool = False


@dataclass(frozen=True, slots=True)
class ResearchStep:
    index: int
    channel: int
    value: int
    values: tuple[int, ...]
    phase: str
    label: str
    dwell_s: float


@dataclass(slots=True)
class ResearchPlan:
    profile: str
    channels: int
    mode: str
    steps: list[ResearchStep]
    created_at: float = field(default_factory=time.time)

    @property
    def estimated_seconds(self) -> float:
        return float(sum(step.dwell_s for step in self.steps))

    def snapshot(self, next_index: int = 0) -> dict[str, Any]:
        return {
            "version": RESEARCH_SCHEMA_VERSION,
            "profile": self.profile,
            "channels": self.channels,
            "mode": self.mode,
            "created_at": self.created_at,
            "step_count": len(self.steps),
            "estimated_seconds": round(self.estimated_seconds, 3),
            "next_index": max(0, min(len(self.steps), int(next_index))),
        }


@dataclass(slots=True)
class BeamResearchState:
    """Explicit state machine for selecting and validating one optical target."""
    phase: str = BEAM_MECHANICAL_SCAN
    target: list[float] | None = None
    source: str = ""
    score: float = 0.0
    roi: list[float] | None = None
    reason: str = "Target noch nicht unmittelbar validiert"
    validation_attempts: int = 0
    max_validation_attempts: int = 3

    @classmethod
    def with_hint(cls, hint: dict[str,Any] | None) -> "BeamResearchState":
        if not hint:return cls()
        return cls(target=[float(hint["pan"]),float(hint["tilt"])],source="stored_hint",
                   score=float(hint.get("score",0) or 0))

    @classmethod
    def from_snapshot(cls, value: dict[str,Any] | None) -> "BeamResearchState":
        data=dict(value or {}); target=data.get("target"); roi=data.get("roi")
        return cls(
            phase=str(data.get("phase") or BEAM_MECHANICAL_SCAN),
            target=[float(v) for v in target] if isinstance(target,(list,tuple)) and len(target)==2 else None,
            source=str(data.get("source") or ""),score=float(data.get("score",0) or 0),
            roi=[float(v) for v in roi] if isinstance(roi,(list,tuple)) and len(roi)==4 else None,
            reason=str(data.get("reason") or "Target noch nicht unmittelbar validiert"),
            validation_attempts=max(0,int(data.get("validation_attempts",0) or 0)),
            max_validation_attempts=max(1,int(data.get("max_validation_attempts",3) or 3)),
        )

    def snapshot(self) -> dict[str,Any]:
        return {"phase":self.phase,"target":self.target,"source":self.source,"score":self.score,
                "roi":self.roi,"reason":self.reason,"validation_attempts":self.validation_attempts,
                "max_validation_attempts":self.max_validation_attempts}

    def axis_scan_finished(self, pan: float, tilt: float, confidence: float) -> bool:
        self.target,self.source,fresh=resolve_research_beam_target(
            self.target,self.source,pan,tilt,confidence,
        )
        if fresh:self.score=float(confidence)
        self.phase=BEAM_AWAITING_VALIDATION if self.target else BEAM_FULL_FRAME_FALLBACK
        if not self.target:self.reason="Kein belastbares Beam-Target; Vollbild wird verwendet"
        return fresh

    @property
    def needs_validation(self) -> bool:
        return bool(self.phase==BEAM_AWAITING_VALIDATION and self.target
                    and self.validation_attempts<self.max_validation_attempts)

    def validate(self, metrics: dict[str,Any]) -> tuple[list[float] | None,str]:
        if not self.needs_validation:return self.roi,self.reason
        self.validation_attempts+=1
        roi,reason=beam_roi_from_metrics(metrics)
        self.reason=reason; self.roi=list(roi) if roi else None
        if roi:self.phase=BEAM_VALIDATED
        elif self.validation_attempts>=self.max_validation_attempts:
            self.phase=BEAM_FULL_FRAME_FALLBACK
        return self.roi,self.reason

    def require_fresh_validation(self) -> None:
        self.roi=None
        if not self.target:
            self.phase=BEAM_FULL_FRAME_FALLBACK
            self.reason="Kein Beam-Target; Vollbild wird verwendet"
        elif self.phase==BEAM_VALIDATED:
            self.validation_attempts=0; self.phase=BEAM_AWAITING_VALIDATION
            self.reason="Target wird nach Fortsetzung neu validiert"
        elif self.phase==BEAM_AWAITING_VALIDATION:
            self.reason="Ausstehende Target-Validierung wird fortgesetzt"


def research_validation_resume_indices(plan: ResearchPlan, next_index: int,
                                       has_target: bool) -> tuple[int,int | None]:
    """Select a safe baseline probe before resuming inside an optical scan."""
    index=max(0,min(len(plan.steps),int(next_index)))
    if not has_target or index>=len(plan.steps):return index,None
    current=plan.steps[index]
    if current.channel<5 or current.phase=="baseline":return index,None
    baselines=[item.index for item in plan.steps[:index+1]
               if item.channel==current.channel and item.phase=="baseline"]
    return (baselines[-1],index) if baselines else (index,None)


def research_completion_state(next_index: int, plan_steps: int, completed: bool) -> dict[str,Any]:
    """Describe the real scan position without turning a partial finish into 100 %."""
    total=max(0,int(plan_steps))
    actual=max(0,min(total,int(next_index)))
    complete=bool(completed and actual>=total)
    return {
        "next_index":total if complete else actual,
        "completed":complete,
        "completion_kind":"complete" if complete else "partial",
        "plan_steps":total,
    }


def _r(start: int, end: int, label: str, command: bool = False) -> ResearchRange:
    return ResearchRange(start, end, label, command)


# Manufacturer tables are priors, not conclusions. The camera observations in a
# research session decide whether the real fixture/firmware behaves accordingly.
BUILTIN_RESEARCH_HINTS: dict[str, tuple[ResearchChannelHint, ...]] = {
    "spotone_11": (
        ResearchChannelHint(1, "Pan", "pan", dwell_s=.28, dependencies=((3, 64), (8, 128))),
        ResearchChannelHint(2, "Pan Fine", "pan_fine", dependencies=((1, 127), (3, 127), (8, 128))),
        ResearchChannelHint(3, "Tilt", "tilt", dwell_s=.28, dependencies=((1, 127), (8, 128))),
        ResearchChannelHint(4, "Tilt Fine", "tilt_fine", dependencies=((1, 127), (3, 127), (8, 128))),
        ResearchChannelHint(5, "Farbrad", "color_wheel", dependencies=((8, 128),)),
        ResearchChannelHint(6, "Goborad", "gobo", dependencies=((8, 128),)),
        ResearchChannelHint(7, "Strobe", "strobe", dependencies=((8, 38),)),
        ResearchChannelHint(8, "Dimmer", "dimmer"),
        ResearchChannelHint(9, "Pan/Tilt-Geschwindigkeit", "movement_speed", dependencies=((8, 26),)),
        ResearchChannelHint(10, "Auto / Sound", "program", (
            _r(0, 59, "Manuell"), _r(60, 134, "Auto"), _r(135, 255, "Sound")), dwell_s=.32),
        ResearchChannelHint(11, "Reset", "reset", (
            _r(0, 249, "Keine Funktion"), _r(250, 255, "Reset", True)), dwell_s=.30),
    ),
    "washq_14": (
        ResearchChannelHint(1, "Pan", "pan", dwell_s=.28, dependencies=((3, 127), (6, 35), (7, 255), (8, 255), (9, 255), (10, 255))),
        ResearchChannelHint(2, "Pan Fine", "pan_fine", dependencies=((1, 127), (3, 127), (6, 35), (7, 255), (8, 255), (9, 255), (10, 255))),
        ResearchChannelHint(3, "Tilt", "tilt", dwell_s=.28, dependencies=((1, 127), (6, 35), (7, 255), (8, 255), (9, 255), (10, 255))),
        ResearchChannelHint(4, "Tilt Fine", "tilt_fine", dependencies=((1, 127), (3, 127), (6, 35), (7, 255), (8, 255), (9, 255), (10, 255))),
        ResearchChannelHint(5, "Pan/Tilt-Geschwindigkeit", "movement_speed", dependencies=((6, 35), (7, 255), (8, 255), (9, 255), (10, 255))),
        ResearchChannelHint(6, "Dimmer / Strobe", "dimmer_strobe", (
            _r(0, 7, "Aus"), _r(8, 134, "Dimmer"), _r(135, 239, "Strobe"), _r(240, 255, "Offen"))),
        ResearchChannelHint(7, "Rot", "red", dependencies=((6, 50), (8, 0), (9, 0), (10, 0))),
        ResearchChannelHint(8, "Grün", "green", dependencies=((6, 50), (7, 0), (9, 0), (10, 0))),
        ResearchChannelHint(9, "Blau", "blue", dependencies=((6, 50), (7, 0), (8, 0), (10, 0))),
        ResearchChannelHint(10, "Weiß", "white", dependencies=((6, 50), (7, 0), (8, 0), (9, 0))),
        ResearchChannelHint(11, "Farbmakro", "color_macro", (
            _r(0, 7, "Manuell"), _r(8, 231, "Farbmakros"), _r(232, 255, "Farbwechsel")), dependencies=((6, 50),)),
        ResearchChannelHint(12, "Farbgeschwindigkeit", "color_speed", dependencies=((6, 50), (11, 240))),
        ResearchChannelHint(13, "Auto / Musik", "program", (
            _r(0, 7, "Manuell"), _r(8, 127, "Auto"), _r(128, 255, "Musik")), dependencies=((6, 50),)),
        ResearchChannelHint(14, "Reset", "reset", (
            _r(0, 149, "Keine Funktion"), _r(150, 200, "Reset", True), _r(201, 255, "Keine Funktion")), dwell_s=.30),
    ),
    "crownfx_22": tuple(
        [ResearchChannelHint(i, ("Rot", "Grün", "Blau", "UV", "Zonen-Strobe")[(i-1) % 5] + f" Zone {(i-1)//5+1}",
                             ("red", "green", "blue", "uv", "strobe")[(i-1) % 5]) for i in range(1, 16)]
        + [ResearchChannelHint(16, "COB Rot", "red"), ResearchChannelHint(17, "COB Grün", "green"),
           ResearchChannelHint(18, "COB Blau", "blue"), ResearchChannelHint(19, "COB Strobe", "strobe"),
           ResearchChannelHint(20, "Strobe-Ring", "strobe_program", (
               _r(0, 5, "Aus"), _r(6, 20, "An"), _r(21, 250, "Strobe"), _r(251, 255, "Sound"))),
           ResearchChannelHint(21, "Automatikprogramm", "program", (
               _r(0,5,"Alle aus"),_r(6,19,"Programm 1"),_r(20,34,"Programm 2"),
               _r(35,48,"Programm 3"),_r(49,63,"Programm 4"),_r(64,77,"Programm 5"),
               _r(78,92,"Programm 6"),_r(93,106,"Programm 7"),_r(107,121,"Programm 8"),
               _r(122,135,"Programm 9"),_r(136,150,"Programm 10"),_r(151,164,"Programm 11"),
               _r(165,179,"Programm 12"),_r(180,193,"Programm 13"),_r(194,208,"Programm 14"),
               _r(209,222,"Programm 15"),_r(223,237,"Programm 16"),_r(238,255,"Programm 17"))),
           ResearchChannelHint(22, "Programmgeschwindigkeit / Sound", "program_speed", (
               _r(0, 250, "Geschwindigkeit"), _r(251, 255, "Sound"))) ]
    ),
    "superfly_5": (
        ResearchChannelHint(1, "Master-Dimmer", "dimmer"),
        ResearchChannelHint(2, "LED-Farbe", "color_wheel", (
            _r(0, 5, "Blackout"), _r(6, 215, "Farben"), _r(216, 230, "Auto Einzelfarbe"), _r(231, 255, "Auto Farbmix")), dependencies=((1, 64),)),
        ResearchChannelHint(3, "LED-Strobe", "strobe", (_r(0, 5, "Aus"), _r(6, 255, "1-20 Hz")), dependencies=((1, 64), (2, 13))),
        ResearchChannelHint(4, "LED-Rotation", "rotation", (_r(0, 5, "Aus"), _r(6, 127, "Index"), _r(128, 255, "Rotation")), dependencies=((1, 64), (2, 13))),
        ResearchChannelHint(5, "Strobe-Programme", "strobe_program", tuple(
            [_r(0, 9, "Blackout")] + [_r(n*10, n*10+9, f"Programm {n}") for n in range(1, 18)] + [_r(180, 255, "An")]), dependencies=((1, 64),)),
    ),
    "hz200_2": (
        ResearchChannelHint(1, "Nebelmenge", "haze", physical_output=True, dwell_s=.30),
        ResearchChannelHint(2, "Lüftergeschwindigkeit", "fan", physical_output=True, dwell_s=.30),
    ),
}


def research_hints(profile: str, channels: int) -> tuple[ResearchChannelHint, ...]:
    known = BUILTIN_RESEARCH_HINTS.get(profile, ())
    by_number = {hint.number: hint for hint in known}
    result=[]
    crown_strobe_dependencies={
        5:((1,96),(2,96),(3,96),(4,96)),10:((6,96),(7,96),(8,96),(9,96)),
        15:((11,96),(12,96),(13,96),(14,96)),19:((16,96),(17,96),(18,96)),
    }
    for i in range(1,channels+1):
        hint=by_number.get(i,ResearchChannelHint(i,f"Kanal {i}","unknown"))
        if profile=="crownfx_22" and i in crown_strobe_dependencies:
            hint=replace(hint,dependencies=crown_strobe_dependencies[i])
        result.append(hint)
    return tuple(result)


def measurement_roi_for_hint(hint: ResearchChannelHint,
                             beam_roi: Iterable[float] | None) -> tuple[float,float,float,float]:
    """Select the camera crop by semantic channel kind, never channel number."""
    if hint.kind not in BEAM_MEASUREMENT_KINDS or beam_roi is None:
        return FULL_FRAME_ROI
    values=tuple(float(value) for value in beam_roi)
    return values if len(values)==4 else FULL_FRAME_ROI


def research_baseline(profile: str, channels: int) -> list[int]:
    baselines = {
        "spotone_11": [127, 0, 127, 0, 4, 0, 0, 128, 96, 0, 0],
        "washq_14": [127, 0, 127, 0, 96, 35, 255, 255, 255, 255, 0, 0, 0, 0],
        "crownfx_22": [0] * 22,
        "superfly_5": [64, 13, 0, 0, 0],
        "hz200_2": [0, 0],
    }
    result = list(baselines.get(profile, [0] * channels))
    return (result + [0] * channels)[:channels]


def _scan_values(mode: str) -> tuple[int, ...]:
    if mode == MODE_QUICK:
        return tuple(sorted(set(range(0, 256, 16)) | {255}))
    return tuple(range(256))


def _interaction_steps(profile: str, channels: int, start_index: int) -> list[ResearchStep]:
    """Targeted pair probes; avoids the meaningless 256^N Cartesian product."""
    base = research_baseline(profile, channels)
    probes: dict[str, tuple[tuple[tuple[int,int],...], ...]] = {
        "spotone_11": (
            ((9,0),(1,64),(3,64)),((9,0),(1,192),(3,192)),
            ((9,255),(1,64),(3,64)),((9,255),(1,192),(3,192)),
            ((5,14),(6,20),(8,38)),((5,44),(6,40),(8,38)),((7,60),(8,38)),
        ),
        "washq_14": (
            ((5,0),(1,64),(3,64)),((5,0),(1,192),(3,192)),
            ((5,255),(1,64),(3,64)),((5,255),(1,192),(3,192)),
            ((6,50),(11,120)),((6,50),(11,240),(12,32)),((6,50),(11,240),(12,224)),((6,180),(7,255)),
        ),
        "crownfx_22": (
            ((20,15),),((20,120),),((21,20),(22,20)),((21,120),(22,220)),
            ((21,220),(22,20)),((21,220),(22,253)),
        ),
        "superfly_5": (
            ((1,64),(2,13),(4,64)),((1,64),(2,43),(4,190)),
            ((1,64),(2,13),(3,80)),((1,64),(5,20)),((1,64),(5,120)),((1,64),(5,200)),
        ),
        "hz200_2": (((1,64),(2,64)),((1,160),(2,192))),
    }
    out: list[ResearchStep] = []
    # Pair adjacent probes so dependent speed/program channels are observed in a
    # deliberately active context without attempting an exponential full matrix.
    groups = probes.get(profile, ())
    for chosen in groups:
        values = list(base)
        for channel, value in chosen:
            if 1 <= channel <= channels:
                values[channel-1] = value
        label = " + ".join(f"CH{channel}={value}" for channel, value in chosen)
        out.append(ResearchStep(start_index + len(out), chosen[0][0], chosen[0][1], tuple(values),
                                "interaction", label, .65))
    return out


def build_research_plan(profile: str, channels: int, mode: str = MODE_FULL_INTERACTIONS,
                        *, allow_physical_output: bool = False) -> ResearchPlan:
    if channels <= 0 or channels > 512:
        raise ValueError("Ungültige Kanalanzahl")
    if mode not in {MODE_QUICK, MODE_FULL, MODE_FULL_INTERACTIONS}:
        raise ValueError(f"Unbekannter Forschungsmodus: {mode}")
    hints = research_hints(profile, channels)
    base = research_baseline(profile, channels)
    values_to_scan = _scan_values(mode)
    steps: list[ResearchStep] = []
    for hint in hints:
        if hint.physical_output and not allow_physical_output:
            continue
        prepared = list(base)
        for dep_channel, dep_value in hint.dependencies:
            if 1 <= dep_channel <= channels:
                prepared[dep_channel-1] = max(0, min(255, int(dep_value)))
        steps.append(ResearchStep(len(steps), hint.number, prepared[hint.number-1], tuple(prepared),
                                  "baseline", f"CH{hint.number} {hint.name}: Ausgangszustand", .45))
        for value in values_to_scan:
            row = list(prepared); row[hint.number-1] = value
            dwell=max(hint.dwell_s,.42) if hint.kind in {"strobe","strobe_program"} else hint.dwell_s
            steps.append(ResearchStep(len(steps), hint.number, value, tuple(row), "scan",
                                      f"CH{hint.number} {hint.name} = {value}", dwell))
        # A short sweep would not trigger maintenance commands which require a
        # sustained value. Every raw value is still scanned above; each known
        # command range additionally receives exactly one deliberate hold.
        for command_range in (item for item in hint.ranges if item.command):
            row=list(prepared); value=(command_range.start+command_range.end)//2
            row[hint.number-1]=value
            steps.append(ResearchStep(len(steps),hint.number,value,tuple(row),"command_confirm",
                                      f"CH{hint.number} {command_range.label} bestätigen",5.5))
    if mode == MODE_FULL_INTERACTIONS and (allow_physical_output or not any(hint.physical_output for hint in hints)):
        steps.extend(_interaction_steps(profile, channels, len(steps)))
    return ResearchPlan(profile, channels, mode, steps)


def _target_bytes(value: float) -> tuple[int,int]:
    raw=max(0,min(65535,int(round(max(0.0,min(1.0,float(value)))*65535))))
    return (raw>>8)&255,raw&255


def apply_beam_target(plan: ResearchPlan, pan: float, tilt: float, *, from_index: int=0) -> ResearchPlan:
    """Aim non-axis measurements at a previously or newly visible surface."""
    if plan.profile not in {"spotone_11","washq_14"} or plan.channels<4:return plan
    pan_c,pan_f=_target_bytes(pan); tilt_c,tilt_f=_target_bytes(tilt)
    steps=[]
    for step in plan.steps:
        if step.index<from_index or step.phase=="interaction":
            steps.append(step); continue
        values=list(step.values)
        # While the tested axis changes, only keep the orthogonal axis aimed at
        # the visible target. Fine-channel scans retain the matching coarse byte.
        if step.channel==1:
            values[2]=tilt_c; values[3]=tilt_f
        elif step.channel==2:
            values[0]=pan_c; values[2]=tilt_c; values[3]=tilt_f
        elif step.channel==3:
            values[0]=pan_c; values[1]=pan_f
        elif step.channel==4:
            values[0]=pan_c; values[1]=pan_f; values[2]=tilt_c
        else:
            values[0]=pan_c; values[1]=pan_f; values[2]=tilt_c; values[3]=tilt_f
        steps.append(replace(step,values=tuple(values)))
    return ResearchPlan(plan.profile,plan.channels,plan.mode,steps,plan.created_at)


def resolve_research_beam_target(existing: list[float] | tuple[float,float] | None,
                                 existing_source: str, pan: float, tilt: float,
                                 confidence: float, *, threshold: float=.10
                                 ) -> tuple[list[float] | None,str,bool]:
    """Prefer a successful fresh scan without discarding a stored fallback."""
    accepted=bool(float(confidence)>=float(threshold))
    if accepted:
        return [float(pan),float(tilt)],"fixture_research_axis_scan",True
    if isinstance(existing,(list,tuple)) and len(existing)==2:
        return [float(existing[0]),float(existing[1])],str(existing_source or "stored_hint"),False
    return None,"",False


def choose_visible_beam_target(observations: Iterable[dict[str,Any]], *,
                               default: tuple[float,float]=(.5,.5)) -> tuple[float,float,float]:
    """Select the first useful Pan/Tilt surface from the exhaustive axis scans."""
    rows=list(observations); chosen=[]
    for channel in (1,3):
        baselines=[dict(row.get("metrics") or {}) for row in rows if row.get("phase")=="baseline" and int(row.get("channel",0))==channel]
        baseline=baselines[-1] if baselines else {}
        base_b=float(baseline.get("brightness",0) or 0); base_cov=float(baseline.get("bright_fraction",0) or 0)
        base_centroid=baseline.get("centroid_x") if channel==1 else baseline.get("centroid_y")
        best=None
        for row in rows:
            if row.get("phase")!="scan" or int(row.get("channel",0))!=channel:continue
            metrics=dict(row.get("metrics") or {})
            brightness=float(metrics.get("brightness",0) or 0)
            coverage=float(metrics.get("bright_fraction",0) or 0)
            clipped=float(metrics.get("overexposed_fraction",0) or 0)
            centroid=metrics.get("centroid_x") if channel==1 else metrics.get("centroid_y")
            if centroid is None or brightness<.008 or clipped>.30:continue
            centroid_delta=abs(float(centroid)-float(base_centroid)) if base_centroid is not None else 0.0
            score=abs(brightness-base_b)*2.2+min(.20,abs(coverage-base_cov))+centroid_delta*.45-clipped*1.8
            candidate=(score,max(0.0,min(1.0,float(row.get("value",127))/255.0)))
            if best is None or candidate[0]>best[0]:best=candidate
        chosen.append(best)
    pan=chosen[0][1] if chosen[0] else float(default[0])
    tilt=chosen[1][1] if chosen[1] else float(default[1])
    scores=[item[0] for item in chosen if item]
    confidence=max(0.0,min(1.0,(sum(scores)/len(scores))*2.0)) if scores else 0.0
    return pan,tilt,confidence


def aggregate_metric_samples(samples: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(samples)
    if not rows:
        return {}
    numeric = ("brightness", "saturation", "bright_fraction", "overexposed_fraction", "local_contrast",
               "centroid_x", "centroid_y", "motion", "sharpness")
    out: dict[str, Any] = {}
    for key in numeric:
        values=[]
        for row in rows:
            try:
                value=float(row.get(key))
                if math.isfinite(value): values.append(value)
            except (TypeError, ValueError):
                pass
        if values:
            out[key]=round(float(median(values)), 6)
            out[f"{key}_min"]=round(min(values), 6)
            out[f"{key}_max"]=round(max(values), 6)
    rgbs=[row.get("dominant_rgb") for row in rows]
    rgbs=[rgb for rgb in rgbs if isinstance(rgb,(list,tuple)) and len(rgb)==3]
    if rgbs:
        out["dominant_rgb"]=[int(round(median([int(rgb[i]) for rgb in rgbs]))) for i in range(3)]
        normalized=[]
        for rgb in rgbs:
            total=max(1.0,sum(max(0.0,float(value)) for value in rgb[:3]))
            normalized.append(tuple(max(0.0,float(value))/total for value in rgb[:3]))
        out["normalized_rgb"]=[round(float(median([row[i] for row in normalized])),6) for i in range(3)]
        red,green,blue=(value/255.0 for value in out["dominant_rgb"])
        hue,saturation,value=colorsys.rgb_to_hsv(red,green,blue)
        out["color_hsv"]=[round(hue,6),round(saturation,6),round(value,6)]
    out["sample_count"]=len(rows)
    out["brightness_span"]=round(float(out.get("brightness_max",0))-float(out.get("brightness_min",0)),6)
    out["motion_peak"]=round(float(out.get("motion_max",0)),6)
    return out


def beam_roi_from_metrics(metrics: dict[str,Any], *, half_size: float=.18,
                          min_signal: float=.008, max_overexposed: float=.30,
                          min_local_contrast: float=.04, max_local_clipping: float=.60
                          ) -> tuple[tuple[float,float,float,float] | None,str]:
    """Validate a freshly aimed beam and return a wide, clamped optical ROI."""
    try:
        cx=float(metrics["centroid_x"]); cy=float(metrics["centroid_y"])
        brightness=float(metrics.get("brightness",0) or 0)
        coverage=float(metrics.get("bright_fraction",0) or 0)
        clipped=float(metrics.get("overexposed_fraction",0) or 0)
        contrast=float(metrics["local_contrast"])
    except (KeyError,TypeError,ValueError):
        return None,"Target hat keine belastbare lokale Lichtfläche; Vollbild wird verwendet"
    if not all(math.isfinite(value) for value in (cx,cy,brightness,coverage,clipped,contrast)):
        return None,"Target-Messung ist ungültig; Vollbild wird verwendet"
    if not (0.0<=cx<=1.0 and 0.0<=cy<=1.0):
        return None,"Target-Zentrum liegt außerhalb des Kamerabilds; Vollbild wird verwendet"
    if brightness<min_signal or coverage<.0001:
        return None,"Target ist visuell nicht mehr auffindbar; Vollbild wird verwendet"
    if contrast<min_local_contrast or coverage>.45:
        return None,"Target hebt sich nicht lokal von der Umgebung ab; Vollbild wird verwendet"
    if clipped>max_overexposed:
        return None,"Target ist deutlich überbelichtet; Vollbild wird verwendet"
    if clipped/max(coverage,1e-9)>max_local_clipping:
        return None,"Lokale Target-Lichtfläche ist überwiegend überbelichtet; Vollbild wird verwendet"
    half=max(.10,min(.35,float(half_size)))
    def window(center: float) -> tuple[float,float]:
        start=max(0.0,min(1.0-2*half,center-half))
        return start,start+2*half
    x0,x1=window(cx); y0,y1=window(cy)
    return ((x0,y0,x1,y1),
            "Target unmittelbar validiert; Beam-ROI wird verwendet")


def _color_distance(a: list[float], b: list[float]) -> float:
    return math.sqrt(sum((float(x)-float(y))**2 for x,y in zip(a,b)))


def analyze_color_response(rows: Iterable[dict[str,Any]]) -> dict[str,Any]:
    """Detect wheel colour changes independently of global brightness."""
    ordered=sorted((row for row in rows if row.get("phase")=="scan"),key=lambda row:int(row.get("value",0)))
    points=[]
    for row in ordered:
        metrics=dict(row.get("metrics") or {}); rgb=metrics.get("normalized_rgb")
        if not (isinstance(rgb,(list,tuple)) and len(rgb)==3):
            raw=metrics.get("dominant_rgb")
            if not (isinstance(raw,(list,tuple)) and len(raw)==3):continue
            total=max(1.0,sum(max(0.0,float(value)) for value in raw)); rgb=[float(value)/total for value in raw]
        saturation=float(metrics.get("color_hsv",[0,metrics.get("saturation",0),0])[1])
        points.append((int(row.get("value",0)),list(map(float,rgb)),saturation))
    if len(points)<3:return {"detected":False,"confidence":0.0,"segments":[],"max_chromatic_distance":0.0}
    transitions=[]
    for previous,current in zip(points,points[1:]):
        distance=_color_distance(previous[1],current[1])
        # Two near-white samples may have unstable hue but no meaningful colour change.
        if max(previous[2],current[2])<.10:distance*=.25
        if distance>=.075:transitions.append((current[0],distance))
    max_distance=max((_color_distance(a[1],b[1]) for a in points for b in points),default=0.0)
    detected=bool(max_distance>=.13 and transitions)
    boundaries=[]
    for value,_ in transitions:
        if not boundaries or value-boundaries[-1]>3:boundaries.append(value)
    confidence=min(.98,max(0.0,(max_distance-.05)*2.3)+min(.25,len(boundaries)*.035)) if detected else min(.49,max_distance*2)
    return {"detected":detected,"confidence":round(confidence,3),"segments":boundaries[:32],
            "max_chromatic_distance":round(max_distance,4),"method":"beam_roi_normalized_rgb_hsv"}


def _correlation(xs: list[float], ys: list[float]) -> float:
    if len(xs) < 3 or len(xs) != len(ys):
        return 0.0
    mx=sum(xs)/len(xs); my=sum(ys)/len(ys)
    dx=[x-mx for x in xs]; dy=[y-my for y in ys]
    denom=math.sqrt(sum(x*x for x in dx)*sum(y*y for y in dy))
    return 0.0 if denom <= 1e-12 else sum(a*b for a,b in zip(dx,dy))/denom


def _observed_boundaries(rows: list[dict[str, Any]]) -> list[int]:
    ordered=sorted((row for row in rows if row.get("phase")=="scan"), key=lambda row:int(row.get("value",0)))
    if len(ordered)<3:return []
    signatures=[]
    for row in ordered:
        m=dict(row.get("metrics") or {})
        rgb=m.get("dominant_rgb") or [0,0,0]
        signatures.append((int(row.get("value",0)), float(m.get("brightness",0)), float(m.get("centroid_x",0) or 0),
                           float(m.get("centroid_y",0) or 0), float(m.get("motion_peak",m.get("motion",0)) or 0),
                           *(float(v)/255.0 for v in rgb[:3])))
    scores=[]
    for a,b in zip(signatures,signatures[1:]):
        score=abs(b[1]-a[1])*3 + abs(b[2]-a[2]) + abs(b[3]-a[3]) + abs(b[4]-a[4])*2
        score+=sum(abs(b[i]-a[i]) for i in range(5,8))*.45
        scores.append((b[0],score))
    raw=[score for _,score in scores]
    threshold=max(.055, float(median(raw))*5.0 if raw else .055)
    candidates=[value for value,score in scores if score>=threshold]
    # Merge camera-noise clusters into one boundary.
    merged=[]
    for value in candidates:
        if not merged or value-merged[-1]>3:merged.append(value)
    return merged[:32]


def build_candidate_profile(fixture: str, profile: str, channels: int,
                            observations: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows=list(observations); hints=research_hints(profile,channels)
    result=[]
    for hint in hints:
        channel_rows=[row for row in rows if int(row.get("channel",0))==hint.number]
        scan=[row for row in channel_rows if row.get("phase")=="scan" and row.get("metrics")]
        xs=[float(row.get("value",0)) for row in scan]
        brightness=[float((row.get("metrics") or {}).get("brightness",0)) for row in scan]
        cx=[float((row.get("metrics") or {}).get("centroid_x",0) or 0) for row in scan]
        cy=[float((row.get("metrics") or {}).get("centroid_y",0) or 0) for row in scan]
        motion=[float((row.get("metrics") or {}).get("motion_peak",0) or 0) for row in scan]
        sharpness=[float((row.get("metrics") or {}).get("sharpness",0) or 0) for row in scan]
        correlations={
            "brightness":round(_correlation(xs,brightness),4),
            "centroid_x":round(_correlation(xs,cx),4),
            "centroid_y":round(_correlation(xs,cy),4),
            "motion":round(_correlation(xs,motion),4),
            "sharpness":round(_correlation(xs,sharpness),4),
        }
        signal=max((abs(v) for v in correlations.values()),default=0.0)
        color_analysis=analyze_color_response(scan) if hint.kind in {"color_wheel","color_macro","red","green","blue","white","uv"} else None
        if color_analysis and color_analysis["detected"]:signal=max(signal,float(color_analysis["confidence"]))
        confidence=min(.98, .40 + .42*signal + .16*min(1.0,len(scan)/256.0))
        result.append({
            "number":hint.number,"name":hint.name,"likely_kind":hint.kind,
            "confidence":round(confidence,3),"tested_values":len({int(row.get('value',-1)) for row in scan}),
            "manual_ranges":[asdict(item) for item in hint.ranges],
            "observed_boundaries":_observed_boundaries(channel_rows),
            "correlations":correlations,
            "dependencies":[{"channel":c,"value":v} for c,v in hint.dependencies],
            "camera_effect_detected":bool(signal>=.12 or max(motion or [0])>=.025
                                          or (hint.kind=="gobo" and (max(sharpness or [0])-min(sharpness or [0]))>=8.0)),
            **({"color_analysis":color_analysis,
                "observed_color_segments":color_analysis["segments"]} if color_analysis is not None else {}),
        })
    complete=sum(int(item["tested_values"]>=256) for item in result)
    return {
        "version":RESEARCH_SCHEMA_VERSION,"kind":"fixture_candidate","created_at":time.time(),
        "fixture":fixture,"source_profile":profile,"channels":channels,
        "complete_channels":complete,"observation_count":len(rows),"candidate_channels":result,
        "activation":"candidate_only",
        "notes":[
            "Dieses Profil ist ein Forschungskandidat und ersetzt das aktive Fixture nicht automatisch.",
            "Handbuchbereiche wurden als Hypothese gespeichert; beobachtete Grenzen stammen aus Kameramessungen.",
        ],
    }
