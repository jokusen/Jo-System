# SPDX-License-Identifier: EUPL-1.2
"""Experimental rhythm advisory. No capture, output, worker or hardware API.
One owner supplies mono PCM and the input clock. All faults latch stopped.
Absolute event timestamps and actual delivery timestamps are separate.
"""
from dataclasses import dataclass
import math
import time
import torch
from .incremental import IncrementalBeatThis
from .streaming_audio import StreamingMel,ShiftedLocalMax

@dataclass(frozen=True)
class RhythmEvent:
    generation: int
    event_time: float
    available_time: float
    downbeat: bool

class RhythmAdvisory:
    def __init__(self,model,rate,clock=time.monotonic,max_age=.1):
        if not math.isfinite(max_age) or max_age<=0:
            raise ValueError("invalid age budget")
        self.mel=StreamingMel(rate)
        self.model=IncrementalBeatThis(model)
        self.post=ShiftedLocalMax()
        self.rate=rate
        self.clock=clock
        self.max_age=max_age
        self.generation=0
        self.active=False
        self.reason="NOT_STARTED"
        self.origin=None
        self.next_sample=0
        self.last_available=None
    def _clear(self):
        self.active=False
        self.mel.reset()
        self.model.reset()
        self.post.reset()
        self.origin=None
        self.next_sample=0
        self.last_available=None
    def stop(self,reason="STOPPED"):
        self._clear()
        self.reason=reason
    def start(self,origin):
        self.stop()
        now=self.clock()
        if not math.isfinite(origin) or not math.isfinite(now) or origin>now or now-origin>self.max_age:
            self.reason="INVALID_START_CLOCK"
            return False
        self.generation+=1
        self.origin=origin
        self.reason="ACTIVE"
        self.active=True
        return True
    @torch.inference_mode()
    def push(self,first_sample,chunk):
        if not self.active:
            return ()
        try:
            if type(first_sample) is not int or first_sample!=self.next_sample:
                self.stop("SAMPLE_GAP_OR_REPLAY")
                return ()
            if not isinstance(chunk,torch.Tensor) or chunk.ndim!=1 or not 0<chunk.numel()<=self.rate//50:
                self.stop("INVALID_PCM")
                return ()
            ready=self.origin+(first_sample+chunk.numel())/self.rate
            now=self.clock()
            if not math.isfinite(now) or now<ready-1e-6 or now-ready>self.max_age or (self.last_available is not None and now<self.last_available):
                self.stop("CLOCK_OR_STALE_PCM")
                return ()
            frames=self.mel.push(chunk)
            self.next_sample+=chunk.numel()
            events=[]
            for idx,spec,_ in frames:
                logits=self.model.step(spec)
                beat=float(logits["beat"][0,0]);down=float(logits["downbeat"][0,0])
                q=self.post.step(idx,beat,down)
                at=self.clock()
                if not math.isfinite(at) or at<now or at-ready>self.max_age:
                    self.stop("CLOCK_OR_STALE_INFERENCE")
                    return ()
                self.last_available=at
                if q is not None:
                    ts=self.origin+q[0]
                    if at<ts or at-ts>self.max_age:
                        self.stop("STALE_EVENT")
                        return ()
                    events.append(RhythmEvent(self.generation,ts,at,q[1]))
            return tuple(events)
        except Exception:
            self.stop("INVALID_PCM_OR_MODEL_ERROR")
            return ()
