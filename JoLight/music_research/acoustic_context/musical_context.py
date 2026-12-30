"""Experimental causal acoustic context, no capture, model training or output.
One existing PCM stream; bounded 0.5s window and 12 section prototypes.
Descriptors express acoustic similarity, not chord/instrument identity.
"""
import numpy as np
from collections import deque
from dataclasses import dataclass
from numbers import Real, Integral
from math import isfinite

def finite_real(value):
    try:
        return isinstance(value, Real) and not isinstance(value, (bool, np.bool_)) and isfinite(value)
    except (TypeError, ValueError, OverflowError):
        return False


def checked_rate(rate):
    if not isinstance(rate, Integral) or rate not in (16000,22050,44100,48000):
        raise ValueError("rate")
    return int(rate)


def checked_pcm(pcm, t):
    """Mono real normalized PCM, with a finite scalar clock."""
    if not finite_real(t):
        return None
    try:
        raw = np.asarray(pcm)
        if raw.ndim != 1 or raw.dtype.kind not in "iuf":
            return None
        x = raw.astype(float, copy=False)
        if not np.isfinite(x).all() or np.any(np.abs(x) > 1.):
            return None
        return x
    except (TypeError, ValueError, OverflowError):
        return None


@dataclass(frozen=True)
class Context:
    time: float
    section: int
    change: str
    recurring: bool
    tonal: float
    spectral: float

class AcousticContext:
    def __init__(self,rate):
        rate=checked_rate(rate)
        self.rate=rate
        self.n=rate//2
        self.hop=rate//4
        self.window=np.hanning(self.n)
        freq=np.fft.rfftfreq(self.n,1/rate)
        self.valid=(freq>=80)&(freq<=4000)
        self.pitch=np.round(69+12*np.log2(freq[self.valid]/440)).astype(int)%12
        self.bands=np.clip(np.searchsorted(np.geomspace(80,4000,13),freq[self.valid],side="right")-1,0,11)
        self.reset()
    def reset(self):
        self.buf=np.zeros(0)
        self.count=0;self.next=self.n
        self.last=None
        self.current=None;self.pending=[]
        self.prototypes=[]
        self.section=-1
    @staticmethod
    def distance(a,b):
        return float(np.clip(1-np.dot(a,b),0,1))
    @staticmethod
    def unit(v):
        return v/max(1e-12,np.linalg.norm(v))
    def descriptor(self,x):
        if np.sqrt(np.mean(x*x))<.001:return None
        mag=np.abs(np.fft.rfft(x*self.window))[self.valid]
        # Local peaks only for chroma; broadband shape for timbre.
        peak=(mag>np.r_[0,mag[:-1]])&(mag>=np.r_[mag[1:],0])
        weights=mag*peak
        if weights.sum()<1e-9:return None
        chroma=self.unit(np.bincount(self.pitch,weights=weights,minlength=12))
        shape=self.unit(np.sqrt(np.bincount(self.bands,weights=mag**2,minlength=12)))
        return chroma,shape
    def update(self,pcm,t):
        x=checked_pcm(pcm,t)
        if x is None or not 0<len(x)<=self.hop:
            self.reset();return []
        if self.last is not None and abs(t-self.last-len(x)/self.rate)>.005:
            self.reset()
        self.last=t
        self.buf=np.concatenate((self.buf,x))
        self.count+=len(x)
        events=[]
        while self.next<=self.count:
            end=len(self.buf)-(self.count-self.next)
            v=self.descriptor(self.buf[end-self.n:end])
            at=t-(self.count-self.next)/self.rate
            self.next+=self.hop
            if v is None:
                self.pending=[];self.current=None
                continue
            if self.current is None:
                self.current=v
                self.section=len(self.prototypes)
                if self.section<12:self.prototypes.append(v)
                self.section=min(self.section,12)
                events.append(Context(at,self.section,"start",False,0.,0.))
                continue
            a,b=(self.distance(u,w) for u,w in zip(v,self.current))
            if a<.22 and b<.18:
                self.pending=[]
                # Slow adaptation within an acoustic state.
                self.current=tuple(self.unit(.95*u+.05*w) for u,w in zip(self.current,v))
                continue
            if self.pending and max(self.distance(u,w) for u,w in zip(v,self.pending[-1]))>.22:self.pending=[]
            self.pending.append(v)
            if len(self.pending)<3:continue
            center=tuple(self.unit(np.mean([p[i] for p in self.pending],axis=0)) for i in (0,1))
            self.pending=[]
            matches=[(max(self.distance(u,w) for u,w in zip(center,p)),i) for i,p in enumerate(self.prototypes) if i!=self.section]
            best=min(matches,default=(1.,-1))
            recurring=best[0]<.10
            if recurring:self.section=best[1]
            elif len(self.prototypes)<12:
                self.section=len(self.prototypes);self.prototypes.append(center)
            else:self.section=12
            self.current=center
            events.append(Context(at,self.section,"tonal" if a>=.22 else "spectral",recurring,a,b))
        self.buf=self.buf[-self.n:]
        return events
