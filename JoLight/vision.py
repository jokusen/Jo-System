"""Original JoLight visual analysis and explicit USB camera helpers. No device opens on import and no lighting output."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any
import math
import time

import numpy as np

try:  # optional at import-time so the rest of JoLight still starts without a camera stack
    import cv2  # type: ignore
except Exception:  # pragma: no cover - exercised by UI fallback on systems without OpenCV
    cv2 = None


LOCATOR_ACCEPT_CONFIDENCE=.18
LOCATOR_NEAR_MISS_CONFIDENCE=.12
MIN_VISIBLE_AXIS_SPAN=.015


def _finite(value, *, minimum=None, maximum=None):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError("invalid numeric observation")
    number = float(value)
    if not math.isfinite(number) or (minimum is not None and number < minimum) or (maximum is not None and number > maximum):
        raise ValueError("numeric observation outside valid range")
    return number


def _frame(frame):
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
            or frame.ndim != 3 or frame.shape[2] != 3 or not frame.size):
        raise ValueError("expected nonempty uint8 BGR frame")
    return frame


def _roi(roi):
    if roi is None:
        return None
    if len(roi) != 4:
        raise ValueError("ROI needs four coordinates")
    x0,y0,x1,y1 = (_finite(v,minimum=0,maximum=1) for v in roi)
    if not (x0 < x1 and y0 < y1):
        raise ValueError("empty or inverted ROI")
    return x0,y0,x1,y1


def _metrics(value):
    if not isinstance(value, VisionFrameMetrics):
        raise ValueError("invalid frame metrics")
    _finite(value.timestamp, minimum=0)
    for name in ("brightness","saturation","bright_fraction","overexposed_fraction","motion","local_contrast"):
        _finite(getattr(value,name),minimum=0,maximum=1)
    for name in ("sharpness","signal_to_noise"):
        _finite(getattr(value,name),minimum=0)
    if len(value.dominant_rgb)!=3:
        raise ValueError("invalid RGB observation")
    for color in value.dominant_rgb:
        _finite(color,minimum=0,maximum=255)
    if (value.centroid_x is None) != (value.centroid_y is None):
        raise ValueError("incomplete centroid")
    if value.centroid_x is not None:
        _finite(value.centroid_x,minimum=0,maximum=1)
        _finite(value.centroid_y,minimum=0,maximum=1)
    if type(value.reference_used) is not bool:
        raise ValueError("invalid reference marker")
    if value.frame_clipping_fraction is not None:
        _finite(value.frame_clipping_fraction,minimum=0,maximum=1)
    return value


@dataclass(slots=True)
class VisionFrameMetrics:
    timestamp: float
    brightness: float
    saturation: float
    dominant_rgb: tuple[int, int, int]
    bright_fraction: float
    overexposed_fraction: float
    centroid_x: float | None
    centroid_y: float | None
    motion: float = 0.0
    sharpness: float = 0.0
    signal_to_noise: float = 0.0
    reference_used: bool = False
    local_contrast: float = 0.0
    # Separate fraction over all pixels in the analyzed crop, not local bright support.
    frame_clipping_fraction: float | None = None


@dataclass(slots=True)
class VisionCalibrationResult:
    fixture: str
    profile: str
    created_at: float
    camera_index: int | str
    roi: tuple[float, float, float, float]
    confidence: float
    brightness_gamma: float | None = None
    brightness_samples: dict[str, float] = field(default_factory=dict)
    color_samples: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    pan_screen_direction: str = "unknown"
    tilt_screen_direction: str = "unknown"
    pan_span_px: float = 0.0
    tilt_span_px: float = 0.0
    pan_screen_vector: tuple[float, float] | None = None
    tilt_screen_vector: tuple[float, float] | None = None
    pan_probe_strategy: str = ""
    tilt_probe_strategy: str = ""
    pan_probe_candidates: list[dict[str, Any]] = field(default_factory=list)
    tilt_probe_candidates: list[dict[str, Any]] = field(default_factory=list)
    expected_motion_axes: list[str] = field(default_factory=list)
    movement_quality_complete: bool = True
    response_time_ms: float | None = None
    learning_mode: str = "open"
    reference_used: bool = False
    camera_locked: bool = False
    background_stability: float | None = None
    signal_to_noise: float | None = None
    overexposed_fraction: float = 0.0
    brightness_monotonic: bool = False
    color_accuracy: float | None = None
    accepted_for_learning: bool = False
    quality_checks: dict[str, bool] = field(default_factory=dict)
    rejection_reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AutoLearnRetryPlan:
    retry: bool
    exposure_scale: float = 1.0
    gain_delta: int = 0
    reason: str = ""


@dataclass(frozen=True, slots=True)
class MovementProbePlan:
    """One camera-visible movement pair expressed in semantic coordinates.

    ``low_position`` and ``high_position`` describe the tested axis.  The
    orthogonal axis is deliberately held at a pose that makes the moving head
    aperture/body easier to see.  No raw DMX channel values are exposed here.
    """

    axis: str
    strategy: str
    low_label: str
    high_label: str
    low_position: float
    high_position: float
    orthogonal_position: float
    intensity: float
    movement_speed: float
    settle_s: float
    capture_s: float
    angular_span_deg: float


@dataclass(frozen=True, slots=True)
class BeamTargetCandidate:
    """One bounded semantic Pan/Tilt pose for finding a visible test surface."""

    label: str
    pan: float
    tilt: float
    source: str = "search_grid"


@dataclass(frozen=True, slots=True)
class BeamTargetAssessment:
    """Credential-free camera evidence for one moving-head target pose."""

    label: str
    pan: float
    tilt: float
    accepted: bool
    score: float
    brightness: float
    signal_to_noise: float
    overexposed_fraction: float
    coverage: float
    centroid_x: float | None
    centroid_y: float | None
    suggested_roi: tuple[float,float,float,float] | None
    reason: str

    def to_dict(self) -> dict[str,Any]:
        value=asdict(self)
        if self.suggested_roi is not None:value["suggested_roi"]=list(self.suggested_roi)
        return value


def plan_beam_target_candidates(learned: dict[str,Any] | None=None,
                                max_candidates: int=13) -> list[BeamTargetCandidate]:
    """Return a center-out search order with an optional proven pose first.

    All positions stay away from mechanical end regions.  The planner only
    describes semantic positions; the fixture profile remains the sole place
    that translates them to DMX channel values.
    """
    positions: list[tuple[str,float,float,str]]=[]
    hint=dict(learned or {})
    try:
        pan=float(hint.get("pan")); tilt=float(hint.get("tilt"))
        if .12<=pan<=.88 and .12<=tilt<=.88:
            positions.append(("learned",pan,tilt,"learned"))
    except (TypeError,ValueError):
        pass
    grid=(
        ("center",.50,.50),
        ("left",.35,.50),("right",.65,.50),
        ("up",.50,.35),("down",.50,.65),
        ("left_up",.35,.35),("right_up",.65,.35),
        ("left_down",.35,.65),("right_down",.65,.65),
        ("far_left",.20,.50),("far_right",.80,.50),
        ("far_up",.50,.20),("far_down",.50,.80),
    )
    positions.extend((label,pan,tilt,"search_grid") for label,pan,tilt in grid)
    out=[]; seen=set()
    for label,pan,tilt,source in positions:
        key=(round(float(pan),4),round(float(tilt),4))
        if key in seen:continue
        seen.add(key)
        out.append(BeamTargetCandidate(str(label),key[0],key[1],str(source)))
        if len(out)>=max(1,int(max_candidates)):break
    return out


def assess_beam_target(candidate: BeamTargetCandidate,
                       metrics: list[VisionFrameMetrics]) -> BeamTargetAssessment:
    """Accept the first strong, camera-visible and non-clipped target pose."""
    _finite(candidate.pan,minimum=0,maximum=1); _finite(candidate.tilt,minimum=0,maximum=1)
    usable=[_metrics(item) for item in metrics if item is not None]
    if not usable:
        return BeamTargetAssessment(candidate.label,candidate.pan,candidate.tilt,False,0.0,
                                    0.0,0.0,1.0,0.0,None,None,None,
                                    "Keine auswertbaren Kamerabilder")
    brightness=float(np.median([item.brightness for item in usable]))
    snr=float(np.median([item.signal_to_noise for item in usable]))
    over=float(np.median([item.overexposed_fraction for item in usable]))
    coverage=float(np.median([item.bright_fraction for item in usable]))
    centroids=[(float(item.centroid_x),float(item.centroid_y)) for item in usable
               if item.centroid_x is not None and item.centroid_y is not None]
    cx=float(np.median([item[0] for item in centroids])) if centroids else None
    cy=float(np.median([item[1] for item in centroids])) if centroids else None
    accepted=bool(cx is not None and cy is not None and brightness>=.018 and snr>=3.0
                  and coverage>=.00015 and over<=.12)
    signal_score=min(1.0,max(0.0,brightness)/.12)*.36
    snr_score=min(1.0,max(0.0,snr)/8.0)*.34
    coverage_score=min(1.0,max(0.0,coverage)/.04)*.20
    clip_penalty=min(1.0,max(0.0,over)/.12)*.38
    score=float(np.clip(signal_score+snr_score+coverage_score+(0.10 if centroids else 0.0)-clip_penalty,0,1))
    roi=None
    if cx is not None and cy is not None:
        # Wide enough for a projected spot/gobo, but still excludes most room
        # clutter from colour and dimmer evaluation.
        half_w=.18; half_h=.18
        roi=(max(0.0,cx-half_w),max(0.0,cy-half_h),min(1.0,cx+half_w),min(1.0,cy+half_h))
    if accepted:reason="Sichtbare, ausreichend starke und nicht überbelichtete Lichtfläche gefunden"
    elif over>.12:reason="Lichtfläche überbelichtet"
    elif snr<3.0 or brightness<.018:reason="Lichtsignal zu schwach"
    elif not centroids:reason="Keine lokale Lichtfläche erkannt"
    else:reason="Sichtbare Fläche zu klein oder instabil"
    return BeamTargetAssessment(
        candidate.label,candidate.pan,candidate.tilt,accepted,round(score,4),
        round(brightness,5),round(snr,3),round(over,5),round(coverage,6),
        None if cx is None else round(cx,5),None if cy is None else round(cy,5),
        roi,reason,
    )


def assess_gobo_change(open_frames: list[np.ndarray], pattern_frames: list[np.ndarray],
                       roi: tuple[float,float,float,float] | None=None) -> dict[str,Any]:
    """Measure a safe named-gobo change without storing either image sequence."""
    left=[frame for frame in open_frames if frame is not None and getattr(frame,"size",0)>0]
    right=[frame for frame in pattern_frames if frame is not None and getattr(frame,"size",0)>0]
    if not left or not right:
        return {"tested":True,"visible":False,"confidence":0.0,"reason":"Zu wenige Gobo-Bilder"}
    shape=left[0].shape
    left=[FrameAnalyzer._crop(frame,roi) for frame in left if frame.shape==shape][-12:]
    right=[FrameAnalyzer._crop(frame,roi) for frame in right if frame.shape==shape][-12:]
    if not left or not right or left[0].shape!=right[0].shape:
        return {"tested":True,"visible":False,"confidence":0.0,"reason":"Gobo-Bilder nicht vergleichbar"}
    a=np.median(np.stack(left).astype(np.float32),axis=0)
    b=np.median(np.stack(right).astype(np.float32),axis=0)
    delta=b-a; shift=np.median(delta.reshape(-1,3),axis=0)
    local=np.max(np.abs(delta-shift.reshape(1,1,3)),axis=2)/255.0
    peak=float(np.percentile(local,99.5)); threshold=max(.025,min(.30,peak*.32))
    changed=float(np.mean(local>=threshold)) if peak>=.025 else 0.0
    confidence=float(np.clip(peak*.95+min(.20,changed*2.5),0,1))
    visible=bool(peak>=.045 and changed>=.0002 and confidence>=.09)
    return {
        "tested":True,"visible":visible,"confidence":round(confidence,4),
        "peak_change":round(peak,5),"changed_fraction":round(changed,6),
        "reason":("Gobo-Muster im Kamerabild unterscheidbar" if visible
                  else "Gobo-Muster im Kamerabild noch nicht eindeutig unterscheidbar"),
    }


def _movement_strategy_from_label(label: str) -> str:
    value=str(label or "")
    for suffix in ("_left","_right","_low","_high"):
        if value.endswith(suffix):return value[:-len(suffix)]
    return value


def rank_movement_probes(probes: list[MovementProbePlan],
                         learning: dict[str,dict[str,Any]] | None=None) -> list[MovementProbePlan]:
    """Prefer proven camera poses and skip only repeatedly unusable poses."""
    stats=learning or {}; axis_order={"pan":0,"tilt":1}
    def chronic(probe: MovementProbePlan) -> bool:
        row=dict(stats.get(probe.strategy) or {})
        successes=int(row.get("visible_successes",0) or 0)
        failures=int(row.get("failures",0) or 0); timeouts=int(row.get("timeouts",0) or 0)
        observations=int(row.get("observations",successes+failures) or 0)
        return bool(observations>=3 and successes==0 and failures+timeouts>=3)
    kept=[probe for probe in probes if not chronic(probe)]
    for axis in ("pan","tilt"):
        if any(probe.axis==axis for probe in probes) and not any(probe.axis==axis for probe in kept):
            kept.append(next(probe for probe in probes if probe.axis==axis))
    original={probe.strategy:index for index,probe in enumerate(probes)}
    def score(probe: MovementProbePlan) -> tuple[int,float,int]:
        row=dict(stats.get(probe.strategy) or {})
        successes=float(row.get("visible_successes",0) or 0); failures=float(row.get("failures",0) or 0)
        selected=float(row.get("selected",0) or 0); timeouts=float(row.get("timeouts",0) or 0)
        span_sum=float(row.get("span_sum_px",0) or 0); observations=max(1.0,float(row.get("observations",0) or 0))
        quality=3.0*successes-2.0*failures+1.2*selected-.35*timeouts+min(3.0,(span_sum/observations)/100.0)
        return axis_order.get(probe.axis,9),-quality,original[probe.strategy]
    return sorted(kept,key=score)


def update_movement_probe_learning(current: dict[str,dict[str,Any]] | None,
                                   result: dict[str,Any],
                                   timeout_labels: list[str] | tuple[str,...]=()) -> dict[str,dict[str,Any]]:
    """Aggregate bounded, credential-free probe evidence across long runs."""
    learned={str(key):dict(value) for key,value in (current or {}).items() if isinstance(value,dict)}
    for key in ("pan_probe_candidates","tilt_probe_candidates"):
        for candidate in result.get(key) or ():
            if not isinstance(candidate,dict) or not candidate.get("strategy"):continue
            strategy=str(candidate["strategy"]); row=learned.setdefault(strategy,{})
            row["observations"]=int(row.get("observations",0) or 0)+1
            visible=bool(candidate.get("visible")) and float(candidate.get("overexposed_fraction",0) or 0)<=.12
            counter="visible_successes" if visible else "failures"
            row[counter]=int(row.get(counter,0) or 0)+1
            if candidate.get("selected"):row["selected"]=int(row.get("selected",0) or 0)+1
            try:row["span_sum_px"]=round(float(row.get("span_sum_px",0) or 0)+float(candidate.get("span_px",0) or 0),3)
            except (TypeError,ValueError):pass
    for label in timeout_labels:
        strategy=_movement_strategy_from_label(label); row=learned.setdefault(strategy,{})
        row["timeouts"]=int(row.get("timeouts",0) or 0)+1
    return learned


def plan_movement_probes(pan_degrees: float=360.0, tilt_degrees: float=180.0,
                         attempt: int=1, include_pan: bool=True,
                         include_tilt: bool=True,
                         learning: dict[str,dict[str,Any]] | None=None) -> list[MovementProbePlan]:
    """Create safe adaptive camera probes for Pan/Tilt learning.

    The old 20 % -> 80 % Pan test is a poor choice for heads with 540 degrees
    of travel: it asks for 324 mechanical degrees, which can look like only 36
    optical degrees and may still be moving when the camera samples.  The new
    plan uses an actual angular separation, tries both approximately
    perpendicular Tilt poses for Pan and several Pan poses for Tilt, and raises
    light output only on later automatic quality attempts.
    """
    pan_range=max(180.0,min(1080.0,float(pan_degrees or 360.0)))
    tilt_range=max(90.0,min(720.0,float(tilt_degrees or 180.0)))
    idx=max(0,min(2,int(attempt)-1))
    intensities=(.10,.18,.28)
    speeds=(.62,.58,.54)
    intensity=intensities[idx]; speed=speeds[idx]
    probes: list[MovementProbePlan]=[]
    if include_pan:
        # About 22 % of the physical Pan range, bounded to avoid both a tiny
        # screen displacement and a nearly complete revolution.
        span_deg=max(80.0,min(140.0,pan_range*.22))
        half_norm=span_deg/(2.0*pan_range)
        low=max(.12,.5-half_norm); high=min(.88,.5+half_norm)
        # Rotate the head by roughly +/-90 degrees around Tilt.  A 0.08..0.92
        # limit avoids mechanical end regions on profiles with uncertain data.
        perpendicular=min(.42,90.0/tilt_range)
        tilts=(max(.08,.5-perpendicular),min(.92,.5+perpendicular))
        for suffix,orth in zip(("minus90","plus90"),tilts):
            strategy=f"pan_tilt_{suffix}"
            probes.append(MovementProbePlan(
                "pan",strategy,f"{strategy}_left",f"{strategy}_right",
                low,high,orth,intensity,speed,1.75,.60,span_deg,
            ))
    if include_tilt:
        span_deg=max(70.0,min(110.0,tilt_range*.42))
        half_norm=span_deg/(2.0*tilt_range)
        low=max(.12,.5-half_norm); high=min(.88,.5+half_norm)
        # The first v1.14.2 real test proved that a Tilt beam can disappear at
        # Pan center after exposure is reduced even though Pan is very clear.
        # Probe center and roughly +/-90 mechanical Pan degrees, then keep the
        # strongest camera-visible vector.  The bounds avoid mechanical ends.
        perpendicular=min(.34,90.0/pan_range)
        pans=(max(.12,.5-perpendicular),.5,min(.88,.5+perpendicular))
        for suffix,orth in zip(("minus90","center","plus90"),pans):
            strategy=f"tilt_pan_{suffix}"
            probes.append(MovementProbePlan(
                "tilt",strategy,f"{strategy}_low",f"{strategy}_high",
                low,high,orth,intensity,speed,1.55,.60,span_deg,
            ))
    return rank_movement_probes(probes,learning)


def motion_centroid_stable(history: list[tuple[float,float,float]], now: float,
                           window_s: float=.45, min_duration_s: float=.22,
                           tolerance: float=.008) -> bool:
    """Return true once a detected light/head response has stopped moving.

    History coordinates are normalized camera values.  This helper deliberately
    has a bounded time window so an old settled pose cannot mask a new move.
    """
    recent=[item for item in history
            if 0.0<=float(now)-float(item[0])<=max(.1,float(window_s))]
    if len(recent)<3:return False
    times=[float(x[0]) for x in recent]
    if any(not math.isfinite(v) for row in recent for v in row) or any(b <= a for a,b in zip(times,times[1:])):
        return False
    if max(times)-min(times)<max(.05,float(min_duration_s)):return False
    xs=[float(x[1]) for x in recent]; ys=[float(x[2]) for x in recent]
    if any(v<0 or v>1 for v in xs+ys):return False
    spread=math.hypot(max(xs)-min(xs),max(ys)-min(ys))
    return bool(spread<=max(.001,float(tolerance)))


def plan_autolearn_retry(result: VisionCalibrationResult, attempt: int,
                         max_attempts: int=3) -> AutoLearnRetryPlan:
    """Choose one conservative automatic retry without weakening quality gates.

    The policy changes only CalCam exposure/gain, repeats an unstable dark
    reference, or selects the next pre-bounded motion-probe brightness. It
    never marks a failed measurement as learned and never changes fixture
    channels, DMX safety gates or mechanical movement limits.
    """
    if result.accepted_for_learning:
        return AutoLearnRetryPlan(False,reason="Lernlauf wurde akzeptiert")
    if int(attempt)>=max(1,int(max_attempts)):
        return AutoLearnRetryPlan(False,reason="Maximale Anzahl automatischer Versuche erreicht")
    if not result.camera_locked:
        return AutoLearnRetryPlan(False,reason="Kamera konnte nicht sicher fixiert werden")
    over=float(result.overexposed_fraction or 0.0)
    snr=float(result.signal_to_noise or 0.0)
    color_bad=result.color_accuracy is not None and result.color_accuracy<.67
    if over>.12:
        return AutoLearnRetryPlan(True,.58,-2,"Überbelichtung deutlich reduzieren")
    if over>.055 or (color_bad and over>.02):
        return AutoLearnRetryPlan(True,.74,-1,"Belichtung für Farbe und Dimmstufen reduzieren")
    if not result.brightness_monotonic and over>.01:
        return AutoLearnRetryPlan(True,.80,-1,"Dimmstufen mit geringerer Belichtung wiederholen")
    if snr<3.0:
        return AutoLearnRetryPlan(True,1.28,1,"Lichtsignal gegenüber Bildrauschen verstärken")
    if result.background_stability is not None and result.background_stability<.60:
        return AutoLearnRetryPlan(True,1.0,0,"Dunkelreferenz nach kurzer Beruhigungszeit wiederholen")
    if color_bad:
        return AutoLearnRetryPlan(True,.82,0,"Farben mit leicht reduzierter Belichtung wiederholen")
    if not result.brightness_monotonic:
        return AutoLearnRetryPlan(True,.88,0,"Dimmstufen erneut vermessen")
    missing=[]
    if not result.quality_checks.get("pan_motion_visible",True): missing.append("Pan")
    if not result.quality_checks.get("tilt_motion_visible",True): missing.append("Tilt")
    if missing:
        axes="/".join(missing)
        return AutoLearnRetryPlan(
            True,1.0,0,
            f"{axes}-Achse mit beiden optimierten Kopfstellungen und automatisch höherer Messhelligkeit wiederholen",
        )
    return AutoLearnRetryPlan(False,reason="Keine sichere automatische Korrektur möglich")


class FrameAnalyzer:
    """Camera-frame measurements used by both fixture learning and show observation.

    Values are normalized so the algorithms do not depend on one exact camera resolution.
    Camera auto-exposure can still distort absolute brightness, which is why JoLight stores a
    confidence score and recommends locking exposure/white balance where possible.
    """

    def __init__(self, max_width: int | None = None):
        # Explicit CPU profile only; the default keeps existing full resolution.
        self.max_width = None if max_width is None else max(96, int(max_width))
        self._prev_gray: np.ndarray | None = None
        self._prev_geometry = None

    @staticmethod
    def _crop(frame: np.ndarray, roi: tuple[float, float, float, float] | None) -> np.ndarray:
        frame = _frame(frame)
        clean = _roi(roi)
        if clean is None:
            return frame
        h,w = frame.shape[:2]
        x0,y0,x1,y1 = clean
        xa,xb = int(x0*w), min(w, max(int(x0*w)+1, math.ceil(x1*w)))
        ya,yb = int(y0*h), min(h, max(int(y0*h)+1, math.ceil(y1*h)))
        return frame[ya:yb,xa:xb]

    def analyze(self, frame_bgr: np.ndarray, roi: tuple[float, float, float, float] | None = None,
                timestamp: float | None = None) -> VisionFrameMetrics:
        if frame_bgr is None or frame_bgr.size == 0:
            raise ValueError("Leeres Kamerabild")
        ts = time.time() if timestamp is None else _finite(timestamp,minimum=0)
        crop = self._crop(frame_bgr, roi)
        geometry=(frame_bgr.shape,_roi(roi),self.max_width)
        if self.max_width is not None and crop.shape[1] > self.max_width:
            height, width = crop.shape[:2]
            scaled_height = max(1, int(round(height * self.max_width / width)))
            if cv2 is not None:
                crop = cv2.resize(crop, (self.max_width, scaled_height),
                                  interpolation=cv2.INTER_AREA)
            else:
                # NumPy-only fallback without a mandatory OpenCV backend.
                ys = np.linspace(0, height - 1, scaled_height).astype(np.intp)
                xs = np.linspace(0, width - 1, self.max_width).astype(np.intp)
                crop = crop[ys[:, None], xs[None, :]]
        bgr = crop.astype(np.float32)
        # Perceived luma from BGR. Normalize to 0..1.
        luma = (0.0722*bgr[...,0] + 0.7152*bgr[...,1] + 0.2126*bgr[...,2]) / 255.0
        brightness = float(np.mean(luma))
        channel_clipped = np.max(bgr,axis=2) >= 250.0
        # Robust bright mask: absolute floor + relative percentile threshold.
        p88 = float(np.percentile(luma, 88.0))
        thr = max(0.14, min(0.92, p88 * 0.72))
        mask = luma >= thr
        bright_fraction = float(np.mean(mask))
        clip_support = mask | channel_clipped
        over = float(np.mean(channel_clipped[clip_support])) if np.any(clip_support) else 0.0
        bright_mean=float(np.mean(luma[mask])) if np.any(mask) else 0.0
        ambient_mean=float(np.mean(luma[~mask])) if np.any(~mask) else bright_mean
        local_contrast=max(0.0,bright_mean-ambient_mean)
        if np.any(mask):
            ys, xs = np.nonzero(mask)
            cx = float(np.mean(xs) / max(1, crop.shape[1]-1))
            cy = float(np.mean(ys) / max(1, crop.shape[0]-1))
            rgb_pixels = crop[..., ::-1][mask]
            # Median is more robust against clipped hot pixels than mean.
            rgb = tuple(int(round(v)) for v in np.median(rgb_pixels, axis=0))
        else:
            cx = cy = None
            rgb = tuple(int(round(v)) for v in np.mean(crop[..., ::-1], axis=(0,1)))

        mx = np.max(bgr, axis=2); mn = np.min(bgr, axis=2)
        sat = np.divide(mx-mn, np.maximum(mx, 1.0))
        saturation = float(np.mean(sat))

        gray = np.clip(luma*255.0, 0, 255).astype(np.uint8)
        motion = 0.0
        if self._prev_gray is not None and self._prev_gray.shape == gray.shape and self._prev_geometry==geometry:
            # Mean normalized frame delta is deliberately cheap and works even when there are
            # large beam/color changes. When OpenCV is present, use optical flow for directionless
            # motion energy; fall back to delta otherwise.
            diff = float(np.mean(np.abs(gray.astype(np.float32)-self._prev_gray.astype(np.float32))) / 255.0)
            motion = diff
            if cv2 is not None:
                try:
                    small_prev = cv2.resize(self._prev_gray, (160, 90))
                    small = cv2.resize(gray, (160, 90))
                    flow = cv2.calcOpticalFlowFarneback(small_prev, small, None, .5, 2, 13, 2, 5, 1.1, 0)
                    mag = np.sqrt(flow[...,0]**2 + flow[...,1]**2)
                    motion = float(min(1.0, 0.55*diff + 0.45*np.mean(np.clip(mag/8.0,0,1))))
                except Exception:
                    pass
        self._prev_gray = gray.copy()
        self._prev_geometry=geometry
        sharpness = 0.0
        if cv2 is not None:
            try:
                sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            except Exception:
                pass
        return VisionFrameMetrics(ts, brightness, saturation, rgb, bright_fraction, over, cx, cy,
                                  motion, sharpness, local_contrast=local_contrast,
                                  frame_clipping_fraction=float(np.mean(channel_clipped)))


class ReferenceFrameAnalyzer:
    """Measure only the light response that changed since a dark reference.

    Open-room learning cannot assume that the wall, floor or room is black.  A
    normal frame analyzer would therefore learn windows, furniture and ambient
    light together with the fixture.  This analyzer removes a median dark frame
    and the remaining global exposure/white-balance drift before measuring the
    fixture response.  No raw reference image is written to disk.
    """

    @staticmethod
    def median_reference(frames: list[np.ndarray]) -> np.ndarray:
        usable=[f for f in frames if f is not None and getattr(f,"size",0)>0]
        if not usable:
            raise ValueError("Keine Bilder fuer die Dunkelreferenz")
        shape=usable[0].shape
        if any(_frame(f).shape!=shape for f in usable):
            raise ValueError("Dunkelreferenz-Bilder haben unterschiedliche Formate")
        # Limit the stack so a slow network stream cannot create a large memory spike.
        if len(usable)>15:
            idx=np.linspace(0,len(usable)-1,15).round().astype(int)
            usable=[usable[int(i)] for i in idx]
        return np.median(np.stack(usable,axis=0).astype(np.float32),axis=0).astype(np.uint8)

    @staticmethod
    def background_stability(frames: list[np.ndarray], reference: np.ndarray,
                             roi: tuple[float,float,float,float] | None=None) -> float:
        if reference is None or not frames:
            return 0.0
        ref=FrameAnalyzer._crop(reference,roi).astype(np.float32)
        deviations=[]
        for frame in frames:
            if _frame(frame).shape!=reference.shape:
                raise ValueError("background reference format changed")
            cur=FrameAnalyzer._crop(frame,roi).astype(np.float32)
            delta=cur-ref
            # Remove a harmless global camera offset; local movement/flicker remains.
            shift=np.median(delta.reshape(-1,3),axis=0)
            residual=np.max(np.abs(delta-shift.reshape(1,1,3)),axis=2).reshape(-1)/255.0
            # A spatial median hides small but important flickering regions.
            # Average the strongest 5% of pixels instead; a lone hot pixel is
            # still diluted, while a moving patch remains readily visible.
            count=max(1,int(math.ceil(residual.size*.05)))
            tail=np.partition(residual,residual.size-count)[-count:]
            deviations.append(float(np.mean(tail)))
        if not deviations:
            return 0.0
        # Even an intermittent unstable reference frame is evidence of motion.
        return float(np.clip(1.0-max(deviations)/.05,0.0,1.0))

    @staticmethod
    def background_noise(frames: list[np.ndarray], reference: np.ndarray,
                         roi: tuple[float,float,float,float] | None=None) -> float:
        """Estimate camera/room noise from the blackout stack itself.

        Estimating noise from an illuminated frame is unsafe: a broad wash can
        cover most of the ROI and would then be mistaken for noise.  The dark
        reference stack is the only uncontaminated source for this value.
        """
        if reference is None or not frames:
            return .004
        ref=FrameAnalyzer._crop(reference,roi).astype(np.float32)
        levels=[]
        for frame in frames:
            if _frame(frame).shape!=reference.shape:
                raise ValueError("background reference format changed")
            cur=FrameAnalyzer._crop(frame,roi).astype(np.float32)
            delta=cur-ref
            shift=np.median(delta.reshape(-1,3),axis=0)
            residual=np.max(np.abs(delta-shift.reshape(1,1,3)),axis=2)/255.0
            # The 90th percentile includes sensor noise and small local flicker,
            # but ignores a few hot pixels.
            levels.append(float(np.percentile(residual,90)))
        return float(np.clip(np.median(levels) if levels else .004,.001,.25))

    @staticmethod
    def _border_shift(delta: np.ndarray) -> np.ndarray:
        """Estimate global camera drift from an outer frame border.

        The center is intentionally excluded because it is the most likely
        place for a spot beam.  Locked cameras skip this compensation entirely.
        """
        h,w=delta.shape[:2]
        by=max(1,int(round(h*.12))); bx=max(1,int(round(w*.12)))
        border=np.concatenate((
            delta[:by].reshape(-1,3), delta[max(0,h-by):].reshape(-1,3),
            delta[:, :bx].reshape(-1,3), delta[:, max(0,w-bx):].reshape(-1,3),
        ),axis=0)
        return np.median(border,axis=0) if border.size else np.zeros(3,dtype=np.float32)

    def analyze(self, frame_bgr: np.ndarray, reference_bgr: np.ndarray,
                roi: tuple[float,float,float,float] | None=None,
                timestamp: float | None=None, noise_floor: float | None=None,
                compensate_global_shift: bool=True) -> VisionFrameMetrics:
        if frame_bgr is None or reference_bgr is None or frame_bgr.size==0 or reference_bgr.size==0:
            raise ValueError("Leeres Kamera- oder Referenzbild")
        if frame_bgr.shape!=reference_bgr.shape:
            raise ValueError("Kamerabild und Dunkelreferenz haben unterschiedliche Formate")
        ts=time.time() if timestamp is None else _finite(timestamp,minimum=0)
        cur=FrameAnalyzer._crop(frame_bgr,roi).astype(np.float32)
        ref=FrameAnalyzer._crop(reference_bgr,roi).astype(np.float32)
        delta=cur-ref
        global_shift=self._border_shift(delta) if compensate_global_shift else np.zeros(3,dtype=np.float32)
        local=delta-global_shift.reshape(1,1,3)
        positive=np.clip(local,0.0,255.0)

        # BGR response luma.  Top-pixel mean remains useful for both a small spot
        # and a broad wash, unlike an ROI-wide mean that punishes a small beam.
        response_luma=(0.0722*positive[...,0]+0.7152*positive[...,1]+0.2126*positive[...,2])/255.0
        flat=response_luma.reshape(-1)
        top_n=min(flat.size,max(16,int(round(flat.size*.02))))
        if flat.size:
            top=np.partition(flat,max(0,flat.size-top_n))[flat.size-top_n:]
            brightness=float(np.mean(top))
        else:
            brightness=0.0

        abs_response=np.max(np.abs(local),axis=2)/255.0
        score=np.maximum(response_luma,abs_response*.55)
        # Prefer noise measured before the lamp was switched on.  The fallback
        # uses a low percentile so a broad Wash response is not treated as noise.
        noise=float(np.clip(_finite(noise_floor,minimum=0,maximum=1),.001,.25)) if noise_floor is not None else float(max(.001,np.percentile(abs_response,10)*1.4826))
        # 99.5 % alone can miss a small moving-head aperture (<0.5 % ROI).
        # Combining a stricter percentile with the already robust top-pixel mean
        # keeps tiny real beams while a lone hot pixel remains insignificant.
        peak=max(float(np.percentile(score,99.9)),brightness) if score.size else 0.0
        snr=float(np.clip((peak-noise)/max(.004,noise),0.0,99.0))
        threshold=max(.018,min(.45,max(noise*4.0,peak*.28)))
        raw_selected=score>=threshold
        mask=raw_selected.astype(np.uint8)
        if cv2 is not None and mask.size:
            try:
                kernel=np.ones((3,3),np.uint8)
                mask=cv2.morphologyEx(mask,cv2.MORPH_OPEN,kernel)
                mask=cv2.dilate(mask,kernel,iterations=1)
            except Exception:
                pass
        selected=mask.astype(bool)
        bright_fraction=float(np.mean(selected)) if selected.size else 0.0
        if np.any(selected):
            weights=np.where(selected,score,0.0)
            total=float(np.sum(weights))
            yy,xx=np.indices(score.shape)
            cx=float(np.sum(xx*weights)/max(total,1e-9)/max(1,score.shape[1]-1))
            cy=float(np.sum(yy*weights)/max(total,1e-9)/max(1,score.shape[0]-1))
            response_rgb=positive[...,::-1][selected]
            strengths=np.max(response_rgb,axis=1)
            strong=response_rgb[strengths>=np.percentile(strengths,35)] if len(response_rgb)>3 else response_rgb
            rgb=tuple(int(round(v)) for v in np.median(strong,axis=0))
        else:
            cx=cy=None
            rgb=(0,0,0)

        mx=np.max(positive,axis=2); mn=np.min(positive,axis=2)
        sat=np.divide(mx-mn,np.maximum(mx,1.0))
        saturation=float(np.mean(sat[selected])) if np.any(selected) else 0.0
        cur_luma=(0.0722*cur[...,0]+0.7152*cur[...,1]+0.2126*cur[...,2])/255.0
        # Any saturated sensor channel can invalidate color evidence, even when luma is low.
        over=float(np.mean(np.max(cur,axis=2)[raw_selected]>=250.0)) if np.any(raw_selected) else 0.0
        sharpness=0.0
        if cv2 is not None:
            try:
                gray=np.clip(cur_luma*255.0,0,255).astype(np.uint8)
                sharpness=float(cv2.Laplacian(gray,cv2.CV_64F).var())
            except Exception:
                pass
        return VisionFrameMetrics(ts,float(np.clip(brightness,0,1)),saturation,rgb,bright_fraction,
                                  over,cx,cy,0.0,sharpness,round(snr,3),True)


@dataclass(slots=True)
class FixtureLocationResult:
    centroid_x: float | None
    centroid_y: float | None
    bbox: tuple[float, float, float, float] | None
    confidence: float
    changed_fraction: float
    peak_change: float
    note: str = ""


def plan_fixture_locator_action(result: FixtureLocationResult, attempt: int,
                                accept_confidence: float=LOCATOR_ACCEPT_CONFIDENCE,
                                near_miss_confidence: float=LOCATOR_NEAR_MISS_CONFIDENCE) -> str:
    """Return accept, retry_full, retry_target or reject for one locator result."""
    has_local_candidate=result.bbox is not None and result.centroid_x is not None
    if has_local_candidate and float(result.confidence)>=float(accept_confidence):
        return "accept"
    if int(attempt)<2:
        return "retry_full"
    if (int(attempt)<3 and has_local_candidate and
            float(result.confidence)>=float(near_miss_confidence)):
        return "retry_target"
    return "reject"


@dataclass(frozen=True, slots=True)
class FixtureLocationCandidate:
    """One independently evaluated search area from the same OFF/ON sequence."""

    strategy: str
    source_roi: tuple[float, float, float, float]
    result: FixtureLocationResult
    suggested_roi: tuple[float, float, float, float] | None

    @property
    def screen_centroid(self) -> tuple[float | None,float | None]:
        if self.result.centroid_x is None or self.result.centroid_y is None:
            return None,None
        x0,y0,x1,y1=self.source_roi
        return (round(x0+self.result.centroid_x*(x1-x0),5),
                round(y0+self.result.centroid_y*(y1-y0),5))

    @property
    def screen_bbox(self) -> tuple[float,float,float,float] | None:
        if self.result.bbox is None:
            return None
        x0,y0,x1,y1=self.source_roi; bx0,by0,bx1,by1=self.result.bbox
        return (round(x0+bx0*(x1-x0),5),round(y0+by0*(y1-y0),5),
                round(x0+bx1*(x1-x0),5),round(y0+by1*(y1-y0),5))


class FixtureLocator:
    """Locate a fixture/light response by comparing controlled OFF and ON frames.

    This is intentionally different from ``FrameAnalyzer``. A bright table, window or
    floor can dominate an absolute frame; controlled temporal differencing asks the
    much more useful question: *what changed when this exact fixture was switched on?*
    It therefore also works when the camera sees the luminous aperture of a moving
    head standing on the floor rather than a projected beam on a wall.
    """

    def __init__(self, roi: tuple[float,float,float,float] = (0,0,1,1), max_width: int = 360):
        self.roi=_roi(roi) or (0.,0.,1.,1.); self.max_width=max(96,int(max_width))
        self._source_shape=None
        self._source_roi=self.roi
        self._off_sum: np.ndarray | None=None; self._on_sum: np.ndarray | None=None
        self._off_n=0; self._on_n=0

    def _prepare(self, frame: np.ndarray) -> np.ndarray:
        frame=_frame(frame)
        if self.roi!=self._source_roi:
            raise ValueError("locator ROI changed; start a new locator")
        if self._source_shape is None:
            self._source_shape=frame.shape
        elif frame.shape!=self._source_shape:
            raise ValueError("locator frame format changed; start a new locator")
        crop=FrameAnalyzer._crop(frame,self.roi)
        h,w=crop.shape[:2]
        if w>self.max_width:
            scale=self.max_width/max(1,w); nh=max(1,int(round(h*scale)))
            if cv2 is not None: crop=cv2.resize(crop,(self.max_width,nh),interpolation=cv2.INTER_AREA)
            else:
                step=max(1,int(round(w/self.max_width))); crop=crop[::step,::step]
        return crop.astype(np.float32)

    def add_off(self, frame: np.ndarray) -> None:
        x=self._prepare(frame)
        if self._off_sum is None or self._off_sum.shape!=x.shape:
            self._off_sum=np.zeros_like(x,dtype=np.float32); self._off_n=0
        self._off_sum += x; self._off_n += 1

    def add_on(self, frame: np.ndarray) -> None:
        x=self._prepare(frame)
        if self._on_sum is None or self._on_sum.shape!=x.shape:
            self._on_sum=np.zeros_like(x,dtype=np.float32); self._on_n=0
        self._on_sum += x; self._on_n += 1

    def result(self) -> FixtureLocationResult:
        if self._off_n<2 or self._on_n<2 or self._off_sum is None or self._on_sum is None:
            return FixtureLocationResult(None,None,None,0.0,0.0,0.0,"Zu wenige OFF/ON-Bilder")
        off=self._off_sum/self._off_n; on=self._on_sum/self._on_n
        delta=on-off
        # Remove global exposure/white-balance shift. Auto-exposure can change the
        # whole image when a lamp turns on; the fixture itself is a local residual.
        global_shift=np.median(delta.reshape(-1,3),axis=0)
        local=delta-global_shift.reshape(1,1,3)
        # Positive light response is most useful, but color-wheel changes may also
        # create strong chromatic deltas. Mix both conservatively.
        pos=np.maximum(local,0.0)
        score=(0.55*np.max(np.abs(local),axis=2)+0.45*np.max(pos,axis=2))/255.0
        peak=float(np.percentile(score,99.8))
        if peak < .025:
            return FixtureLocationResult(None,None,None,0.0,0.0,peak,"Keine deutliche lokale Lichtänderung erkannt")
        # Relative threshold tied to the actual blink amplitude, with a hard noise floor.
        thr=max(.025,min(.35,peak*.34))
        mask=(score>=thr).astype(np.uint8)
        if cv2 is not None:
            try:
                k=np.ones((3,3),np.uint8)
                mask=cv2.morphologyEx(mask,cv2.MORPH_OPEN,k)
                mask=cv2.dilate(mask,k,iterations=1)
            except Exception: pass
        h,w=mask.shape
        chosen=None
        if cv2 is not None:
            try:
                n,labels,stats,cents=cv2.connectedComponentsWithStats(mask,8)
                best_score=-1.0
                for lab in range(1,n):
                    x,y,bw,bh,area=[int(v) for v in stats[lab]]
                    frac=area/max(1,h*w)
                    if area<3 or frac>.55: continue
                    component=(labels==lab)
                    strength=float(np.sum(score[component]))
                    # Prefer compact strong changes; this favors a fixture lens over
                    # a broad auto-exposure shift while still allowing projected beams.
                    merit=strength/max(1.0,area**0.35)
                    if merit>best_score:
                        best_score=merit; chosen=(component,(x,y,x+bw,y+bh),area)
            except Exception:
                chosen=None
        if chosen is None:
            component=mask.astype(bool)
            if not np.any(component):
                return FixtureLocationResult(None,None,None,0.0,0.0,peak,"Änderung zu klein/zerstreut")
            ys,xs=np.nonzero(component); chosen=(component,(int(xs.min()),int(ys.min()),int(xs.max()+1),int(ys.max()+1)),len(xs))
        component,bbox_px,area=chosen
        weights=np.where(component,score,0.0); total=float(np.sum(weights))
        if total<=1e-9:
            ys,xs=np.nonzero(component); cx=float(np.mean(xs)); cy=float(np.mean(ys))
        else:
            yy,xx=np.indices(score.shape); cx=float(np.sum(xx*weights)/total); cy=float(np.sum(yy*weights)/total)
        cxn=cx/max(1,w-1); cyn=cy/max(1,h-1)
        x0,y0,x1,y1=bbox_px; bbox=(x0/max(1,w),y0/max(1,h),x1/max(1,w),y1/max(1,h))
        frac=float(area/max(1,h*w))
        local_strength=float(np.mean(score[component])) if np.any(component) else 0.0
        # Confidence rewards a strong localized response and enough samples, while
        # not punishing a tiny moving-head aperture just because it covers few pixels.
        sample_q=min(1.0,min(self._off_n,self._on_n)/6.0)
        conf=float(np.clip((peak*.95 + local_strength*.75)*sample_q*2.1,0,1))
        note="Lampe/Lichtreaktion per OFF↔ON-Differenz erkannt"
        if frac>.20: note += "; sehr große Änderung – eventuell projizierter Beam oder Auto-Exposure"
        return FixtureLocationResult(round(cxn,5),round(cyn,5),tuple(round(v,5) for v in bbox),round(conf,3),round(frac,5),round(peak,4),note)

    def suggested_roi(self, padding: float=.07) -> tuple[float,float,float,float] | None:
        r=self.result()
        if r.bbox is None: return None
        rx0,ry0,rx1,ry1=self.roi; bx0,by0,bx1,by1=r.bbox
        # Convert result-relative bbox back into full-image normalized coordinates.
        w=rx1-rx0; h=ry1-ry0
        x0=rx0+bx0*w; x1=rx0+bx1*w; y0=ry0+by0*h; y1=ry0+by1*h
        pad=max(.02,float(padding))
        return (max(0.0,x0-pad),max(0.0,y0-pad),min(1.0,x1+pad),min(1.0,y1+pad))

    def dataset_images(self) -> tuple[np.ndarray,np.ndarray,np.ndarray] | None:
        """Return compact OFF, ON and derived difference images for training.

        The locator already downsizes and crops frames before accumulating them,
        so this never exposes a continuous raw-video stream. The third image is
        an amplified absolute difference and is useful for later detector work.
        """
        if self._off_n<2 or self._on_n<2 or self._off_sum is None or self._on_sum is None:
            return None
        off=np.clip(self._off_sum/self._off_n,0,255).astype(np.uint8)
        on=np.clip(self._on_sum/self._on_n,0,255).astype(np.uint8)
        delta=np.abs(on.astype(np.int16)-off.astype(np.int16)).astype(np.float32)
        scale=255.0/max(12.0,float(np.percentile(delta,99.7)))
        diff=np.clip(delta*scale,0,255).astype(np.uint8)
        return off,on,diff


class FixtureLocatorBank:
    """Evaluate several ROIs in parallel without producing extra DMX flashes.

    A full-frame candidate notices moved fixtures while a previously learned
    region keeps tiny apertures and narrow beams measurable. All candidates see
    the exact same captured OFF/ON frames, so choosing the strongest local
    response does not add lamp wear or extend the active test sequence.
    """

    def __init__(self, candidates: list[tuple[str,tuple[float,float,float,float]]],
                 max_width: int=360):
        self._locators: list[tuple[str,tuple[float,float,float,float],FixtureLocator]]=[]
        seen: set[tuple[float,float,float,float]]=set()
        for strategy,roi in candidates:
            clean=tuple(float(v) for v in roi)
            if len(clean)!=4 or clean in seen:
                continue
            seen.add(clean)
            self._locators.append((str(strategy),clean,FixtureLocator(clean,max_width=max_width)))
        if not self._locators:
            roi=(0.0,0.0,1.0,1.0)
            self._locators.append(("full_frame",roi,FixtureLocator(roi,max_width=max_width)))

    @property
    def candidate_count(self) -> int:
        return len(self._locators)

    def add_off(self, frame: np.ndarray) -> None:
        for _,_,locator in self._locators:
            locator.add_off(frame)

    def add_on(self, frame: np.ndarray) -> None:
        for _,_,locator in self._locators:
            locator.add_on(frame)

    def evaluate(self) -> list[FixtureLocationCandidate]:
        out=[]
        for strategy,roi,locator in self._locators:
            result=locator.result()
            out.append(FixtureLocationCandidate(strategy,roi,result,locator.suggested_roi()))
        return out

    @staticmethod
    def best(candidates: list[FixtureLocationCandidate]) -> FixtureLocationCandidate:
        if not candidates:
            raise ValueError("Keine Suchbereiche vorhanden")
        return max(candidates,key=lambda x:(float(x.result.confidence),
                                             float(x.result.peak_change),
                                             float(x.result.changed_fraction)))

    def dataset_images(self, strategy: str | None=None) -> tuple[np.ndarray,np.ndarray,np.ndarray] | None:
        if strategy is not None:
            for label,_,locator in self._locators:
                if label==strategy:
                    return locator.dataset_images()
        return self._locators[0][2].dataset_images()


class FixtureLearner:
    """Derive conservative fixture observations from labeled camera samples."""

    def __init__(self, fixture: str, profile: str, camera_index: int | str,
                 roi: tuple[float,float,float,float], learning_mode: str="open",
                 camera_locked: bool=False, expected_color: bool=True,
                 expected_pan: bool=False, expected_tilt: bool=False):
        self.fixture = fixture
        self.profile = profile
        self.camera_index = camera_index
        self.roi = _roi(roi) or (0.,0.,1.,1.)
        self.learning_mode = learning_mode
        if any(type(value) is not bool for value in (camera_locked,expected_color,expected_pan,expected_tilt)):
            raise ValueError("camera lock and expected capabilities require explicit booleans")
        self.camera_locked = camera_locked
        self.expected_color = expected_color
        self.expected_pan = expected_pan
        self.expected_tilt = expected_tilt
        self.background_stability: float | None = None
        self.samples: dict[str, list[VisionFrameMetrics]] = {}
        self.response_times_ms: list[float] = []
        self.movement_probes: list[MovementProbePlan] = []

    def set_environment(self, background_stability: float | None=None) -> None:
        if background_stability is None:
            self.background_stability=None
        else:
            self.background_stability=_finite(background_stability,minimum=0,maximum=1)

    def set_camera_locked(self, locked: bool) -> None:
        if type(locked) is not bool:
            raise ValueError("camera lock must be an explicit boolean")
        self.camera_locked=locked

    def add_response_time(self, ms: float) -> None:
        if 20.0 <= float(ms) <= 5000.0:
            self.response_times_ms.append(float(ms))

    def add(self, label: str, metric: VisionFrameMetrics) -> None:
        self.samples.setdefault(label, []).append(replace(_metrics(metric),dominant_rgb=tuple(metric.dominant_rgb)))

    def register_movement_probe(self, probe: MovementProbePlan) -> None:
        if probe.axis not in ("pan","tilt"):
            raise ValueError("Bewegungsprobe muss Pan oder Tilt verwenden")
        self.movement_probes.append(probe)

    def _mean(self, label: str, attr: str) -> float | None:
        vals=[getattr(m,attr) for m in self.samples.get(label,[]) if getattr(m,attr) is not None]
        return float(np.mean(vals)) if vals else None

    def _rgb(self, label: str) -> tuple[int,int,int] | None:
        vals=[m.dominant_rgb for m in self.samples.get(label,[])]
        if not vals: return None
        arr=np.array(vals,float)
        return tuple(int(round(v)) for v in np.mean(arr,axis=0))

    @staticmethod
    def _screen_direction(dx: float, dy: float) -> str:
        if math.hypot(dx,dy)<=MIN_VISIBLE_AXIS_SPAN:
            return "unknown"
        if abs(dx)>=abs(dy):
            return "right" if dx>0 else "left"
        return "down" if dy>0 else "up"

    def _movement_candidates(self, axis: str) -> list[dict[str,Any]]:
        probes=[p for p in self.movement_probes if p.axis==axis]
        if not probes:
            # Compatibility with sessions/tests created before the adaptive
            # probe planner was introduced.
            low_label,high_label=(("pan_left","pan_right") if axis=="pan"
                                  else ("tilt_low","tilt_high"))
            if low_label in self.samples or high_label in self.samples:
                probes=[MovementProbePlan(
                    axis,"legacy",low_label,high_label,.2,.8,.5,.4,0.0,1.0,.5,0.0,
                )]
        candidates=[]
        for probe in probes:
            lx=self._mean(probe.low_label,"centroid_x"); ly=self._mean(probe.low_label,"centroid_y")
            hx=self._mean(probe.high_label,"centroid_x"); hy=self._mean(probe.high_label,"centroid_y")
            complete=all(v is not None for v in (lx,ly,hx,hy))
            dx=float(hx-lx) if complete else 0.0
            dy=float(hy-ly) if complete else 0.0
            span=float(math.hypot(dx,dy))
            endpoints=(self.samples.get(probe.low_label,[]),self.samples.get(probe.high_label,[]))
            metrics=endpoints[0]+endpoints[1]
            endpoint_snr=[]
            endpoint_over=[]
            for samples in endpoints:
                values=[float(m.signal_to_noise) for m in samples if m.reference_used]
                endpoint_snr.append(float(np.median(values)) if values else 0.0)
                endpoint_over.append(float(np.mean([m.overexposed_fraction for m in samples])) if samples else 1.0)
            mean_snr=float(np.median([float(m.signal_to_noise) for m in metrics])) if metrics else 0.0
            min_endpoint_snr=min(endpoint_snr)
            over=max(endpoint_over)
            # A large apparent displacement cannot repair missing signal on
            # one endpoint. The conservative endpoint value ranks candidates.
            signal_weight=max(.25,min(1.0,min_endpoint_snr/6.0)) if metrics else .0
            score=span*signal_weight*max(.05,1.0-min(1.0,over))
            candidates.append({
                "strategy":probe.strategy,
                "low_label":probe.low_label,
                "high_label":probe.high_label,
                "low_position":round(probe.low_position,5),
                "high_position":round(probe.high_position,5),
                "orthogonal_position":round(probe.orthogonal_position,5),
                "intensity":round(probe.intensity,3),
                "angular_span_deg":round(probe.angular_span_deg,2),
                "dx":round(dx,5),"dy":round(dy,5),
                "span_px":round(span*1000.0,2),
                "mean_snr":round(mean_snr,2),
                "min_endpoint_snr":round(min_endpoint_snr,2),
                "overexposed_fraction":round(over,4),
                "visible":bool(complete and span>MIN_VISIBLE_AXIS_SPAN and min_endpoint_snr>=3.0 and over<=.20),
                "score":round(score,6),
                "selected":False,
            })
        if candidates:
            selected=max(candidates,key=lambda item:(bool(item["visible"]),float(item["score"]),float(item["span_px"])))
            selected["selected"]=True
        return candidates

    def result(self) -> VisionCalibrationResult:
        notes=[]
        b0=self._mean("blackout","brightness") or 0.0
        b20=self._mean("white20","brightness"); b50=self._mean("white50","brightness"); b80=self._mean("white80","brightness")
        b20=None if b20 is None else max(0.0,b20-b0)
        b50=None if b50 is None else max(0.0,b50-b0)
        b80=None if b80 is None else max(0.0,b80-b0)
        bright_samples={}
        for label,val in (("20%",b20),("50%",b50),("80%",b80)):
            if val is not None: bright_samples[label]=round(val,5)
        gamma=None
        brightness_monotonic=bool(b20 is not None and b50 is not None and b80 is not None and b20+.006<b50 and b50+.006<b80)
        pts=[]
        for x,y in ((.2,b20),(.5,b50),(.8,b80)):
            if y is not None and y>1e-4: pts.append((x,y))
        if len(pts)>=2:
            # Fit log(response) = intercept + gamma * log(dimmer).
            # The intercept removes arbitrary camera/fixture scale; the largest
            # measured dimmer setting need not be the 100% reference.
            lx=np.log([x for x,_ in pts]); ly=np.log([y for _,y in pts])
            centered=lx-np.mean(lx)
            slope=float(np.dot(centered,ly-np.mean(ly))/np.dot(centered,centered))
            if math.isfinite(slope) and slope>0:
                gamma=float(np.clip(slope,0.25,5.0))
        colors={}
        for label in ("red","green","blue","white50"):
            rgb=self._rgb(label)
            if rgb is not None: colors[label]=rgb
        color_checks=[]
        for label,index in (("red",0),("green",1),("blue",2)):
            rgb=colors.get(label)
            if rgb is None: continue
            other=max(rgb[(index+1)%3],rgb[(index+2)%3])
            color_checks.append(bool(rgb[index]>=35 and rgb[index]>=other+12))
        color_accuracy=(sum(color_checks)/len(color_checks)) if color_checks else None

        pan_candidates=self._movement_candidates("pan")
        tilt_candidates=self._movement_candidates("tilt")
        pan_best=next((x for x in pan_candidates if x.get("selected")),None)
        tilt_best=next((x for x in tilt_candidates if x.get("selected")),None)
        pan_dx=float((pan_best or {}).get("dx",0.0)); pan_dy=float((pan_best or {}).get("dy",0.0))
        tilt_dx=float((tilt_best or {}).get("dx",0.0)); tilt_dy=float((tilt_best or {}).get("dy",0.0))
        pan_span=float((pan_best or {}).get("span_px",0.0)); tilt_span=float((tilt_best or {}).get("span_px",0.0))
        pan_dir=self._screen_direction(pan_dx,pan_dy)
        tilt_dir=self._screen_direction(tilt_dx,tilt_dy)
        pan_visible=bool((pan_best or {}).get("visible",False))
        tilt_visible=bool((tilt_best or {}).get("visible",False))

        # Confidence is evidence based. Auto-exposure clipping and too-small centroid movement lower it.
        evidence=0.0
        evidence += 0.24 if brightness_monotonic else 0.05*len(bright_samples)
        if color_accuracy is not None:
            evidence += 0.24*color_accuracy
        evidence += 0.18 if pan_dir!="unknown" else 0.0
        evidence += 0.18 if tilt_dir!="unknown" else 0.0
        allm=[m for seq in self.samples.values() for m in seq]
        over=max(float(np.mean([m.overexposed_fraction for m in seq])) for seq in self.samples.values() if seq) if allm else 1.0
        evidence += 0.16*max(0.0,1.0-min(1.0,over*4.0))
        response_metrics=[m for label,seq in self.samples.items() if label!="blackout" for m in seq]
        reference_used=bool(response_metrics and all(sum(m.reference_used for m in seq)>=math.ceil(len(seq)*.8) for label,seq in self.samples.items() if label!="blackout" and seq))
        required_labels=("white20","white50","white80")+(("red","green","blue") if self.expected_color else ())
        stage_snr=[]
        for label in required_labels:
            values=[m.signal_to_noise for m in self.samples.get(label,()) if m.reference_used]
            if values:
                stage_snr.append(float(np.median(values)))
        # A strong stage cannot compensate for a weak or missing required
        # measurement. Optional failed movement candidates remain separate.
        snr=min(stage_snr) if len(stage_snr)==len(required_labels) else None
        if reference_used:
            evidence += .08
        if snr is not None:
            evidence += .08*float(np.clip(snr/8.0,0.0,1.0))
        if self.background_stability is not None:
            evidence += .06*self.background_stability
        if over>.08: notes.append("Viele Pixel waren überbelichtet; Kamera-Exposure möglichst sperren/reduzieren.")
        if len(bright_samples)>=3 and not brightness_monotonic: notes.append("Gemessene Helligkeit stieg bei 20/50/80 Prozent nicht eindeutig an.")
        if color_accuracy is not None and color_accuracy<.67: notes.append("Rot, Grün und Blau waren im Kamerabild nicht sicher unterscheidbar; Profilzuordnung oder Belichtung prüfen.")
        if not reference_used: notes.append("Dunkelreferenz wurde nicht sicher verwendet; dieser Lauf verbessert das Langzeitmodell nicht.")
        if snr is None or snr<3.0: notes.append("Lichtsignal war im Verhältnis zum Bildrauschen zu schwach.")
        if self.background_stability is not None and self.background_stability<.60: notes.append("Hintergrund war während der Dunkelreferenz unruhig; Kamera, Tageslicht oder Personenbewegung prüfen.")
        if not self.camera_locked: notes.append("Kameraeinstellungen waren nicht nachweislich fixiert; Ergebnis bleibt als offener Testlauf markiert.")
        if not pan_visible and (self.expected_pan or pan_candidates): notes.append("Pan-Bewegung im Messbereich zu klein, zu verrauscht oder Beam/Kopf nicht sicher erkannt.")
        if not tilt_visible and (self.expected_tilt or tilt_candidates): notes.append("Tilt-Bewegung im Messbereich zu klein, zu verrauscht oder Beam/Kopf nicht sicher erkannt.")
        if gamma is None: notes.append("Dimmkurve konnte nicht zuverlässig geschätzt werden.")
        response=float(np.median(self.response_times_ms)) if self.response_times_ms else None
        confidence=round(float(np.clip(evidence,0,1)),3)
        stable=self.background_stability is not None and self.background_stability>=.60
        brightness_ok=bool(self.samples.get("blackout")) and brightness_monotonic
        color_ok=(not self.expected_color) or (len(color_checks)==3 and color_accuracy is not None and color_accuracy>=.67)
        expected_axes=[]
        if self.expected_pan: expected_axes.append("pan")
        if self.expected_tilt: expected_axes.append("tilt")
        movement_complete=((not self.expected_pan or pan_visible) and
                           (not self.expected_tilt or tilt_visible))
        quality_checks={
            "confidence_at_least_0_55":confidence>=.55,
            "dark_reference_used":reference_used,
            "camera_locked":self.camera_locked,
            "background_stable":stable,
            "brightness_progression_plausible":brightness_ok,
            "colors_distinguishable":color_ok,
            "signal_to_noise_at_least_3":snr is not None and snr>=3.0,
            "overexposed_fraction_at_most_0_12":over<=.12,
        }
        if self.expected_pan: quality_checks["pan_motion_visible"]=pan_visible
        if self.expected_tilt: quality_checks["tilt_motion_visible"]=tilt_visible
        rejection_labels={
            "confidence_at_least_0_55":"Konfidenz unter 55 %",
            "dark_reference_used":"Dunkelreferenz nicht sicher verwendet",
            "camera_locked":"Kameraeinstellungen nicht nachweislich fixiert",
            "background_stable":"Hintergrund während der Dunkelreferenz zu unruhig",
            "brightness_progression_plausible":"Helligkeitsstufen 20/50/80 % nicht plausibel",
            "colors_distinguishable":"Rot, Grün und Blau nicht sicher unterscheidbar",
            "signal_to_noise_at_least_3":"Signal/Rauschen unter 3,0",
            "overexposed_fraction_at_most_0_12":"Überbelichtete Lichtfläche über 12 %",
            "pan_motion_visible":"Pan-Bewegung nicht sicher im Kamerabild erkannt",
            "tilt_motion_visible":"Tilt-Bewegung nicht sicher im Kamerabild erkannt",
        }
        rejection_reasons=[rejection_labels[key] for key,passed in quality_checks.items() if not passed]
        accepted=all(quality_checks.values())
        return VisionCalibrationResult(
            fixture=self.fixture, profile=self.profile, created_at=time.time(), camera_index=self.camera_index,
            roi=self.roi, confidence=confidence, brightness_gamma=round(gamma,3) if gamma else None,
            brightness_samples=bright_samples, color_samples=colors,
            pan_screen_direction=pan_dir, tilt_screen_direction=tilt_dir,
            pan_span_px=round(pan_span,2), tilt_span_px=round(tilt_span,2),
            pan_screen_vector=(round(pan_dx,5),round(pan_dy,5)) if pan_best else None,
            tilt_screen_vector=(round(tilt_dx,5),round(tilt_dy,5)) if tilt_best else None,
            pan_probe_strategy=str((pan_best or {}).get("strategy","") or ""),
            tilt_probe_strategy=str((tilt_best or {}).get("strategy","") or ""),
            pan_probe_candidates=pan_candidates,tilt_probe_candidates=tilt_candidates,
            expected_motion_axes=expected_axes,movement_quality_complete=movement_complete,
            response_time_ms=round(response,1) if response is not None else None,
            learning_mode=self.learning_mode, reference_used=reference_used, camera_locked=self.camera_locked,
            background_stability=round(self.background_stability,3) if self.background_stability is not None else None,
            signal_to_noise=round(snr,2) if snr is not None else None,
            overexposed_fraction=round(over,4),
            brightness_monotonic=brightness_monotonic,
            color_accuracy=round(color_accuracy,3) if color_accuracy is not None else None,
            accepted_for_learning=accepted, quality_checks=quality_checks,
            rejection_reasons=rejection_reasons, notes=notes)


class ShowObserver:
    """Collect visual quality metrics from a complete lighting show without changing DMX."""

    def __init__(self):
        self.frames: list[VisionFrameMetrics] = []
        self.beats: list[tuple[float,bool]] = []
        self.scene_labels: list[str] = []

    def add(self, metric: VisionFrameMetrics, beat: bool=False, scene: str="") -> None:
        _metrics(metric)
        if self.frames and metric.timestamp <= self.frames[-1].timestamp:
            raise ValueError("show observations must be strictly chronological")
        self.frames.append(replace(metric,dominant_rgb=tuple(metric.dominant_rgb)))
        self.beats.append((metric.timestamp,bool(beat)))
        self.scene_labels.append(scene or "")

    def summary(self) -> dict[str, Any]:
        if not self.frames:
            return {"frames":0,"score":0.0}
        b=np.array([x.brightness for x in self.frames],float)
        sat=np.array([x.saturation for x in self.frames],float)
        motion=np.array([x.motion for x in self.frames],float)
        over=np.array([x.overexposed_fraction for x in self.frames],float)
        cover=np.array([x.bright_fraction for x in self.frames],float)
        t=np.array([x.timestamp for x in self.frames],float)
        dur=max(1e-3,float(t[-1]-t[0]))
        # Large brightness derivative gives a camera-observed flash count. Debounce 120 ms.
        db=np.diff(b,prepend=b[0])
        flash_idx=np.where(np.abs(db)>.18)[0]
        flashes=[]; last=-999.0
        for i in flash_idx:
            if t[i]-last>.12:
                flashes.append(float(t[i])); last=float(t[i])
        flash_per_min=len(flashes)/dur*60.0
        # Approximate visual beat alignment: fraction of large positive changes close to reported audio beats.
        beat_times=[ts for ts,isbeat in self.beats if isbeat]
        accents=[float(t[i]) for i in np.where(db>.10)[0]]
        aligned=0
        for a in accents:
            if any(abs(a-bt)<=.12 for bt in beat_times): aligned+=1
        alignment=(aligned/len(accents)) if accents else None
        rgbs=np.array([x.dominant_rgb for x in self.frames],float)/255.0
        color_var=float(np.mean(np.std(rgbs,axis=0))) if len(rgbs)>1 else 0.0
        # Generic visual-health score only. Artistic preference remains in Taste/Teacher layers.
        penalties=0.0
        penalties += min(18.0,float(np.mean(over))*180.0)
        penalties += 8.0 if float(np.mean(cover))<.015 else 0.0
        penalties += min(8.0,max(0.0,flash_per_min-90.0)/15.0)
        score=max(0.0,100.0-penalties)
        return {
            "frames":len(self.frames),"duration_s":round(dur,2),"score":round(score,1),
            "brightness_mean":round(float(np.mean(b)),4),"brightness_p95":round(float(np.percentile(b,95)),4),
            "saturation_mean":round(float(np.mean(sat)),4),"motion_mean":round(float(np.mean(motion)),4),
            "motion_p95":round(float(np.percentile(motion,95)),4),"coverage_mean":round(float(np.mean(cover)),4),
            "overexposed_mean":round(float(np.mean(over)),4),"visual_flashes_per_min":round(flash_per_min,2),
            "beat_alignment":None if alignment is None else round(float(alignment),3),"color_variation":round(color_var,4),
            "scenes":sorted(set(x for x in self.scene_labels if x)),
        }


# Original desktop UI import contract; device access is explicit only.
from .camera_capture import camera_available, discover_cameras, open_camera
