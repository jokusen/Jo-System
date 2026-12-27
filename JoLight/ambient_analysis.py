"""JoLight's existing Hue ambient-image analysis and virtual scene planner.

For explicitly supplied, comparable saved image pairs and virtual scene
descriptors only. No acquisition, calibration, Hue connection or lamp output.
"""
from __future__ import annotations
import argparse
from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import stat
import sys
from typing import Any, Iterable

import numpy as np

DEFAULT_PROBE_LEVELS = (3, 5, 8, 12, 15)
MAX_AMBIENT_PERCENT = 15
MAX_PIXELS = 2_100_000

@dataclass(frozen=True, slots=True)
class HueLight:
    light_id: str
    name: str
    reachable: bool
    light_type: str = ""
    model_id: str = ""
    manufacturer: str = ""
    supports_color: bool = False
    supports_temperature: bool = False


@dataclass(frozen=True, slots=True)
class AmbientInfluence:
    light_id: str
    name: str
    requested_percent: int
    recommended_percent: int
    visible: bool
    coverage: float
    signal: float
    overexposed_fraction: float
    changed_overexposed_fraction: float
    centroid_x: float | None
    centroid_y: float | None
    suggested_roi: tuple[float,float,float,float] | None
    noise_floor: float
    decision: str

    def to_dict(self) -> dict[str,Any]:
        value=asdict(self)
        if self.suggested_roi is not None:value["suggested_roi"]=list(self.suggested_roi)
        return value


