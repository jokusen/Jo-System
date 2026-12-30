# SPDX-License-Identifier: EUPL-1.2
"""Experimental bounded file-fed PCM pipeline. No capture or output devices."""
import math
import torch
import torchaudio
from torch.nn import functional as F
from beat_this.preprocessing import LogMelSpect

class StreamingMel:
    def __init__(self,rate):
        if rate not in (16000,22050,44100,48000):
            raise ValueError("unsupported rate")
        self.rate=rate
        self.stride=rate//math.gcd(rate,22050)
        self.resampler=torchaudio.transforms.Resample(rate,22050,dtype=torch.float32)
        self.width=getattr(self.resampler,"width",0)
        transform=LogMelSpect(device="cpu").spect_class
        self.window=transform.spectrogram.window
        self.fb=transform.mel_scale.fb
        self.reset()
    def reset(self):
        self.raw=torch.zeros(self.width)
        self.pcm=torch.empty(0)
        self.started=False
        self.received=0
        self.frames=0
    def push(self,chunk):
        if (chunk.ndim!=1 or not 0<chunk.numel()<=self.rate//50
            or chunk.dtype!=torch.float32 or chunk.device.type!="cpu"
            or not torch.isfinite(chunk).all()):
            self.reset()
            raise ValueError("invalid input; state cleared")
        self.received+=len(chunk)
        if self.rate==22050:
            y=chunk
        else:
            self.raw=torch.cat([self.raw,chunk])
            k=self.resampler.kernel.shape[-1]
            n=max(0,(len(self.raw)-k)//self.stride+1)
            if not n:
                return []
            y=F.conv1d(self.raw[:(n-1)*self.stride+k][None,None],self.resampler.kernel,stride=self.stride).transpose(1,2).reshape(-1)
            self.raw=self.raw[n*self.stride:].clone()
        self.pcm=torch.cat([self.pcm,y])
        if not self.started:
            if len(self.pcm)<=512:
                return []
            self.pcm=torch.cat([self.pcm[1:513].flip(0),self.pcm])
            self.started=True
        out=[]
        while len(self.pcm)>=1024:
            z=torch.fft.rfft(self.pcm[:1024]*self.window).abs()/math.sqrt(1024)
            mel=torch.log1p(1000*(z@self.fb))
            out.append((self.frames,mel.reshape(1,1,128),self.received/self.rate))
            self.frames+=1
            self.pcm=self.pcm[441:].clone()
        return out

class ShiftedLocalMax:
    def __init__(self):
        self.reset()
    def reset(self):
        self.last=-1
        self.last_beat=-10**9
        self.last_down=-10**9
        self.window=[]
    def step(self,idx,beat,down):
        if idx!=self.last+1 or not math.isfinite(beat) or not math.isfinite(down):
            self.reset()
            raise ValueError("invalid event sequence")
        self.last=idx
        self.window.append((beat,down))
        self.window=self.window[-3:]
        if len(self.window)<3:
            return None
        a,b,c=self.window
        if b[0]>=1 and b[0]>=max(a[0],c[0]) and idx-self.last_beat>=5:
            self.last_beat=idx
            db=max(x[1] for x in self.window)>=1 and idx-self.last_down>=10
            if db:
                self.last_down=idx
            return idx/50.,db
        return None
