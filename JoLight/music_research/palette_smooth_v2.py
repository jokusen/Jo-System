# SPDX-License-Identifier: EUPL-1.2
"""Research-only bounded color crossfade. Safety/degradation bypass immediately."""
from collections import OrderedDict,deque
from dataclasses import replace
from math import isfinite
class Palette:
    capacity=32
    fade=.6
    def __init__(self):
        self.memory=OrderedDict();self.decisions=deque(maxlen=128)
        self.total_decisions=0;self.evicted=0;self.clear()
    def clear(self,all=False):
        self.selected=None;self.token=None;self.weight=0.;self.last=None
        self.last_colors=None;self.source=None;self.start=None;self.mode=None
        if all:self.memory.clear();self.decisions.clear()
    def apply(self,intent,f,state,now,allow):
        base=(intent.primary,intent.secondary)
        if allow is not True or not state.active or not isfinite(now) or (self.last is not None and now<self.last):
            self.clear(all=True);return intent
        if f.rhythm_degraded or f.downbeat is None or intent.mode=='Arbeitslicht':
            self.clear();return intent
        if self.mode!=intent.mode:self.clear()
        self.mode=intent.mode;self.last=now
        eligible=state.motif is not None and now<state.motif_until
        token=(state.generation,state.last_motif_end,intent.mode) if eligible else None
        target=self.selected if eligible and self.token==token else None
        if eligible and self.token!=token and f.rhythm_observed is True and f.beat and f.downbeat is True:
            mid,kind=state.motif
            if type(mid) is int and 0<=mid<2**31 and kind in ('repeat','variation'):
                k=(intent.mode,mid);action='recall' if k in self.memory else 'learn'
                if k not in self.memory:
                    if len(self.memory)>=self.capacity:self.memory.popitem(last=False);self.evicted+=1
                    self.memory[k]=base
                self.memory.move_to_end(k);p,q=self.memory[k]
                if kind=='variation':
                    p,q=tuple(round(.8*a+.2*b) for a,b in zip(p,q)),tuple(round(.8*a+.2*b) for a,b in zip(q,p));action='adapt'
                target=(p,q);self.token=token
                self.total_decisions+=1
                self.decisions.append(dict(time=now,motif=mid,kind=kind,action=action,primary=p,secondary=q))
        if target!=self.selected:
            self.source=self.last_colors or base;self.start=now;self.selected=target
        if self.start is None:colors=target or base;self.weight=float(target is not None)
        else:
            w=max(0.,min(1.,(now-self.start)/self.fade));self.weight=w
            dest=target or base
            colors=tuple(tuple(round((1-w)*a+w*b) for a,b in zip(x,y)) for x,y in zip(self.source,dest))
            if w>=1:self.start=None;self.source=None
        self.last_colors=colors
        return replace(intent,primary=colors[0],secondary=colors[1])
