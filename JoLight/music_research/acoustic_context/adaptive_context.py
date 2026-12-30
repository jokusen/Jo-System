"""Experimental causal relative novelty. No reference labels used.
Thresholds determined by prior 60s novelty; startup uses 8s.
Fixed floor suppresses tiny spectral/numerical variation.
"""
from collections import deque
import numpy as np
from .multiscale import Boundary
from .musical_context import AcousticContext

class AdaptiveContext(AcousticContext):
    def reset(self):
        super().reset()
        self.frames=deque(maxlen=32)
        self.history=deque(maxlen=240)
        self.novelty=[]
        self.last_boundary=None
        self.above=0
        self.armed=True
    def descriptor(self,x):
        v=super().descriptor(x)
        if v is None:
            self.frames.clear();self.history.clear();self.above=0;self.armed=True
            return v
        self.frames.append(np.concatenate(v))
        if len(self.frames)<32:return v
        at=self.last-(self.count-self.next)/self.rate
        a=np.stack(self.frames)
        scores=[]
        for n in (4,8,16):
            p=a[-2*n:-n];q=a[-n:]
            # Distribution centre and spread: distinguish arrangement texture
            # changes from a single chord, without relying on amplitude.
            ds=[]
            for lo,hi in ((0,12),(12,24)):
                u=p[:,lo:hi];w=q[:,lo:hi]
                centre=self.distance(self.unit(u.mean(0)),self.unit(w.mean(0)))
                spread=float(np.mean(np.abs(u.std(0)-w.std(0))))
                ds.append(centre+spread)
            scores.append(.6*ds[0]+.4*ds[1])
        s=np.asarray(scores)
        # Compare with previous observations only, never the current score.
        if len(self.history)>=16:
            hist=np.stack(self.history)
            med=np.median(hist,axis=0)
            mad=np.median(np.abs(hist-med),axis=0)
            threshold=med+np.maximum(3*1.4826*mad,.015)
            ratios=s/np.maximum(threshold,.02)
            strength=float(min(ratios[0],ratios[1]))
            self.above=self.above+1 if strength>=1 else 0
            if strength<.7:self.armed=True
            if self.armed and self.above>=2 and (self.last_boundary is None or at-self.last_boundary>=3):
                self.novelty.append(Boundary(at,tuple(scores),strength))
                self.last_boundary=at;self.armed=False
        self.history.append(s)
        return v
    def update(self,pcm,t):
        self.novelty=[]
        super().update(pcm,t)
        return tuple(self.novelty)
