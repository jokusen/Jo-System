# SPDX-License-Identifier: EUPL-1.2
"""Compare six synthetic envelopes with regular or irregular observation times.

No input audio files, capture, network, DMX, fixture rendering or music output.
Historical intermediate candidate is kept only for this comparison.
"""
import argparse
import json
import math
import numpy as np
from .audio import AudioAnalyzer
from .structure import MusicStructureTracker
from .timed_structure import TimedMusicStructureTracker

SR=48000
TIME_BASES=(0.,1_800_000_000.)
HOPS={"regular":(1,),"irregular":(1,2,1,3,2)}
CASES={
 "quick_return":([(0,.10),(8,.10),(8.02,.002),(12,.002),(12.02,.13),(18,.13)],[(8,12,"break"),(12,14,"drop")],[(14,18,"build")]),
 "slow_return":([(0,.10),(8,.10),(8.02,.002),(12,.002),(16,.10),(20,.10)],[(8,12,"break")],[(12,20,"drop")]),
 "long_pause":([(0,.10),(8,.10),(8.02,0),(21,0),(21.02,.12),(26,.12)],[(8,15,"break")],[(21,26,"drop")]),
 "short_gap":([(0,.10),(8,.10),(8.02,0),(8.18,0),(8.20,.10),(14,.10)],[],[(4,14,"break"),(4,14,"drop")]),
 "ramp":([(0,.04),(8,.04),(16,.18),(22,.18)],[(10,16,"build")],[(4,22,"drop")]),
 "quiet_start":([(0,0),(5,0),(5.02,.03),(13,.03)],[],[(0,13,"drop"),(0,13,"break")]),
}


class _PreviousTimedCandidate:
    """Prior original intermediate candidate; not exposed for live selection."""
    def __init__(self):self.reset()
    def reset(self):
        self.last=self.since=None;self.short=self.long=0.
        self.low_since=self.high_since=self.build_since=None
        self.break_ref=self.drop_until=None;self.label="unknown";self.ever_active=False
    def update(self,f):
        t=float(f.timestamp);r=float(f.rms)
        if not math.isfinite(t) or not math.isfinite(r) or r<0:
            self.reset();return "unknown"
        if self.last is None:
            self.last=self.since=t;return self.label
        dt=t-self.last
        if not 0<dt<=.2:
            self.reset();self.last=self.since=t;return "unknown"
        self.last=t;p=r*r
        self.short+=-math.expm1(-dt/.30)*(p-self.short)
        self.long+=-math.expm1(-dt/3.5)*(p-self.long)
        if t-self.since<2:return "unknown"
        self.ever_active=self.ever_active or self.long>1e-5
        if not self.ever_active:return "unknown"
        if self.break_ref is not None:
            if self.short>=max(1e-6,self.break_ref*.30):
                if self.high_since is None:self.high_since=t
                if t-self.high_since>=.18:
                    self.break_ref=self.high_since=None;self.drop_until=t+1.5
                    self.low_since=self.build_since=None;self.label="drop";return self.label
            else:self.high_since=None
            self.label="break";return self.label
        if self.drop_until is not None and t<self.drop_until:
            self.label="drop";return self.label
        if self.short<max(1e-8,self.long*.10):
            if self.low_since is None:self.low_since=t
            if t-self.low_since>=.8:
                self.break_ref=max(self.long,1e-5);self.label="break"
                self.high_since=self.build_since=None;return self.label
        else:self.low_since=None
        if self.long>1e-6 and self.short>1.5*self.long:
            if self.build_since is None:self.build_since=t
            if t-self.build_since>=.7:self.label="build";return self.label
        else:self.build_since=None
        self.label="steady";return self.label


def intervals(times,labels):
    out=[]
    for t,label in zip(times,labels):
        if not out or out[-1]["label"]!=label:out.append(dict(start=t,label=label,end=t))
        else:out[-1]["end"]=t
    return out


