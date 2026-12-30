"""Experimental causal arrangement evidence. Reuse existing PCM descriptors.
Compare the newest 2s to preceding 4s; rhythm is envelope periodicity, not meter.
No output, no semantic labels, no future samples, bounded histories.
"""
from collections import deque
from dataclasses import dataclass
import numpy as np
from .texture_context import TextureContext
from .musical_context import AcousticContext, finite_real

@dataclass(frozen=True)
class Evidence:
    time: float
    scores: tuple

class ArrangementContext(TextureContext):
    def reset(self):
        super().reset()
        self.frames=deque(maxlen=24)
        self.env=deque(maxlen=300)
    def descriptor(self,x):
        v=AcousticContext.descriptor(self,x)
        if v is None:
            self.frames.clear();self.env.clear()
            return v
        self.frames.append(np.concatenate(v))
        if len(self.frames)<24 or len(self.env)<300:return v
        a=np.stack(self.frames)
        p,q=a[:16],a[16:]
        # Means measure distribution changes; dispersion measures
        # texture/progression variability even with similar mean chroma.
        def compare(lo,hi):
            u,w=p[:,lo:hi],q[:,lo:hi]
            centre=self.distance(self.unit(u.mean(0)),self.unit(w.mean(0)))
            spread=float(np.linalg.norm(u.std(0)-w.std(0)))
            return centre,spread
        tonal,variation=compare(0,12)
        timbre,timbre_var=compare(12,24)
        # Compare equally long 2s modulation windows, average two old ones.
        env=np.stack(self.env)
        m1,d1=self.modulation(env[:100])
        m2,d2=self.modulation(env[100:200])
        m3,d3=self.modulation(env[200:])
        old=(m1+m2)/2
        pulse=self.distance(self.unit(old),self.unit(m3)) if min((d1+d2)/2,d3)>.12 else 0.
        depth=abs((d1+d2)/2-d3)
        scores=(tonal,timbre,variation,timbre_var,pulse,depth)
        # Absolute availability, not reconstructed boundary time.
        self.events.append(Evidence(float(self.last),scores))
        return v

def strength(e):
    # Predeclared relative feature scales, two complementary families.
    r=np.asarray(e.scores)/np.array([.22,.18,.30,.23,.55,.40])
    harmonic=max(r[0],r[2])
    timbral=max(r[1],r[3])
    rhythmic=max(r[4],r[5])
    a,b,c=sorted((harmonic,timbral,rhythmic),reverse=True)
    return float(max(a,(a+b)/1.5))

class Gate:
    def __init__(self,threshold):
        if not finite_real(threshold) or threshold<=0:raise ValueError("threshold")
        self.threshold=threshold;self.reset()
    def reset(self):
        self.last=None;self.previous=None;self.above=0;self.armed=True
    def step(self,e):
        if (not isinstance(e,Evidence) or not finite_real(e.time)
                or not isinstance(e.scores,tuple) or len(e.scores)!=6
                or any(not finite_real(v) or v<0 for v in e.scores)):
            self.reset()
            return None
        if self.previous is not None and not 0<e.time-self.previous<=.30:self.reset()
        self.previous=e.time
        s=strength(e)
        if s<self.threshold*.60:self.armed=True
        self.above=self.above+1 if s>=self.threshold else 0
        if self.armed and self.above>=2 and (self.last is None or e.time-self.last>=4.):
            self.armed=False;self.last=e.time;return e.time
        return None
