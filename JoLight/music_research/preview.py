# SPDX-License-Identifier: EUPL-1.2
"""Paired, deterministic offline replay of already captured AudioFeatures.

Original research preview, now reusing the public brain, engine and bounded
palette. The only sender constructed or accepted here is exactly NullOutput.
No engine thread, live capture, actual fixture configuration or output.
"""
import argparse
import json
from collections import Counter
from dataclasses import fields
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
import time

import numpy as np
from ..models import AudioFeatures, ShowIntent
from ..brain import LightingBrain
from ..engine import LightingEngine
from ..fixtures import FixturePatch, PROFILES, validate_patch
from ..outputs import NullOutput
from .fusion import State
from .palette_smooth_v2 import Palette

MAX_ROWS = 100_000
MAX_EVENTS = 100_000


def _virtual(engine):
    if (type(engine) is not LightingEngine or type(engine.sender) is not NullOutput
            or engine._running or engine._thread is not None):
        raise ValueError("isolated virtual engine required")


def make(patch, directory, mode):
    # No reading of the installation's patch, learned preferences or teacher.
    if not patch or len(patch)>64 or any(type(p) is not FixturePatch or p.universe!=1 for p in patch):
        raise ValueError("one explicit virtual universe required")
    if len({p.name for p in patch})!=len(patch):raise ValueError("duplicate virtual fixture name")
    validate_patch(patch)
    brain=LightingBrain(str(directory/"isolated-preferences.json"))
    brain.set_mode(mode)
    engine=LightingEngine(list(patch),NullOutput())
    _virtual(engine)
    return brain,engine


def allow(engine):
    _virtual(engine)
    return engine.state.output_enabled and engine.state.show_active and not engine.state.blackout


def render(engine,features,intent,now):
    if not allow(engine):return None
    engine.set_intent(features,intent)
    frame=bytes(engine.render_frame(intent,now))
    if len(frame)!=512:raise ValueError("invalid virtual frame")
    engine.sender.send(frame)
    return frame


def init(engine):
    _virtual(engine)
    engine.enable_output_safely()
    if engine.state.show_active or engine.sender.last!=bytes(512):
        raise ValueError("virtual preparation not dark")
    engine.activate_show()
    if not allow(engine):raise ValueError("virtual show unavailable")


def dark(engine):
    _virtual(engine)
    engine.set_blackout(True)
    if allow(engine) or bytes(engine.render_frame(engine.latest_intent,0))!=bytes(512):
        raise ValueError("virtual blackout failed")
    # Virtual preview only: we must not fabricate a physical reference.
    engine.sender.send(bytes(512))
    engine.set_blackout(False)
    if engine.state.show_active or engine.sender.last!=bytes(512):
        raise ValueError("virtual show unexpectedly resumed")
    engine.disable_output_safely()


def same_noncolor(a,b):
    return all(getattr(a,f.name)==getattr(b,f.name) for f in fields(a)
               if f.name not in ("primary","secondary"))


def _time(value):
    if type(value) not in (int,float) or not isfinite(value) or value<0:
        raise ValueError("invalid replay time")
    return float(value)


def _events(events):
    if len(events)>MAX_EVENTS:raise ValueError("too many replay events")
    checked=[]
    for item in events:
        if type(item) is not dict or set(item)!={"completion","kind","event"}:
            raise ValueError("event shape")
        at=_time(item["completion"]);kind=item["kind"];ev=item["event"]
        if kind not in ("motif","key","context","invalidate") or type(ev) is not dict:
            raise ValueError("event kind")
        if kind=="invalidate":
            if set(ev)!={"generation"} or type(ev["generation"]) is not int or ev["generation"]<0:
                raise ValueError("invalidation generation")
        else:
            if _time(ev.get("end"))>at:raise ValueError("future observation")
            if kind=="motif":
                if (type(ev.get("generation")) is not int or ev["generation"]<0
                        or type(ev.get("id")) is not int or not 0<=ev["id"]<2**31
                        or ev.get("kind") not in ("repeat","variation")):
                    raise ValueError("motif event")
            elif kind=="key":
                if type(ev.get("key")) is not str or not 0<len(ev["key"])<=24:
                    raise ValueError("key event")
            elif type(ev.get("norm")) not in (int,float) or not isfinite(ev["norm"]) or ev["norm"]<0:
                raise ValueError("context event")
        checked.append((at,kind,dict(ev)))
    return sorted(checked,key=lambda x:x[0])


def _features(row):
    if type(row) is not dict or set(row)!={"now","features"} or type(row["features"]) is not dict:
        raise ValueError("feature row")
    t=_time(row["now"])
    f=AudioFeatures(**row["features"])
    for k in ("timestamp","rms","peak","energy","bass","mid","high","spectral_flux",
              "beat_confidence","structure_confidence","bpm"):
        value=getattr(f,k)
        if type(value) not in (int,float) or not isfinite(value) or value<0:
            raise ValueError("invalid feature")
    if (f.timestamp>t or any(getattr(f,k)>1 for k in ("energy","bass","mid","high","beat_confidence","structure_confidence"))
            or any(type(getattr(f,k)) is not bool for k in ("beat","rhythm_observed","rhythm_degraded"))
            or (f.downbeat is not None and type(f.downbeat) is not bool)
            or type(f.section) is not str or len(f.section)>32
            or any(type(getattr(f,k)) is not int or getattr(f,k)<0 for k in ("bar_index","beat_in_bar"))):
        raise ValueError("invalid feature")
    return t,f


