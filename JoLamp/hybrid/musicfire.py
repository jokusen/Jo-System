# SPDX-License-Identifier: EUPL-1.2-or-later
"""Offline JoLight AudioFeatures -> JoLamp V0.1 effect parameters; no I/O."""
from dataclasses import dataclass
from math import exp, isfinite

@dataclass(frozen=True)
class FireCommand:
    mode: int = 64
    dimmer: int = 0
    preset: int = 11
    speed: int = 95
    intensity: int = 145
    palette: int = 11
    color: tuple = (255,100,20,0)
    transition: int = 3

def unit(v):
    v=float(v)
    if not isfinite(v): raise ValueError("nonfinite audio")
    return min(1.,max(0.,v))

def approach(old, target, dt, attack, release):
    return old+(target-old)*(1-exp(-dt/(attack if target>old else release)))

class MusicFire:
    """Requires new explicit start after stop, blackout or invalid/stale input."""
    def __init__(self, preset=11):
        if preset not in (8,9,10,11,12): raise ValueError("matrix preset")
        self.preset=preset
        self.palette={8:35,9:36,10:36,11:11,12:6}[preset]
        self.stop()
    def stop(self):
        self.armed=False
        self.started=self.last_time=self.last_sample=self.last_beat=None
        self.energy=self.bass=self.mid=self.high=self.pulse=0.
        self.speed=95.; self.intensity=55.; self.dim=0.
        self.had_positive=False
    def start(self, now):
        if not isfinite(now): raise ValueError("clock")
        self.stop()
        self.started=self.last_time=now
        self.armed=True
    def update(self, f, now, *, output_enabled, show_active, blackout, master=1.):
        if not self.armed or blackout is not False or output_enabled is not True or show_active is not True:
            self.stop()
            return FireCommand()
        try:
            t=float(f.timestamp)
            if not all(isfinite(x) for x in (t,now)) or t<0 or t<=self.started or t>now or now-t>.5 or now<self.last_time or (self.last_sample is not None and t<self.last_sample):
                raise ValueError("invalid or stale timestamp")
            e,b,m,h=(unit(getattr(f,k)) for k in ("energy","bass","mid","high"))
            conf=unit(f.beat_confidence); sc=unit(f.structure_confidence)
            rms=float(f.rms); bpm=float(f.bpm)
            if not isfinite(rms) or rms<0 or not isfinite(bpm) or bpm<0: raise ValueError("audio")
            master=unit(master)
            if master == 0:
                raise ValueError("master disabled")
            beat=f.beat
            section=getattr(f,"section","unknown")
            if type(beat) is not bool or not isinstance(section,str):
                raise ValueError("invalid beat or section")
        except (ValueError,TypeError,AttributeError,OverflowError):
            self.stop()
            return FireCommand()
        dt=min(.25,now-self.last_time)
        fresh=self.last_sample is None or t>self.last_sample
        self.last_time=now; self.last_sample=t
        # Bands are relative energy in JoLight; silence must gate them.
        if rms<.003 or e<.025: e=b=m=h=0.
        else: e=.70*e+.30*unit(rms/.15)  # provisional input gain calibration
        self.energy=approach(self.energy,e,dt,.22,1.0)
        self.bass=approach(self.bass,b*e,dt,.10,.55)
        self.mid=approach(self.mid,m*e,dt,.30,.8)
        self.high=approach(self.high,h*e,dt,.10,.4)
        self.pulse*=exp(-dt/.35)
        if fresh and beat and e>.12 and b>.2 and (self.last_beat is None or t-self.last_beat>=.22):
            self.pulse=max(self.pulse,.45+.55*conf)
            self.last_beat=t
        bias={"break":-.18,"verse":-.05,"build":.14,"chorus":.12,"drop":.24}.get(section,0.)*sc
        tempo=unit((bpm-70)/110) if 70<=bpm<=180 else .3
        speed=min(215,max(55,75+65*self.mid+45*self.bass+30*tempo*conf+40*self.pulse+30*bias))
        intensity=min(235,max(40,55+85*self.energy+55*self.bass+35*self.high+40*self.pulse+55*bias))
        # Brightness follows slower musical energy, never beat pulses.
        dim=min(28,max(0,7+18*self.energy+8*bias))*master
        self.speed=approach(self.speed,speed,dt,.16,.5)
        self.intensity=approach(self.intensity,intensity,dt,.12,.55)
        self.dim=approach(self.dim,dim,dt,.7,1.3)
        brightness=min(round(self.dim),round(28*master))
        if brightness==0 and self.had_positive:
            self.stop()
            return FireCommand()
        self.had_positive |= brightness>0
        return FireCommand(128,brightness,self.preset,round(self.speed),round(self.intensity),self.palette)
    @staticmethod
    def encode(command, encoder):
        # A rounded-zero ramp is not a request to latch a managed receiver dark.
        if command.mode==128 and command.dimmer==0:
            return None
        return encoder.frame(mode=command.mode,dimmer=command.dimmer,color=command.color if command.dimmer else (0,0,0,0),preset=command.preset,speed=command.speed,intensity=command.intensity,palette=command.palette,transition=command.transition)
