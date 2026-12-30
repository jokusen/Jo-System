# SPDX-License-Identifier: EUPL-1.2
"""Optional best-effort rhythm boundary, not a safety/output controller.
The existing show owner must stop on source_valid=False or any output gate.
Only fresh audio permits energy-only continuity. No queue or device I/O.
"""
from dataclasses import dataclass, replace
from math import isfinite
from .rhythm_bridge import RhythmBridge, RhythmEvent

@dataclass(frozen=True)
class ModelReply:
    epoch: int
    sequence: int
    reset: bool
    available: float
    events: tuple[RhythmEvent, ...] = ()

@dataclass(frozen=True)
class ContinuitySample:
    features: object
    source_valid: bool
    state: str
    reason: str

class RhythmContinuity:
    # 25 consecutive on-time frames after a fresh model reset. Not confidence
    # in the inferred meter; the separate DownbeatTrust still applies.
    warmup_frames = 25
    def __init__(self):
        self.bridge = RhythmBridge()
        self.epoch = 0
        self.stop()
    def stop(self, reason="STOPPED"):
        self.active = False
        self.epoch += 1
        self.needs_reset = True
        self.healthy = 0
        self.last_now = self.last_feature = self.last_sequence = None
        self.bridge.stop(reason)
        self.reason = reason
    def start(self):
        self.stop("WARMUP")
        self.active = True
    def _degrade(self, reason):
        if not self.needs_reset:
            self.epoch += 1
        self.needs_reset = True
        self.healthy = 0
        self.bridge.stop(reason)
        self.reason = reason
    def _safe(self, f):
        # Even if the caller ignores source_valid, never return an old beat.
        valid = self.active
        f = replace(f, beat=False, bpm=0., beat_confidence=0.,
            bar_index=0, beat_in_bar=0, rhythm_observed=True,
            downbeat=None, rhythm_degraded=True)
        return ContinuitySample(f, valid, "ENERGY_ONLY" if valid else "STOPPED", self.reason)
    def step(self, f, now, sequence, reply=None, *, allow=True):
        if not self.active:
            return self._safe(f)
        try:
            values = [float(getattr(f,k)) for k in ("timestamp","rms","peak","energy","bass","mid","high","spectral_flux")]
            if (allow is not True or not isfinite(now) or not all(isfinite(x) for x in values)
                or min(values[1:])<0 or max(values[3:7])>1
                or f.timestamp>now+1e-8 or now-f.timestamp>.1
                or type(sequence) is not int or sequence<0
                or (self.last_sequence is not None and sequence!=self.last_sequence+1)
                or (self.last_now is not None and (now<=self.last_now or now-self.last_now>.1))
                or (self.last_feature is not None and f.timestamp<=self.last_feature)):
                self.stop("AUDIO_OR_GATE_FAULT")
                return self._safe(f)
        except (ValueError,TypeError,AttributeError,OverflowError):
            self.stop("AUDIO_OR_GATE_FAULT")
            return self._safe(f)
        self.last_now,self.last_feature,self.last_sequence=now,f.timestamp,sequence
        # The 17ms absolute reply deadline is supplied by the existing audio
        # clock. Only the matching epoch/sequence and explicit reset can recover.
        try:
            if (not isinstance(reply,ModelReply) or type(reply.epoch) is not int
                or type(reply.sequence) is not int or type(reply.reset) is not bool
                or reply.epoch!=self.epoch or reply.sequence!=sequence
                or reply.reset!=self.needs_reset
                or not isfinite(reply.available)
                or reply.available<f.timestamp-1e-8
                or reply.available>now+1e-8
                or reply.available-f.timestamp>.017+1e-8
                or len(reply.events)>1):
                self._degrade("MISSING_OR_LATE_REPLY")
                return self._safe(f)
            for e in reply.events:
                if (not isinstance(e,RhythmEvent) or not isfinite(e.time)
                    or not isfinite(e.available) or type(e.downbeat) is not bool
                    or abs(e.available-reply.available)>1e-8
                    or now-e.time>.070 or e.time-e.available>.1):
                    self._degrade("INVALID_EVENT")
                    return self._safe(f)
            if self.needs_reset:
                self.needs_reset=False
                self.bridge.start()
            self.healthy=min(self.healthy+1,self.warmup_frames+1)
            if self.healthy<=self.warmup_frames:
                self.reason="WARMUP"
                return self._safe(f)
            result=self.bridge.step(f,now,reply.events)
            if not result.source_valid:
                self._degrade("RHYTHM_FAULT")
                return self._safe(f)
            self.reason="ACTIVE"
            return ContinuitySample(replace(result.features,rhythm_degraded=False),True,"RHYTHM",self.reason)
        except (ValueError,TypeError,AttributeError,OverflowError):
            self._degrade("INVALID_REPLY")
            return self._safe(f)
