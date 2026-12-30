# SPDX-License-Identifier: EUPL-1.2
"""Bounded restart policy for an optional rhythm worker, no I/O.
Caller owns the child process and must reap it before starting another.
The policy never authorizes output or starts a show.
"""
from math import isfinite

class RestartBudget:
    def __init__(self):
        self.stop()
    def stop(self):
        self.active=False
        self.attempts=0
        self.due=None
        self.last=None
    def start(self):
        self.stop()
        self.active=True
    def step(self, now, dead, *, allow):
        if not self.active:return False
        if (allow is not True or type(dead) is not bool or not isfinite(now) or
            (self.last is not None and now<self.last)):
            self.stop()
            return False
        self.last=now
        if not dead:
            self.due=None
            return False
        if self.attempts>=3:return False
        if self.due is None:
            self.due=now+(.5,1.,2.)[self.attempts]
        if now<self.due:return False
        self.attempts+=1
        self.due=None
        return True
