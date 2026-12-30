# SPDX-License-Identifier: EUPL-1.2
"""Original V0.1 grouped frame composition for offline preview only.

This module only returns byte arrays. No socket, transport, fixture discovery,
or permission to transmit any frame is created.
"""
from .artnet_frame import CHANNELS, frame
from JoLight.artdmx import build_packet

MAX_ENTRIES=64


def compose(entries, *, reserved_universes, output_enabled=False, show_active=False, blackout=True):
    """Validate all slots before returning complete reserved-universe previews.

    V0.1 MusicFire.encode returns None during a rounded-zero ramp. Omit a
    wholly absent active universe; refuse mixed absent/present commands rather
    than accidentally substituting zero bytes for one member of a group.
    Disabled gates always return explicit dark mode for every declared slot.
    """
    if type(reserved_universes) not in (set,frozenset,list,tuple) or len(reserved_universes)>MAX_ENTRIES:
        raise ValueError("reserved universes")
    if any(type(u) is not int or not 0<=u<=32767 for u in reserved_universes):
        raise ValueError("universe")
    allowed=frozenset(reserved_universes)
    occupied={}
    dark=frame(mode=64,dimmer=0,color=(0,0,0,0),transition=0)
    active=output_enabled is True and show_active is True and blackout is False
    for i,entry in enumerate(entries):
        if i>=MAX_ENTRIES or type(entry) not in (tuple,list) or len(entry)!=3:
            raise ValueError("preview entry")
        universe,address,payload=entry
        if type(universe) is not int or universe not in allowed:raise ValueError("unreserved universe")
        if type(address) is not int or not 1<=address<=513-CHANNELS:raise ValueError("address")
        if payload is not None:
            if type(payload) is not bytes or len(payload)!=CHANNELS:
                raise ValueError("payload")
            if payload[1] not in (64,128) or payload[0]>28 or any(payload[11:]):
                raise ValueError("unapproved MusicFire command")
            if payload[1]==64 and (payload[0]!=0 or any(payload[2:6])):
                raise ValueError("invalid dark command")
            if payload[1]==128 and (not payload[0] or payload[6] not in range(8,13)):
                raise ValueError("invalid active command")
        slots=occupied.setdefault(universe,[])
        start=address-1;end=start+CHANNELS
        if any(start<b and end>a for a,b,_ in slots):raise ValueError("overlap")
        slots.append((start,end,payload if active else dark))
    result={}
    for universe,slots in occupied.items():
        absent=sum(p is None for _,_,p in slots)
        if absent:
            if absent!=len(slots):raise ValueError("incomplete active universe preview")
            continue
        data=bytearray(512)
        for start,end,payload in slots:data[start:end]=payload
        result[universe]=bytes(data)
    return result


def preview_packets(frames):
    """Encode existing full preview byte arrays; never transmit them."""
    if type(frames) is not dict or len(frames)>MAX_ENTRIES:
        raise ValueError("preview frame mapping")
    if any(type(data) is not bytes or len(data)!=512 for data in frames.values()):
        raise ValueError("complete preview universe required")
    return {u:build_packet(data,universe=u) for u,data in frames.items()}
