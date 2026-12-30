"""Experimental causal four-second phrase similarity.
Acoustic motif evidence only; never emits show commands or semantic labels.
Bounded five-minute descriptor history, no raw-audio archive.
"""
from collections import deque
from dataclasses import dataclass
import numpy as np
from .musical_context import AcousticContext

@dataclass(frozen=True)
class Motif:
    time: float
    reference_start: float
    similarity: float

class MotifContext(AcousticContext):
    def reset(self):
        super().reset()
        self.history=deque(maxlen=300)
        self.recent=deque(maxlen=16)
        self.last_match=None
        self.descriptors=0
        self.motifs=[]
    def descriptor(self,x):
        v=super().descriptor(x)
        if v is None:
            self.recent.clear()
            self.last_match=None
            self.history.clear()
            self.descriptors=0
            return v
        at=self.last-(self.count-self.next)/self.rate
        self.descriptors+=1
        self.recent.append(np.concatenate(v))
        if self.descriptors%4==0 and len(self.recent)==16:
            q=np.stack(self.recent)
            # Ignore a static four-second chord or single steady tone.
            variation=float(np.mean(1-np.sum(q[:,:12]*q[:1,:12],axis=1)))
            if variation>.12:
                # Match sequences, not individual chords; exclude overlap and
                # immediate neighbours. History is fixed-size and causal.
                eligible=[(i,t,p) for i,t,p in self.history if self.descriptors-i>=32]
                if eligible:
                    refs=np.stack([p for _,_,p in eligible])
                    score=np.mean(np.sum(refs*q,axis=2),axis=1)/2.
                    j=int(np.argmax(score));reference_end=eligible[j][1]
                    if score[j]>=.92:
                        if self.last_match is None or self.descriptors-self.last_match>=16:
                            # All timestamps use the actual supplied audio clock.
                            self.motifs.append(Motif(at,reference_end-4.25,float(score[j])))
                            self.last_match=self.descriptors
            self.history.append((self.descriptors,at,q))
        return v
    def update(self,pcm,t):
        self.motifs=[]
        super().update(pcm,t)
        return tuple(self.motifs)
