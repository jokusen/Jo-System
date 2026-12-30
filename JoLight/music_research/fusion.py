# SPDX-License-Identifier: EUPL-1.2
"""Research state replay. No fixture values, output, or model authority.
Rhythm reports are independent of slower context. Slow information expires."""
from dataclasses import dataclass
import math
@dataclass
class State:
    generation:int=-1
    key:str|None=None
    key_until:float=0.
    key_candidate:str|None=None
    key_end:float=-1.
    motif:tuple|None=None
    motif_until:float=0.
    last_motif_end:float=-1.
    rhythm_count:int=0
    context_count:int=0
    rejected:int=0
    active:bool=True
    def stop(self):
        self.active=False;self.key=None;self.key_candidate=None;self.motif=None
        self.key_end=-1.;self.last_motif_end=-1.
    def tick(self,t):
        if t>=self.key_until:self.key=None
        if t>=self.motif_until:self.motif=None
    def accept(self,kind,e,t):
        if not self.active:self.rejected+=1;return False
        if not math.isfinite(t):return False
        if kind=='rhythm':
            # Timestamp forecast is diagnostic only; not a cue grant.
            self.rhythm_count+=1;return True
        end=e['end'];ttl=1.3 if kind=='motif' else 3.
        if not math.isfinite(end) or not 0<=t-end<=ttl:
            self.rejected+=1;return False
        if kind=='key':
            if end<=self.key_end:return False
            if self.key_candidate==e['key'] and 0<end-self.key_end<=16:
                self.key=e['key'];self.key_until=t+16
            elif self.key is not None and self.key!=e['key']:
                self.key=None
            self.key_candidate=e['key'];self.key_end=end
        elif kind=='motif':
            if (type(e.get('generation')) is not int or e['generation']<0
                or type(e.get('id')) is not int or not 0<=e['id']<2**31
                or e.get('kind') not in ('repeat','variation')
                or e['generation']<self.generation or end<=self.last_motif_end):return False
            if e['generation']>self.generation:self.motif=None
            self.generation=e['generation'];self.last_motif_end=end
            self.motif=(e['id'],e['kind']);self.motif_until=t+4
        elif kind=='context':
            # Norm of embedding is not a musical label. Never alters the look.
            self.context_count+=1
        else:return False
        return True
