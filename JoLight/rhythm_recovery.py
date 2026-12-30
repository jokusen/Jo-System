# SPDX-License-Identifier: EUPL-1.2
"""Experimental, opt-in continuity extension. No I/O or scheduling.

A late completion may acknowledge *model state* but never deliver an event.
Only the immediately previous contiguous PCM block may be acknowledged.
New cue epoch and full warmup still apply. The transport must explicitly
retag the worker cache, verify the reply and never skip input in that cache.
"""
from math import isfinite
from .rhythm_continuity import RhythmContinuity, ModelReply

class RhythmRecovery(RhythmContinuity):
    def __init__(self):
        self.eligible = None
        self.resumed = False
        self.state_acks = 0
        super().__init__()

    def stop(self, reason="STOPPED"):
        self.eligible = None
        self.resumed = False
        super().stop(reason)

    def step(self, f, now, sequence, reply=None, *, allow=True):
        prior = (self.epoch, sequence, self.needs_reset)
        self.eligible = None
        self.resumed = False
        r = super().step(f, now, sequence, reply, allow=allow)
        if (self.active and reply is None and r.reason == "MISSING_OR_LATE_REPLY"):
            self.eligible = prior
        return r

    def acknowledge_state(self, epoch, sequence, reset, next_sequence, now):
        """Call before next request, with a verified completed reply only.

        Events from that reply are not accepted here. Never use a reply
        after any intervening PCM tick or after a stopped show.
        """
        if (not self.active or not self.needs_reset or self.eligible is None
            or type(epoch) is not int or type(sequence) is not int
            or type(reset) is not bool or type(next_sequence) is not int
            or self.eligible != (epoch, sequence, reset)
            or self.last_sequence != sequence or next_sequence != sequence+1
            or not isfinite(now) or self.last_now is None
            or not self.last_now <= now <= self.last_now+.05):
            return False
        self.eligible = None
        self.needs_reset = False
        self.healthy = 0
        self.bridge.start()
        self.resumed = self.epoch != epoch
        self.reason = "WARMUP_STATE_ACK"
        self.state_acks += 1
        return True
