"""Experimental advisory palette memory. No engine/output access.
Only the caller's current session and previously used palette index.
A suggestion is NOT an authorization to change or start a show.
"""
from collections import deque
from dataclasses import dataclass
from math import isfinite

def finite(value):
    try:
        return type(value) in (int,float) and isfinite(value)
    except (OverflowError,TypeError,ValueError):
        return False

@dataclass(frozen=True)
class PaletteSuggestion:
    palette: int
    generation: int
    time: float
    reference_start: float

class PaletteMemory:
    def __init__(self):
        self.generation=0
        self.stop()
    def stop(self):
        self.active=False
        self.mode=None
        self.size=0
        self.start_time=None
        self.last=None
        self.history=deque(maxlen=600)
    def start(self,t,mode,size):
        self.stop()
        if not finite(t) or type(mode) is not str or not mode or type(size) is not int or not 1<=size<=128:
            return False
        self.generation+=1
        self.active=True;self.start_time=t;self.mode=mode;self.size=size
        return True
    def observe(self,t,mode,palette,*,allow):
        # Same session only; no implicit restart or mode change.
        if not self.active:return False
        if (allow is not True or mode!=self.mode or not finite(t) or t<self.start_time or
                (self.last is not None and not 0<t-self.last<=.1) or
                type(palette) is not int or not 0<=palette<self.size):
            self.stop();return False
        if not self.history or self.history[-1][1]!=palette:
            self.history.append((t,palette))
        self.last=t
        cutoff=t-300.
        while len(self.history)>1 and self.history[1][0]<=cutoff:self.history.popleft()
        return True
    def suggest(self,match,*,now,allow,generation):
        if not self.active:return None
        if allow is not True:
            self.stop();return None
        if type(generation) is not int or generation!=self.generation or self.last is None:return None
        try:
            t,ref,similarity=match.time,match.reference_start,match.similarity
            if (not all(finite(x) for x in (now,t,ref,similarity)) or
                    not 0<=now-self.last<=.1 or not 0<=now-t<=.1 or
                    not .92<=similarity<=1.000001 or
                    not max(self.start_time,now-300.)<=ref<=t-8.):
                return None
        except (TypeError,AttributeError,ValueError,OverflowError):
            return None
        # The complete historical 4.25s window must have one palette.
        valid=[(s,p) for s,p in self.history if s<=ref]
        if not valid:return None
        palette=valid[-1][1]
        if any(ref<s<=ref+4.25 and p!=palette for s,p in self.history):return None
        return PaletteSuggestion(palette,self.generation,now,ref)
