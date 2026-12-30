# SPDX-License-Identifier: EUPL-1.2-or-later
"""Candidate encoder for negotiated v0.2 only; no network I/O."""
from dataclasses import dataclass
from math import exp
from . import musicfire
from . import artnet_frame

@dataclass(frozen=True)
class FireParameters:
    height: int
    wind: int
    spread: int

def u8(v): return round(max(0,min(255,v)))

class MusicFireV02(musicfire.MusicFire):
    """Reuse the existing audio filter; extend effect controls without more pixels."""
    def stop(self):
        super().stop()
        self.params=FireParameters(125,45,165)
        self.had_positive=False
    def update_extended(self, f, now, **gates):
        previous=self.last_time
        command=self.update(f,now,**gates)
        if not self.armed:
            return command,self.params
        if command.dimmer==0 and self.had_positive:
            self.stop()
            return musicfire.FireCommand(),self.params
        self.had_positive |= command.dimmer>0
        dt=min(.25,max(0,now-previous))
        height=65+95*self.energy+60*self.bass+35*self.pulse
        wind=15+140*self.mid+50*self.high
        spread=90+90*self.energy+65*self.bass
        # Smooth wind and spread; quick height response to beats.
        alpha=1-exp(-dt/.22)
        p=self.params
        self.params=FireParameters(u8(p.height+alpha*(height-p.height)),u8(p.wind+alpha*(wind-p.wind)),u8(p.spread+alpha*(spread-p.spread)))
        return command,self.params

def encode_extended(command, params, *, protocol_verified=False):
    if protocol_verified is not True:
        raise ValueError("JoLamp v0.2 capability not verified")
    # Explicit dark intent, not local fallback. Zero locks managed mode.
    if command.mode==64:
        return artnet_frame.frame(mode=64,dimmer=0)
    if command.mode!=128:
        raise ValueError("expected MusicFire effect")
    # During positive ramp-up do not send a zero frame that would lock the device.
    if command.dimmer==0:
        return None
    d=bytearray(musicfire.MusicFire.encode(command,artnet_frame))
    d[1]=160
    d[11:15]=bytes((params.height,params.wind,params.spread,0xa2))
    return bytes(d)
