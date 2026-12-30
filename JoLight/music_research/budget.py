# SPDX-License-Identifier: EUPL-1.2
"""Research scheduler. Decisions use completed tick measurements only."""
from collections import deque
from math import isfinite
class Budget:
    def __init__(self):
        self.level=0;self.samples=deque(maxlen=50);self.good=0;self.changes=deque(maxlen=128);self.total_changes=0;self.tick=0;self.level_ticks=[0]*4
    def observe(self,t,ms,timely):
        self.tick+=1;self.level_ticks[self.level]+=1
        self.samples.append((ms,timely))
        if self.tick%50:return
        bad=sum(not ok or not isfinite(v) or v>20 for v,ok in self.samples)
        old=self.level
        if bad>=5:
            self.level=min(3,self.level+1);self.good=0
        elif bad>=2:
            self.good=0;self.level=max(1,self.level)
        elif bad==0:
            self.good+=1
            if self.good>=3:
                self.level=max(0,self.level-1);self.good=0
        else:self.good=0
        if old!=self.level:
            self.total_changes+=1;self.changes.append(dict(time=t,level=self.level,bad=bad))
    def allows(self,name,k):
        if name=='context':return self.level==0
        if name=='key':return self.level<2 or (k+1)%1500==0
        if name=='motif':return self.level<3
        return True
