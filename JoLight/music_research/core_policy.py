# SPDX-License-Identifier: EUPL-1.2
"""Research policy: relocate only owned rhythm worker between two eligible cores."""
from collections import deque
from math import isfinite
CORES={3:(3,7),1:(1,5)}
class CorePolicy:
    def __init__(self):
        self.current=3;self.previous=None;self.high=0;self.last=-100.;self.proposed=None
        self.moves=deque(maxlen=32);self.total=0
    def observe(self,t,loads):
        if set(loads)!={1,3,5,7} or any(not isfinite(v) or not 0<=v<=100 for v in loads.values()):
            self.high=0;self.proposed=None;return
        spare=1 if self.current==3 else 3
        congested=max(loads[i] for i in CORES[self.current])>=80
        free=max(loads[i] for i in CORES[spare])<=50
        self.high=self.high+1 if congested and free else 0
        self.proposed=spare if self.high>=2 and t-self.last>=4 else None
    def commit(self,t,target):
        assert target==self.proposed and target!=self.current
        self.moves.append(dict(time=t,source=self.current,target=target))
        self.current=target;self.high=0;self.proposed=None;self.last=t;self.total+=1
def loads(before,after):
    a={ln.split()[0]:[int(v) for v in ln.split()[1:]] for ln in before}
    b={ln.split()[0]:[int(v) for v in ln.split()[1:]] for ln in after}
    out={}
    for i in (1,3,5,7):
        k='cpu'+str(i);d=[y-x for x,y in zip(a[k],b[k])]
        total=sum(d[:8])
        if total<=0 or any(v<0 for v in d[:8]):return {}
        out[i]=100*(total-d[3]-d[4])/total
    return out
