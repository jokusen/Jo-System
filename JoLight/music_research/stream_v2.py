# SPDX-License-Identifier: EUPL-1.2
"""Bounded causal file-fed research scanner; abstract events only."""
from collections import deque
import numpy as np
from .flex import identify,salience
class Gate:
    def __init__(self):
        self.pending=None;self.last=None;self.stale=0;self.duplicates=0
    def reset(self):
        self.pending=None;self.last=None
    @staticmethod
    def overlaps(a,b):
        return max(0,min(a['end'],b['end'])-max(a['start'],b['start']))>.5*min(a['end']-a['start'],b['end']-b['start'])
    def tick(self,now,candidates):
        out=[]
        for c in sorted((c for c in candidates if 0<=c["start"]<c["end"]<=now),key=lambda e:(e['score'],e['margin']),reverse=True):
            if now-c['end']>.65:self.stale+=1;continue
            if self.last and self.overlaps(c,self.last):self.duplicates+=1;continue
            if self.pending is None:self.pending=(now,c);continue
            at,b=self.pending
            if self.overlaps(b,c):
                if (c['score'],c['margin'])>(b['score'],b['margin']):self.pending=(at,c)
            else:
                # Single pending slot; do not allow unbounded queues.
                self.duplicates+=1
        if self.pending and now-self.pending[0]>=.8-1e-9:
            at,c=self.pending;self.pending=None
            if now-c['end']>1.3:self.stale+=1
            else:
                e=dict(c,available=now);self.last=e;out.append(e)
        return out
class Scanner:
    def __init__(self,gallery):
        self.gallery=gallery;self.gate=Gate();self.reset()
    def reset(self):
        self.pcm=np.zeros(0);self.features=deque(maxlen=240);self.frames=0;self.samples=0;self.gate.reset()
    def feed(self,x):
        if x.shape!=(480,) or not np.isfinite(x).all():
            self.reset();return []
        self.samples+=480
        self.pcm=np.concatenate([self.pcm,x])[-1920:]
        if len(self.pcm)<1920:return []
        self.features.append(salience(self.pcm)[0]);self.frames+=1
        if self.frames<160 or (self.frames-160)%20:return []
        now=self.samples/24000
        s=np.array(self.features);cand=[]
        for n in (160,200,240):
            if len(s)<n:continue
            p,k,score,margin,sh=identify(s[-n:],self.gallery)
            if p is not None and score>=.83 and margin>=.12:
                cand.append(dict(start=now-(n-1)*.02-.08,end=now,id=p,kind=k,score=score,margin=margin))
        return self.gate.tick(now,cand)