def _validate_intervals(entries):
    if not isinstance(entries,(list,tuple)):
        raise ValueError("invalid interval collection")
    for entry in entries:
        if not isinstance(entry,(list,tuple)) or len(entry)!=3:
            raise ValueError("invalid interval shape")
        a,b,target=entry
        if (type(a) not in (int,float) or type(b) not in (int,float)
                or not 0<=a<b<=1e9):
            raise ValueError("invalid interval bounds")
        if type(target) is not str or target not in ("unknown","steady","break","build","drop"):
            raise ValueError("invalid interval target")


def metrics(times,labels,wanted,forbidden):
    """Score half-open intervals [start, end) with consistent target rules."""
    if (len(times)!=len(labels) or not all(type(t) in (int,float) and 0<=t<=1e9 for t in times)
            or any(a>=b for a,b in zip(times,times[1:]))):raise ValueError("invalid observation sequence")
    _validate_intervals(wanted)
    _validate_intervals(forbidden)
    for a,b,target in wanted:
        if any(target==label and a<end and start<b for start,end,label in forbidden):
            raise ValueError("overlapping wanted and forbidden intervals for the same target")
    out=[]
    for a,b,target in wanted:
        mask=[(t,l) for t,l in zip(times,labels) if a<=t<b]
        good=[t for t,l in mask if l==target]
        out.append(dict(target=target,start=a,end=b,delay=good[0]-a if good else None,
                        coverage=len(good)/len(mask) if mask else None))
    errors=[dict(target=l,start=a,end=b,count=sum(a<=t<b and label==l for t,label in zip(times,labels)))
            for a,b,l in forbidden]
    return dict(targets=out,forbidden=errors,intervals=intervals(times,labels))


def compare_case(name,gain,block,*,time_base=0.,cadence="regular"):
    if name not in CASES or type(gain) not in (int,float) or gain not in (.4,1.) or type(block) is not int or block not in (512,2048):
        raise ValueError("choose a defined diagnostic scenario")
    if (type(time_base) not in (int,float) or time_base not in TIME_BASES
            or type(cadence) is not str or cadence not in HOPS):
        raise ValueError("choose a defined diagnostic time base and cadence")
    hops=HOPS[cadence]
    knots,wanted,forbidden=CASES[name]
    t=np.arange(round(knots[-1][0]*SR))/SR
    amp=np.interp(t,[v[0] for v in knots],[v[1] for v in knots])
    carrier=.6*np.sin(2*np.pi*110*t)+.3*np.sin(2*np.pi*330*t)+.1*np.sin(2*np.pi*880*t)
    x=(amp*carrier*gain).astype(np.float32)
    analyzer=AudioAnalyzer(samplerate=SR,blocksize=block)
    old=MusicStructureTracker();mid=_PreviousTimedCandidate();new=TimedMusicStructureTracker()
    times=[];labels={k:[] for k in ("legacy","previous","candidate")}
    i=0
    while i+block<=len(x):
        # Score on the original sample timeline, independent of clock offset.
        elapsed=(i+block)/SR
        now=time_base+elapsed
        f=analyzer.process_block(x[i:i+block],timestamp=now)
        i+=block*hops[len(times)%len(hops)]
        times.append(elapsed)
        labels["legacy"].append(old.update(f,now)[0])
        labels["previous"].append(mid.update(f))
        labels["candidate"].append(new.update(f,now)[0])
    return dict(case=name,gain=gain,block=block,time_base=time_base,cadence=cadence,
                hop_blocks=list(hops),observations=len(times),
                methods={k:metrics(times,v,wanted,forbidden) for k,v in labels.items()},
                live_music_verified=False,controls_affected=False)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",choices=tuple(CASES),help="Only one scenario; default all six")
    parser.add_argument("--extended",action="store_true",
                        help="Compare both time bases and both observation cadences")
    args=parser.parse_args(argv)
    names=[args.case] if args.case else CASES
    bases=TIME_BASES if args.extended else (0.,)
    cadences=HOPS if args.extended else ("regular",)
    rows=[compare_case(name,g,b,time_base=base,cadence=cadence)
          for name in names for g in (.4,1.) for b in (512,2048)
          for base in bases for cadence in cadences]
    print(json.dumps(rows,allow_nan=False,indent=2))
    return 0


if __name__=="__main__":raise SystemExit(main())
