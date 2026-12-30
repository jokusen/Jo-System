# SPDX-License-Identifier: EUPL-1.2
"""Conservative confidence in observed musical bar phase, no prediction or I/O.

This is consistency, not a calibrated model probability. Repeated wrong
observations can still be wrong. Only observed, not inferred, downbeats pass.
"""
from collections import deque
from math import isfinite
from statistics import median

class DownbeatTrust:
    def __init__(self):
        self.reset()
    def reset(self):
        self.beats=0
        self.last_down=None
        self.last_time=None
        self.periods=deque(maxlen=4)
        self.meters=deque(maxlen=3)
        self.locked_meter=None
    def observe(self,t,downbeat):
        if not isfinite(t) or type(downbeat) is not bool:
            self.reset()
            return None
        if self.last_time is not None:
            dt=t-self.last_time
            if not .25<=dt<=1.3:
                self.reset()
            elif len(self.periods)>=3 and abs(dt-median(self.periods))>min(.10,.18*median(self.periods)):
                self.reset()
            else:
                self.periods.append(dt)
        self.last_time=t
        self.beats+=1
        if downbeat:
            if self.last_down is not None:
                meter=self.beats-self.last_down
                if meter not in (3,4,5,6,7):
                    self.meters.clear()
                    self.locked_meter=None
                else:
                    if self.meters and meter!=self.meters[-1]:
                        self.meters.clear()
                        self.locked_meter=None
                    self.meters.append(meter)
                    if len(self.meters)==3 and len(set(self.meters))==1 and len(self.periods)>=3:
                        self.locked_meter=meter
            self.last_down=self.beats
            return True if self.locked_meter is not None else None
        if self.locked_meter is not None and self.beats-self.last_down>=self.locked_meter:
            self.locked_meter=None
            self.meters.clear()
        return False if self.locked_meter is not None else None
