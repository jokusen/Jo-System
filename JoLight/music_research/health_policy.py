# SPDX-License-Identifier: EUPL-1.2
"""Research policy: deadline evidence before migration; bounded outcome monitor."""
from collections import deque
from math import isfinite
from .core_policy import CorePolicy,CORES
class HealthPolicy(CorePolicy):
    def __init__(self):
        super().__init__()
        self.recent=deque(maxlen=100)
        self.review=None;self.outcomes=deque(maxlen=32);self.outcome_total=0
        self.blocked_until=-100.;self.denied=0
    def tick(self,t,ok):
        self.recent.append(bool(ok))
        if self.review is not None:
            self.review['post_total']+=1
            self.review['post_bad']+=not ok
            if self.review['post_total']==150:
                r=self.review
                before=r['pre_bad']/100
                after=r['post_bad']/150
                outcome='improved' if before-after>=.03 else 'worse' if after-before>=.03 else 'unchanged'
                self.outcomes.append(dict(r,completed=t,outcome=outcome))
                self.outcome_total+=1;self.review=None
                # Do not return blindly to the old core. Require fresh evidence
                # after cooldown, even following an unsuccessful trial.
                if outcome!='improved':self.blocked_until=t+4
    def observe(self,t,loads):
        super().observe(t,loads)
        if self.proposed is not None and (len(self.recent)<100 or sum(not x for x in self.recent)<5 or self.review is not None or t<self.blocked_until):
            self.proposed=None;self.denied+=1
    def commit(self,t,target):
        assert len(self.recent)==100 and sum(not x for x in self.recent)>=5 and self.review is None
        super().commit(t,target)
        self.review=dict(time=t,target=target,pre_bad=sum(not x for x in self.recent),post_total=0,post_bad=0)
