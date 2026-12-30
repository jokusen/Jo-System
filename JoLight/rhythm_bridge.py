# SPDX-License-Identifier: EUPL-1.2
"""Experimental single-source event handoff for the existing AudioFeatures.
No device, transport, thread, external queue or prediction. A pending early event
belongs to the current session only. A host-level watchdog is still required.
"""
from collections import deque
from dataclasses import dataclass,replace
from statistics import median
import math
from .rhythm_trust import DownbeatTrust
@dataclass(frozen=True)
class RhythmEvent:
    time:float
    available:float
    downbeat:bool
@dataclass(frozen=True)
class RhythmSample:
    features:object
    downbeat:bool|None
    source_valid:bool
    reason:str

class RhythmBridge:
    def __init__(self):
        self.generation=0
        self.trust=DownbeatTrust()
        self.stop()
    def stop(self,reason="STOPPED"):
        self.active=False;self.reason=reason;self.pending=None
        self.trust.reset()
        self.last_now=None;self.last_event=None;self.last_feature=None
        self.intervals=deque(maxlen=4)
        self.bar=-1;self.in_bar=None;self.quiet_since=None
    def start(self):
        self.stop();self.generation+=1;self.active=True;self.reason="ACTIVE"
    def _clear_rhythm(self):
        self.pending=None;self.last_event=None;self.intervals.clear()
        self.trust.reset()
        self.bar=-1;self.in_bar=None
    def _out(self,f,beat=False,bpm=0.,conf=0.,down=None):
        return RhythmSample(replace(f,beat=beat,bpm=bpm,beat_confidence=conf,
            bar_index=max(0,self.bar),beat_in_bar=self.in_bar or 0,
            rhythm_observed=True,downbeat=(down if beat else (False if self.trust.locked_meter is not None else None))),down,self.active,self.reason)
    def step(self,f,now,events=(),*,allow=True):
        if not self.active:return self._out(f)
        try:
            if (allow is not True or not math.isfinite(now) or
                (self.last_now is not None and (now<=self.last_now or now-self.last_now>.1)) or
                not all(math.isfinite(float(getattr(f,k))) for k in ("timestamp","rms","energy","bass","mid","high")) or
                min(f.rms,f.energy,f.bass,f.mid,f.high)<0 or max(f.energy,f.bass,f.mid,f.high)>1 or
                f.timestamp>now+1e-8 or now-f.timestamp>.1 or
                (self.last_feature is not None and f.timestamp<=self.last_feature)):
                self.stop("GATE_OR_CLOCK_OR_FEATURE");return self._out(f)
            self.last_now=now;self.last_feature=f.timestamp
            if f.rms<=1e-4:
                if self.quiet_since is None:self.quiet_since=now
            else:self.quiet_since=None
            if self.quiet_since is not None and now-self.quiet_since>=.12:
                self.pending=None
                # Short gaps veto cues and hide BPM, but must not erase the
                # interval history of staccato music. Long silence resets it.
                if now-self.quiet_since>=.75:self._clear_rhythm()
                return self._out(f)
            if self.last_event is not None and now-self.last_event>1.3:self._clear_rhythm()
            if len(events)>1:raise ValueError("ambiguous events")
            if events:
                e=events[0]
                if (not math.isfinite(e.time) or not math.isfinite(e.available) or
                    type(e.downbeat) is not bool or e.available>now+1e-8 or
                    e.time-e.available>.1 or e.available-e.time>.15 or
                    now-e.available>.1 or self.pending is not None or
                    (self.last_event is not None and e.time<=self.last_event)):
                    raise ValueError("invalid or duplicate event")
                self.pending=e
            beat=False;down=None
            if self.pending is not None and self.pending.time<=now+1e-8:
                e=self.pending;self.pending=None
                if now-e.time>.070:raise ValueError("stale cue")
                if self.last_event is not None:
                    dt=e.time-self.last_event
                    if .25<=dt<=1.3:self.intervals.append(dt)
                    else:self.intervals.clear();self.bar=-1;self.in_bar=None
                self.last_event=e.time;beat=True;down=self.trust.observe(e.time,e.downbeat)
                if down is True:
                    self.bar+=1;self.in_bar=0
                elif down is None:
                    self.bar=-1;self.in_bar=None
                elif self.in_bar is not None:self.in_bar+=1
                if self.in_bar is not None and self.in_bar>15:self.in_bar=None;self.bar=-1
            bpm=conf=0.
            if len(self.intervals)>=3:
                period=median(self.intervals)
                if max(abs(x-period) for x in self.intervals)<=min(.08,.15*period):
                    bpm=60/period
                    # Conservative stability heuristic, not model probability.
                    conf=.8
            return self._out(f,beat,bpm,conf,down)
        except (ValueError,TypeError,AttributeError,OverflowError):
            self.stop("EVENT_FAULT");return self._out(f)
