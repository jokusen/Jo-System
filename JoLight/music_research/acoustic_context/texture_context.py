"""Experimental causal combined texture observer on one 20ms PCM stream.
No trained model, meter classification, capture, or output. All event times
are availability times. Short-time modulation is not a beat annotation.
"""
from collections import deque
from dataclasses import dataclass
import numpy as np
from .musical_context import AcousticContext, checked_pcm, checked_rate

@dataclass(frozen=True)
class Boundary:
    time: float
    scores: tuple
    strength: float

class TextureContext(AcousticContext):
    def __init__(self,rate):
        rate=checked_rate(rate)
        self.block=rate//50
        self.win=np.hanning(self.block)
        freq=np.fft.rfftfreq(self.block,1/rate)
        self.masks=[(freq>=a)&(freq<b) for a,b in [(50,250),(250,1000),(1000,4000),(4000,8000)]]
        self.mod_win=np.hanning(100)[:,None]
        super().__init__(rate)
    def reset(self):
        super().reset()
        self.env=deque(maxlen=200)
        self.frames=deque(maxlen=16)
        self.events=[]
        self.above=0
        self.armed=True
        self.last_boundary=None
    def modulation(self, a):
        # Gain-normalized band envelope, robust to near-empty bands.
        mean=a.mean(0)
        floor=max(1e-8,float(mean.max())*.04)
        z=(a-mean)/np.maximum(mean,floor)
        z=np.clip(z,-1,4)
        spec=np.abs(np.fft.rfft(z*self.mod_win,axis=0))[2:17]
        # 1..8 Hz at 0.5 Hz resolution. Retain modulation depth.
        return spec.sum(axis=1)/max(1.,np.sqrt((z*z).mean())*50),float(np.sqrt((z*z).mean()))
    def descriptor(self,x):
        v=super().descriptor(x)
        if v is None:
            self.frames.clear();self.env.clear();self.above=0;self.armed=True
            return v
        self.frames.append(np.concatenate(v))
        if len(self.frames)<16 or len(self.env)<200:return v
        a=np.stack(self.frames)
        p,q=a[:8],a[8:]
        tonal=self.distance(self.unit(p[:,:12].mean(0)),self.unit(q[:,:12].mean(0)))
        timbre=self.distance(self.unit(p[:,12:].mean(0)),self.unit(q[:,12:].mean(0)))
        # Lagged chroma distance measures progression activity even when
        # two windows contain similar average pitch-class distributions.
        def motion(z):
            return float(np.mean(1-np.sum(z[4:,:12]*z[:-4,:12],axis=1)))
        progression=abs(motion(p)-motion(q))
        envelopes=np.stack(self.env)
        m1,d1=self.modulation(envelopes[:100])
        m2,d2=self.modulation(envelopes[100:])
        mod=self.distance(self.unit(m1),self.unit(m2)) if min(d1,d2)>.12 else 0.
        depth=abs(d1-d2)
        # Exclude tiny envelope changes. Permit a strong independent cue,
        # or several weaker concordant cues; never call these semantic labels.
        scores=(tonal,timbre,progression,mod,depth)
        ratios=np.asarray(scores)/np.array([.22,.18,.35,.55,.40])
        top=sorted(ratios,reverse=True)
        strength=float(max(top[0],(top[0]+top[1])/1.5))
        self.above=self.above+1 if strength>=1 else 0
        if strength<.5:self.armed=True
        at=self.last
        if self.armed and self.above>=2 and (self.last_boundary is None or at-self.last_boundary>=3):
            self.events.append(Boundary(at,scores,strength))
            self.last_boundary=at;self.armed=False
        return v
    def update(self,pcm,t):
        self.events=[]
        x=checked_pcm(pcm,t)
        if x is None or x.shape!=(self.block,):
            self.reset();return ()
        if self.last is not None and abs(t-self.last-.02)>.005:self.reset()
        # Band amplitudes of the same block, no parallel audio input.
        mag=np.abs(np.fft.rfft(x*self.win))
        self.env.append(np.array([np.linalg.norm(mag[m]) for m in self.masks]))
        super().update(x,t)
        return tuple(self.events)