def compare(rows,events,patch,*,mode="Party"):
    """Baseline vs. bounded motif-color policy, using explicit replay data.

    An invalidation carries the retired worker generation. Its later results
    cannot be accepted again. Return volume is bounded; no file is written.
    The caller owns any private report and the replay is not a safety grant.
    """
    if not 0<len(rows)<=MAX_ROWS or mode not in ("Auto","Dinner","Party","Rock","Arbeitslicht"):
        raise ValueError("invalid replay")
    events=_events(events)
    state=State();palette=Palette();count=Counter();fixture_diff=Counter();timeline=[];cost=[]
    last=-1.;j=0;retired=-1
    with TemporaryDirectory() as work:
        b1,e1=make(patch,Path(work),mode);b2,e2=make(patch,Path(work),mode)
        init(e1);init(e2)
        try:
            for row in rows:
                t,f=_features(row)
                if t<=last:raise ValueError("nonmonotonic replay")
                last=t;started=time.perf_counter();state.tick(t)
                while j<len(events) and events[j][0]<=t:
                    at,kind,ev=events[j];j+=1
                    if kind=="invalidate":
                        retired=max(retired,ev["generation"])
                        if state.generation<=retired:
                            state.motif=None;palette.clear(all=True)
                        count["invalidate"]+=1
                    elif kind=="motif" and ev["generation"]<=retired:
                        count["retired_motif"]+=1
                    else:
                        count[kind+"_accepted"]+=state.accept(kind,ev,t)
                a=b1.update(f,t);b=b2.update(f,t)
                if a!=b:raise ValueError("baseline/candidate brain mismatch")
                c=palette.apply(b,f,state,t,allow(e2))
                if not same_noncolor(a,c):raise ValueError("noncolor intent changed")
                if f.rhythm_degraded and (c.accent!=0 or c.strobe!=0 or c!=a):
                    raise ValueError("degraded rhythm altered intent")
                x=render(e1,f,a,t);y=render(e2,f,c,t)
                if x is None or y is None:raise ValueError("missing virtual frame")
                for p in patch:
                    if p.enabled:
                        start=p.address-1;stop=start+PROFILES[p.profile].channels
                        fixture_diff[p.name]+=x[start:stop]!=y[start:stop]
                    if p.enabled and p.profile=="hz200_2":
                        i=p.address-1
                        if x[i:i+2]!=bytes(2) or y[i:i+2]!=bytes(2):
                            raise ValueError("hazer is not dark")
                count["frames"]+=1;count["trusted_downbeats"]+=bool(f.beat and f.downbeat is True and not f.rhythm_degraded)
                count["beats"]+=bool(f.beat);count["degraded"]+=bool(f.rhythm_degraded)
                color_changed=(a.primary,a.secondary)!=(c.primary,c.secondary)
                count["color_intent_changes"]+=color_changed
                count["dmx_diff"]+=x!=y
                count["color_intent_without_dmx_diff"]+=color_changed and x==y
                timeline.append(dict(t=t,baseline=[a.primary,a.secondary],candidate=[c.primary,c.secondary],
                                     beat=f.beat,downbeat=f.downbeat,motif=state.motif,key=state.key))
                cost.append((time.perf_counter()-started)*1000)
            report=dict(counts=dict(count),fixture_dmx_diff=dict(fixture_diff),decisions=list(palette.decisions),
                        total_decisions=palette.total_decisions,p95_pair_render_ms=float(np.quantile(cost,.95)),
                        max_pair_render_ms=max(cost),timeline=timeline,unconsumed_events=len(events)-j)
        finally:
            for engine in (e1,e2):dark(engine)
            state.stop();palette.clear(all=True)
    return report

def synthetic():
    # Abstract, fabricated feature observations only (not an audio recording).
    rows=[]
    for i in range(1,151):
        t=.02*i
        rows.append(dict(now=t,features=dict(timestamp=t,energy=.8,rms=.1,bass=.6,mid=.4,high=.3,
            beat=i in (5,50,100),rhythm_observed=True,downbeat=i in (5,50,100),
            section="steady" if i<50 else "drop",rhythm_degraded=i==120)))
    events=[dict(completion=t,kind="motif",event=dict(end=t,id=1,kind=k,generation=1))
            for t,k in ((.08,"repeat"),(.98,"repeat"),(1.98,"variation"))]
    patch=[FixturePatch("synthetic-party","washq_14",1),
           FixturePatch("synthetic-room","washq_14",15,roles=("raumlicht",)),
           FixturePatch("synthetic-haze","hz200_2",29)]
    return rows,events,patch


def _json_file(path):
    with path.open("rb") as f:raw=f.read(32*1024*1024+1)
    if len(raw)>32*1024*1024:raise ValueError("replay input too large")
    return json.loads(raw)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic",action="store_true",help="Run fabricated feature comparison")
    parser.add_argument("--rows",type=Path)
    parser.add_argument("--events",type=Path)
    parser.add_argument("--patch",type=Path)
    parser.add_argument("--include-timeline",action="store_true")
    args=parser.parse_args()
    if args.synthetic:
        if any((args.rows,args.events,args.patch)):parser.error("choose synthetic or explicit files")
        rows,events,patch=synthetic()
    else:
        if not all((args.rows,args.events,args.patch)):parser.error("provide all three local files")
        rows,events,raw=map(_json_file,(args.rows,args.events,args.patch))
        if type(raw) is not list or not 1<=len(raw)<=64:raise ValueError("patch shape")
        patch=[FixturePatch(**p) for p in raw]
    result=compare(rows,events,patch)
    if not args.include_timeline:result.pop("timeline")
    print(json.dumps(result,allow_nan=False,separators=(",",":")))


if __name__=="__main__":
    try:main()
    except (ValueError,TypeError,OSError,KeyError):
        raise SystemExit("VIRTUAL_PREVIEW_STOPPED")
