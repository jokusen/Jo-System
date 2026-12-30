# SPDX-License-Identifier: EUPL-1.2
"""Bounded, file-fed experiment. No authority to emit cues."""
from bisect import bisect_right
from dataclasses import dataclass
import struct
HEADER=struct.Struct('<QQQ?B') # session, seq, cue epoch, reset, PCM blocks
REPLY=struct.Struct('<QQQ?d??d') # only current block's event
BLOCK=441*4
class SessionGate:
    def __init__(self,boundaries):
        if not boundaries or boundaries[0]!=0 or boundaries!=sorted(set(boundaries)):raise ValueError('boundaries')
        self.boundaries=tuple(boundaries);self.session=0;self.previous=-1;self.epoch=-1
    def step(self,session,seq,epoch,reset,blocks):
        if any(type(n) is not int or n<0 for n in (session,seq,epoch,blocks)) or type(reset) is not bool or not session or blocks not in (1,2):raise ValueError('header')
        if session<self.session or epoch<self.epoch or seq<=self.previous:raise ValueError('old')
        new=session!=self.session
        first=seq-blocks+1
        segment=lambda k:bisect_right(self.boundaries,k)
        if first<0 or segment(first)!=segment(seq):raise ValueError('cross boundary batch')
        boundary=segment(seq)!=segment(self.previous)
        contiguous=first==self.previous+1
        if new or boundary or not contiguous:
            if not reset or blocks!=1:raise ValueError('hard reset required')
            hard=True
        else:
            if blocks==2 and not reset:raise ValueError('repair requires cue reset')
            if epoch!=self.epoch and not reset:raise ValueError('epoch')
            hard=False
        if new and epoch<=self.epoch:raise ValueError('new session epoch')
        self.session=session;self.previous=seq;self.epoch=epoch
        return hard
def packet(session,seq,epoch,reset,pcm):
    if len(pcm) not in (BLOCK,2*BLOCK):raise ValueError('PCM length')
    return HEADER.pack(session,seq,epoch,reset,len(pcm)//BLOCK)+pcm
def matches(reply,session,seq,epoch,reset):
    return reply[:4]==(session,seq,epoch,reset)
