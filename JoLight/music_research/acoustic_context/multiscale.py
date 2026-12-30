"""Causal multi-scale acoustic novelty observer, not semantic section labels.
Uses existing AcousticContext descriptors; no additional capture or output.
The 1/2/4s windows compare adjacent past distributions. A sustained
change on the medium and long scales is needed; no backdating of events.
"""
from collections import deque
from dataclasses import dataclass
import numpy as np
from .musical_context import AcousticContext

@dataclass(frozen=True)
class Boundary:
    time: float
    scores: tuple
    strength: float

class MultiScaleContext(AcousticContext):
    def reset(self):
        super().reset()
        self.frames=deque(maxlen=32)
        self.novelty=[]
        self.above=0
        self.armed=True
        self.last_boundary=None
    def descriptor(self,x):
        v=super().descriptor(x)
        if v is None:
            self.frames.clear()
            self.above=0
            self.armed=True
            return v
        self.frames.append(np.concatenate(v))
        if len(self.frames)<32:return v
        at=self.last-(self.count-self.next)/self.rate
        a=np.stack(self.frames)
        scores=[]
        for n in (4,8,16):
            p=a[-2*n:-n].mean(axis=0)
            q=a[-n:].mean(axis=0)
            # Separate gain-invariant tonal and timbral distributions.
            tonal=self.distance(self.unit(p[:12]),self.unit(q[:12]))
            spectral=self.distance(self.unit(p[12:]),self.unit(q[12:]))
            scores.append(.6*tonal+.4*spectral)
        ratios=np.asarray(scores)/np.array([.12,.09,.065])
        strength=float(min(ratios[1:]))
        self.above=self.above+1 if strength>=1 else 0
        if strength<.5:self.armed=True
        if self.armed and self.above>=2 and (self.last_boundary is None or at-self.last_boundary>=3):
            self.novelty.append(Boundary(at,tuple(scores),strength))
            self.last_boundary=at
            self.armed=False
        return v
    def update(self,pcm,t):
        self.novelty=[]
        super().update(pcm,t)
        return tuple(self.novelty)
