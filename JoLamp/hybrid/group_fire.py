# SPDX-License-Identifier: EUPL-1.2-or-later
"""Pure group planner; returns Art-Net universe byte arrays, never sends."""
from dataclasses import dataclass, replace
from math import sin, tau, isfinite
from hashlib import sha256
from .musicfire_v02 import MusicFireV02, encode_extended, FireParameters, u8
from .artnet_frame import CHANNELS, frame

@dataclass(frozen=True)
class Lamp:
    identity: str
    universe: int
    address: int
    position: float
    # Capability record supplied by a future, independently verified discovery layer.
    verified_v02: bool=False

class Group:
    def __init__(self, lamps, *, reserved_universes, preset=11, style="organic"):
        self.lamps=tuple(lamps)
        if not self.lamps or style not in ("sync","organic","wave"):
            raise ValueError("group configuration")
        allowed=frozenset(reserved_universes)
        if any(type(u) is not int or not 0<=u<=32767 for u in allowed):raise ValueError("universe")
        seen=set();occupied={}
        for lamp in self.lamps:
            if not isinstance(lamp,Lamp) or not isinstance(lamp.identity,str) or not lamp.identity.strip() or lamp.identity in seen:raise ValueError("identity")
            if lamp.verified_v02 is not True:raise ValueError("unverified protocol")
            if type(lamp.universe) is not int or lamp.universe not in allowed:raise ValueError("reserved universe")
            if type(lamp.address) is not int or not 1<=lamp.address<=513-CHANNELS:raise ValueError("address")
            if not isfinite(lamp.position) or not 0<=lamp.position<=1:raise ValueError("position")
            seen.add(lamp.identity)
            a=lamp.address-1
            slots=occupied.setdefault(lamp.universe,[])
            if any(a<b+CHANNELS and b<a+CHANNELS for b in slots):raise ValueError("overlap")
            slots.append(a)
        self.style=style
        self.control=MusicFireV02(preset)
        self.positive=False
    def start(self, now):
        self.control.start(now);self.positive=False
    def stop(self):
        self.control.stop();self.positive=False
        return self._dark()
    def _pack(self, entries):
        data={}
        for l,p in zip(self.lamps,entries,strict=True):
            universe=data.setdefault(l.universe,bytearray(512))
            a=l.address-1
            universe[a:a+CHANNELS]=p
        return {u:bytes(d) for u,d in data.items()}
    def _dark(self):
        return self._pack([frame(mode=64,dimmer=0)]*len(self.lamps))
    def update(self, features, now, *, output_enabled=False, show_active=False, blackout=True, master=1.):
        # Shared filter and palette; no per-lamp beat detection or brightness pulsation.
        c,p=self.control.update_extended(features,now,output_enabled=output_enabled is True,show_active=show_active is True,blackout=blackout is not False,master=master)
        if not self.control.armed:return self.stop()
        if c.dimmer==0:
            # Do not place zeros for a ramping lamp inside another lamp's universe.
            if self.positive:return self.stop()
            return {}
        self.positive=True
        payload=[]
        for lamp in self.lamps:
            cmd,params=c,p
            if self.style=="organic":
                phase=int.from_bytes(sha256(lamp.identity.encode()).digest()[:4],"big")/(2**32)*tau
                sway=sin((now-self.control.started)*1.6+phase)
                cmd=replace(c,intensity=u8(c.intensity+12*sway))
                params=replace(p,height=u8(p.height+10*sway),wind=u8(p.wind+15*sway))
            elif self.style=="wave":
                period=1.5
                # One slow wave over the ordered normalized physical positions.
                # This is a spatial pattern, not a phase-locked beat tracker.
                wave=.5+.5*sin(tau*((now-self.control.started)/period-lamp.position))
                cmd=replace(c,intensity=u8(c.intensity*(.72+.28*wave)))
                params=replace(p,height=u8(p.height*(.65+.35*wave)))
            payload.append(encode_extended(cmd,params,protocol_verified=lamp.verified_v02))
        return self._pack(payload)
