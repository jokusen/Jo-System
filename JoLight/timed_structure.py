# SPDX-License-Identifier: EUPL-1.2
"""Original optional causal time-based lighting states, not song semantics.

Offline candidate. Existing MusicStructureTracker/Brain and all output gates
are unchanged. Confidence is heuristic, never an output or cue permission.
"""
from math import expm1, isfinite
from .structure import StructureState

_MAX_GAP=.2
_TIME_EPS=1e-6 # only floating-point timestamp representation tolerance
_LABELS={"steady","break","build","drop","verse","chorus","intro","outro","bridge"}


def _number(value):
    return type(value) in (int,float) and 0<=value<=1e12 and isfinite(value)


class TimedMusicStructureTracker:
    """RMS-envelope candidate with time-based, rather than frame-based, windows."""

    def __init__(self, *, allow_explicit=False):
        if type(allow_explicit) is not bool:raise ValueError("invalid annotation mode")
        self.allow_explicit=allow_explicit
        self.reset()

    def reset(self,now=0.):
        if not _number(now):raise ValueError("invalid reset timestamp")
        self.state=StructureState("unknown",now,0.)
        self.last=self.last_now=self.active_since=None
        self.short=self.long=0.
        self.low_since=self.low_ref=None
        self.break_since=self.break_ref=None
        self.return_since=self.high_since=None
        self.build_since=self.drop_until=None
        self.quiet_since=None

    def _label(self,label,now,confidence):
        if label!=self.state.label:self.state=StructureState(label,now,confidence)
        else:self.state.confidence=confidence
        return label,confidence

    def update(self,f,now):
        t=getattr(f,"timestamp",None);r=getattr(f,"rms",None)
        if (not _number(t) or not _number(now) or not _number(r) or r>1.
                or t>now+_TIME_EPS or now-t>_MAX_GAP+_TIME_EPS):
            self.reset(now if _number(now) else 0.)
            return "unknown",0.
        dt=0. if self.last is None else t-self.last
        if self.last is not None and (not 0<dt<=_MAX_GAP+_TIME_EPS or now<self.last_now):
            self.reset(now)
            self.last=t;self.last_now=now
            return "unknown",0.
        self.last=t;self.last_now=now
        explicit=getattr(f,"section",None)
        if self.allow_explicit and isinstance(explicit,str) and explicit in _LABELS:
            self.reset(now)
            self.last=t;self.last_now=now
            return self._label(explicit,now,1.)
        p=r*r
        if r<=1e-4:
            if self.quiet_since is None:self.quiet_since=t
            if t-self.quiet_since>=10.-_TIME_EPS:
                self.reset(now);self.last=t;self.last_now=now;self.quiet_since=t-10.
                return "unknown",0.
        else:self.quiet_since=None
        if self.active_since is None:
            if r<.001:return self._label("unknown",now,0.)
            self.active_since=t;self.short=self.long=p
        elif 0<dt<=_MAX_GAP+_TIME_EPS:
            self.short+=-expm1(-dt/.25)*(p-self.short)
            self.long+=-expm1(-dt/3.5)*(p-self.long)
        if t-self.active_since<2.-_TIME_EPS:
            return self._label("unknown",now,0.)
        if self.break_ref is not None:
            ref=self.break_ref
            if t-self.break_since>=10.-_TIME_EPS:
                self.reset(now);self.last=t;self.last_now=now
                return "unknown",0.
            # A confirmed break was below 10% of its frozen power.
            # A separate 12% return threshold supplies actual upward
            # hysteresis rather than arming on the still-quiet envelope.
            if self.short>=max(1e-8,ref*.12):
                if self.return_since is None:self.return_since=t
            else:
                self.return_since=self.high_since=None
            if self.short>=max(1e-8,ref*.45):
                if self.high_since is None:self.high_since=t
                if t-self.high_since>=.16-_TIME_EPS:
                    fast=self.return_since is not None and self.high_since-self.return_since<=.55+_TIME_EPS
                    self.break_ref=self.break_since=self.return_since=self.high_since=None
                    self.low_since=self.low_ref=self.build_since=None
                    # A depressed long envelope would turn the same return
                    # into a second, spurious build after the drop.
                    self.long=max(self.long,self.short)
                    self.drop_until=t+1.5 if fast else None
                    return self._label("drop" if fast else "steady",now,.85 if fast else .55)
            else:self.high_since=None
            if self.return_since is not None and t-self.return_since>1.8+_TIME_EPS:
                self.break_ref=self.break_since=self.return_since=self.high_since=None
                self.low_since=self.low_ref=self.build_since=None
                self.long=max(self.long,self.short)
                return self._label("steady",now,.5)
            return self._label("break",now,.8)
        if self.drop_until is not None:
            if t<self.drop_until-_TIME_EPS:
                # Follow the sustained return while its short envelope settles.
                self.long=max(self.long,self.short)
                return self._label("drop",now,.85)
            self.drop_until=None
        if self.short<max(1e-8,(self.low_ref if self.low_ref is not None else self.long)*.10):
            if self.low_since is None:
                self.low_since=t;self.low_ref=self.long
            if t-self.low_since>=.8-_TIME_EPS:
                self.break_since=self.low_since;self.break_ref=max(1e-8,self.low_ref)
                self.return_since=self.high_since=self.build_since=None
                return self._label("break",now,.8)
        else:self.low_since=self.low_ref=None
        if self.long>1e-8 and self.short>1.5*self.long:
            if self.build_since is None:self.build_since=t
            if t-self.build_since>=.7-_TIME_EPS:return self._label("build",now,.7)
        else:self.build_since=None
        return self._label("steady",now,.55)