@dataclass(frozen=True, slots=True)
class AmbientScene:
    name: str
    states: dict[str,dict[str,Any]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AmbientSeparabilityAssessment:
    separable: bool
    visible_lights: int
    spread_x: float
    group_gap_x: float
    separation_score: float
    reason: str

    def to_dict(self) -> dict[str,Any]:
        return asdict(self)


def analyze_ambient_influence(off_frame: Any, on_frame: Any, light: HueLight,
                              requested_percent: int) -> AmbientInfluence:
    """Measure one lamp's camera footprint without depending on OpenCV."""
    off=_validate_frame(off_frame); on=_validate_frame(on_frame)
    _validate_light(light)
    if type(requested_percent) is not int or not 1<=requested_percent<=MAX_AMBIENT_PERCENT:
        raise ValueError("Ungültige virtuelle Teststufe")
    if off.shape!=on.shape:
        raise ValueError("OFF- und ON-Bild müssen gleich große Farbbilder sein")
    off_i=off[...,:3].astype(np.int16); on_i=on[...,:3].astype(np.int16)
    delta=np.max(np.abs(on_i-off_i),axis=2).astype(np.float32)
    base=float(np.median(delta)); mad=float(np.median(np.abs(delta-base)))
    upper=float(np.quantile(delta,.75))
    # A ceiling lamp can change almost the complete image. A pure
    # median-plus-MAD threshold would then mistake that useful diffuse signal
    # for a global shift and reject every pixel. The percentile cap keeps broad
    # illumination measurable while the hard floor still rejects sensor noise.
    threshold=max(10.0,min(base+6.0*max(1.0,mad),max(10.0,upper*.65)))
    mask=delta>=threshold
    pixels=int(mask.sum()); total=max(1,int(mask.size))
    coverage=float(pixels/total)
    signal=float(delta[mask].mean()/255.0) if pixels else 0.0
    off_clipped=np.max(off_i,axis=2)>=250
    clipped=np.max(on_i,axis=2)>=250
    newly_clipped=clipped & ~off_clipped
    over=float(clipped.mean())
    new_over=float(newly_clipped.mean())
    changed_over=float(newly_clipped[mask].mean()) if pixels else 0.0
    visible=bool(coverage>=0.00025 and signal>=0.045)
    cx=cy=None; roi=None
    if pixels:
        ys,xs=np.nonzero(mask); weights=np.maximum(1.0,delta[mask]-threshold+1.0)
        cx=float(np.average(xs,weights=weights)/max(1,on.shape[1]-1))
        cy=float(np.average(ys,weights=weights)/max(1,on.shape[0]-1))
        x0,x1=np.quantile(xs,[.02,.98]); y0,y1=np.quantile(ys,[.02,.98])
        pad_x=max(4.0,(x1-x0)*.12); pad_y=max(4.0,(y1-y0)*.12)
        roi=(max(0.0,float((x0-pad_x)/on.shape[1])),max(0.0,float((y0-pad_y)/on.shape[0])),
             min(1.0,float((x1+pad_x)/on.shape[1])),min(1.0,float((y1+pad_y)/on.shape[0])))
    pct=requested_percent
    if changed_over>.22 or new_over>.015:
        recommended=max(1,min(pct,3)); decision="Überbelichtung – auf sehr niedrige Testhelligkeit begrenzt"
    elif visible:
        recommended=pct; decision="Heuristisch sichtbare Bildänderung"
    else:
        higher=next((value for value in DEFAULT_PROBE_LEVELS if value>pct),pct)
        recommended=min(MAX_AMBIENT_PERCENT,higher)
        decision=("Signal zu schwach – nächste niedrige Helligkeitsstufe prüfen"
                  if recommended>pct else "Bei maximaler Testhelligkeit nicht sicher sichtbar")
    return AmbientInfluence(
        light_id=light.light_id,name=light.name,requested_percent=pct,
        recommended_percent=recommended,visible=visible,coverage=round(coverage,6),
        signal=round(signal,5),overexposed_fraction=round(over,6),
        changed_overexposed_fraction=round(changed_over,6),centroid_x=None if cx is None else round(cx,5),
        centroid_y=None if cy is None else round(cy,5),suggested_roi=roi,
        noise_floor=round(threshold/255.0,5),decision=decision,
    )


def should_retry_probe(result: AmbientInfluence) -> bool:
    return bool(not result.visible and result.recommended_percent>result.requested_percent)


def assess_ambient_separability(influences: Iterable[AmbientInfluence]) -> AmbientSeparabilityAssessment:
    """Decide whether left/right scenes describe spatially distinct lamp effects.

    A diffuse ceiling lamp can be clearly camera-visible while changing almost
    the entire image.  Such lamps are useful for robustness tests, but their
    nearly identical centroids must not be advertised as individually located.
    """
    items=_checked_influences(influences)
    points=sorted(float(item.centroid_x) for item in items.values()
                  if item.visible and item.centroid_x is not None)
    count=len(points)
    if count<2:
        return AmbientSeparabilityAssessment(False,count,0.0,0.0,0.0,
                                               "Zu wenige räumlich messbare Lampenwirkungen")
    split=max(1,count//2); left=points[:split]; right=points[split:]
    if not right:
        return AmbientSeparabilityAssessment(False,count,0.0,0.0,0.0,
                                               "Keine zweite räumliche Lampengruppe")
    spread=max(points)-min(points)
    gap=(sum(right)/len(right))-(sum(left)/len(left))
    def group_spread(values: list[float]) -> float:
        mean=sum(values)/len(values)
        return (sum((value-mean)**2 for value in values)/len(values))**.5
    within=max(group_spread(left),group_spread(right),.02)
    score=gap/within
    separable=bool(spread>=.18 and gap>=.12 and score>=1.5)
    reason=("Linke und rechte Lampenwirkung im Kamerabild ausreichend getrennt"
            if separable else
            "Lampen verändern das Bild, sind räumlich aber noch nicht sicher voneinander trennbar")
    return AmbientSeparabilityAssessment(
        separable,count,round(spread,5),round(gap,5),round(score,3),reason,
    )


class AmbientScenarioPlanner:
    """Create a compact, deterministic robustness set from camera-mapped lights."""
    def __init__(self, lights: Iterable[HueLight], influences: Iterable[AmbientInfluence]):
        all_lights={}
        for item in lights:
            _validate_light(item)
            if item.light_id in all_lights or len(all_lights)>=256:
                raise ValueError("Doppelte oder zu viele virtuelle Lampen")
            all_lights[item.light_id]=item
        checked=_checked_influences(influences)
        if set(checked)-set(all_lights):
            raise ValueError("Unbekannte Lampenzuordnung")
        self.lights={key:item for key,item in all_lights.items() if item.reachable}
        self.influences={key:item for key,item in checked.items() if key in self.lights}
        mapped=sorted(self.lights, key=lambda light_id:(
            self.influences.get(light_id).centroid_x
            if self.influences.get(light_id) and self.influences[light_id].centroid_x is not None else 2.0,
            light_id,
        ))
        self.order=mapped
        self.spatial_order=[key for key in mapped if key in self.influences and self.influences[key].visible and self.influences[key].centroid_x is not None]
        self.separability=assess_ambient_separability(self.influences.values())
        self.scenes=self._build()

    def _safe(self, light_id: str, ceiling: int=8) -> int:
        influence=self.influences.get(light_id)
        value=influence.recommended_percent if influence else 3
        return max(1,min(MAX_AMBIENT_PERCENT,int(ceiling),int(value)))

    def _uniform(self, name: str, tone: str, *, ceiling: int=8,
                 selected: set[str] | None=None) -> AmbientScene:
        return AmbientScene(name,{light_id:{
            "percent":self._safe(light_id,ceiling) if selected is None or light_id in selected else 0,
            "tone":tone,
        } for light_id in self.order})

    def _build(self) -> tuple[AmbientScene,...]:
        if not self.order:return (AmbientScene("Referenz dunkel",{}),)
        left=set(self.spatial_order[:max(1,len(self.spatial_order)//2)])
        right=set(self.spatial_order)-left
        color_ids={light_id for light_id,item in self.lights.items() if item.supports_color}
        scenes=[
            self._uniform("Referenz dunkel","neutral",ceiling=0,selected=set()),
            self._uniform("Neutral niedrig","neutral",ceiling=5),
            self._uniform("Warm niedrig","warm",ceiling=5),
            self._uniform("Kühl niedrig","cool",ceiling=5),
        ]
        if self.separability.separable:
            scenes.extend([
                self._uniform("Bildhälfte links","neutral",ceiling=8,selected=left),
                self._uniform("Bildhälfte rechts","neutral",ceiling=8,selected=right),
            ])
        if color_ids:
            scenes.extend([
                self._uniform("Rot niedrig","red",ceiling=5,selected=color_ids),
                self._uniform("Grün niedrig","green",ceiling=5,selected=color_ids),
                self._uniform("Blau niedrig","blue",ceiling=5,selected=color_ids),
            ])
        return tuple(scenes)

    def for_run(self, completed_runs: int, *, variable: bool) -> AmbientScene:
        if type(completed_runs) is not int or completed_runs<0 or type(variable) is not bool:
            raise ValueError("Ungültiger virtueller Lauf")
        if not variable:return self.scenes[0]
        return self.scenes[completed_runs%len(self.scenes)]

def _valid_shape(shape):
    return (len(shape)==3 and all(type(x) is int for x in shape) and
            shape[0]>0 and shape[1]>0 and shape[0]*shape[1]<=MAX_PIXELS and
            shape[2] in (3,4))


def _validate_frame(frame):
    if not isinstance(frame,np.ndarray) or frame.dtype!=np.dtype("uint8") or not _valid_shape(frame.shape):
        raise ValueError("Erwartet begrenzte uint8-Farbbildmatrix")
    return frame


def _validate_light(light):
    if (not isinstance(light,HueLight) or not isinstance(light.light_id,str) or
            not 1<=len(light.light_id)<=128 or not isinstance(light.name,str) or len(light.name)>256 or
            any(type(x) is not bool for x in (light.reachable,light.supports_color,light.supports_temperature))):
        raise ValueError("Ungültige virtuelle Lampenbeschreibung")


def _checked_influences(influences):
    checked={}
    for item in influences:
        if (not isinstance(item,AmbientInfluence) or not isinstance(item.light_id,str) or
                not item.light_id or item.light_id in checked or len(checked)>=256 or
                type(item.visible) is not bool or
                any(type(x) is not int or not 1<=x<=MAX_AMBIENT_PERCENT
                    for x in (item.requested_percent,item.recommended_percent))):
            raise ValueError("Ungültige oder doppelte Lampenwirkung")
        if item.centroid_x is not None and (type(item.centroid_x) not in (int,float) or
                not math.isfinite(item.centroid_x) or not 0<=item.centroid_x<=1):
            raise ValueError("Ungültiger Bildschwerpunkt")
        checked[item.light_id]=item
    return checked


def load_frame(path: Path) -> np.ndarray:
    """Load a single bounded C-order uint8 .npy without pickle or allocation from unchecked shape."""
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_PIXELS*4+16384:
        raise ValueError("Ungültige Bilddatei")
    with path.open("rb") as stream:
        version=np.lib.format.read_magic(stream)
        if version==(1,0):
            shape,fortran,dtype=np.lib.format.read_array_header_1_0(stream)
        elif version==(2,0):
            shape,fortran,dtype=np.lib.format.read_array_header_2_0(stream)
        else:
            raise ValueError("Nicht unterstütztes NPY-Format")
        if not _valid_shape(shape) or fortran or dtype!=np.dtype("uint8"):
            raise ValueError("Ungültige Bildmatrix")
        size=math.prod(shape)
        if stream.tell()+size!=info.st_size:
            raise ValueError("Ungültige Bilddatengröße")
        raw=stream.read(size+1)
        if len(raw)!=size:
            raise ValueError("Ungültige Bilddatengröße")
    return np.frombuffer(raw,dtype=dtype).reshape(shape)


def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("off",type=Path)
    parser.add_argument("on",type=Path)
    parser.add_argument("--percent",type=int,required=True)
    args=parser.parse_args(argv)
    try:
        result=analyze_ambient_influence(load_frame(args.off),load_frame(args.on),
                                        HueLight("input","input",True),args.percent)
        report=result.to_dict()
        del report["name"],report["light_id"]
        print(json.dumps({"influence":report,"physical_measurement_verified":False,
                          "hardware_control":False,"comparable_capture_verified":False},
                         allow_nan=False,ensure_ascii=False))
        return 0
    except (OSError,ValueError,TypeError,EOFError):
        print("Gespeicherte Ambient-Bilder ungültig.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
