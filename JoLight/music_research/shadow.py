# SPDX-License-Identifier: EUPL-1.2
"""Diagnostic-only continuity of model observations. No output authority."""
from math import isfinite
from ..rhythm_trust import DownbeatTrust
class Shadow:
    def __init__(self):self.reset()
    def reset(self):
        self.trust=DownbeatTrust();self.mark=None;self.quiet=None;self.last=None;self.last_now=None
    def step(self,now,rms,event,accepted,valid=True):
        if (valid is not True or type(now) not in (int,float) or type(rms) not in (int,float)
                or not isfinite(now) or not isfinite(rms) or rms<0
                or (self.last_now is not None and now<self.last_now)):
            self.reset();return False
        self.last_now=now
        if rms<=1e-4:
            if self.quiet is None:self.quiet=now
        else:self.quiet=None
        if self.quiet is not None and now-self.quiet>=.12:
            self.mark=None
            if now-self.quiet>=.75:self.trust.reset();self.last=None
            return False
        if self.last is not None and now-self.last>1.3:
            self.trust.reset();self.last=None;self.mark=None
        if self.mark is not None and now-self.mark>.070:self.mark=None
        if event is not None:
            if type(event) not in (tuple,list) or len(event)!=2:
                self.reset();return False
            t,d=event
            if type(t) not in (int,float) or not isfinite(t) or type(d) is not bool or not -.070<=t-now<=.1 or (self.last is not None and t<=self.last):
                self.reset();return False
            self.last=t
            self.mark=t if self.trust.observe(t,d) is True else None
        # The diagnostic cannot promote a beat not emitted by existing continuity.
        if (type(accepted) in (int,float) and isfinite(accepted) and self.mark is not None
                and 0<=now-accepted<=.070 and abs(accepted-self.mark)<1e-8):
            self.mark=None;return True
        return False
