# SPDX-License-Identifier: EUPL-1.2
"""Original bounded file-fed motif/key/context observation worker.

No device, network, automatic model download or arbitrary exec loader.
The CLI handles only explicit local motif input; optional model callbacks
must be supplied by an already authorized caller. They do not grant cues.
"""
import argparse
import json
from math import isfinite
import sys
import time
from pathlib import Path

import numpy as np
from .stream_v2 import Scanner

REQUEST_LIMIT=4096
GALLERY_LIMIT=128*1024
WINDOWS={"motif":4800,"key":15*22050,"context":4*24000}
RATES={"motif":24000,"key":22050,"context":24000}


def gallery_check(value):
    if type(value) not in (list,tuple) or not 2<=len(value)<=32:
        raise ValueError("gallery size")
    result=[]
    for notes in value:
        if type(notes) not in (list,tuple) or not 6<=len(notes)<=64:
            raise ValueError("gallery template length")
        last=0.;group=[]
        for item in notes:
            if type(item) not in (list,tuple) or len(item)!=3:
                raise ValueError("gallery template")
            pitch,a,b=item
            if (type(pitch) is not int or not 0<=pitch<44 or type(a) not in (int,float)
                    or type(b) not in (int,float) or not isfinite(a) or not isfinite(b)
                    or not last<=a<b<=1):
                raise ValueError("gallery template bounds")
            group.append((pitch,float(a),float(b)));last=b
        result.append(tuple(group))
    return tuple(result)


def _pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError("duplicate JSON field")
        result[key]=value
    return result

def _request(value):
    if type(value) is not dict or set(value) not in ({"seq","gen","end"},{"seq","gen","end","stall"}):
        raise ValueError("request shape")
    if any(type(value[k]) is not int or not 0<=value[k]<2**53 for k in ("seq","gen","end")):
        raise ValueError("invalid request")
    if value.get("stall",False) is not False:
        raise ValueError("test stall is not a worker command")
    return value["seq"],value["gen"],value["end"]


class Worker:
    """One explicit, completed window per request; only current observations."""
    def __init__(self,mode,pcm,*,gallery=None,key_model=None,key_map=None,context_model=None):
        if mode not in WINDOWS:raise ValueError("mode")
        if not isinstance(pcm,np.ndarray) or pcm.ndim!=1 or pcm.dtype!=np.float32:
            raise ValueError("mono float32 PCM required")
        self.mode=mode;self.pcm=pcm
        if mode=="motif":
            self.scanner=Scanner(gallery_check(gallery))
        elif mode=="key":
            if (not callable(key_model) or type(key_map) not in (tuple,list) or len(key_map)!=24
                    or any(type(k) is not str or not 0<len(k)<=24 for k in key_map)):
                raise ValueError("explicit key inference and label map required")
            self.key_model=key_model;self.key_map=tuple(key_map)
        else:
            if not callable(context_model):raise ValueError("explicit context inference required")
            self.context_model=context_model
        self.last=-1;self.epoch=-1;self.last_end=-1;self.origin=0;self.failed=False

    def request(self,value):
        if self.failed:raise ValueError("worker stopped after a fault")
        try:return self._process(value)
        except Exception:
            self.failed=True
            if self.mode=="motif":self.scanner.reset()
            raise

    def _process(self,value):
        seq,gen,end=_request(value);n=WINDOWS[self.mode]
        if seq<=self.last or gen<self.epoch or end< n or end>len(self.pcm) or end<=self.last_end:
            raise ValueError("stale request or invalid completed window")
        q=np.array(self.pcm[end-n:end],dtype=np.float32,copy=True)
        if q.shape!=(n,) or not np.isfinite(q).all():
            raise ValueError("invalid PCM window")
        t=time.monotonic();events=[]
        if self.mode=="motif":
            # Never concatenate separated PCM segments into fictitious motifs.
            if gen!=self.epoch or seq!=self.last+1 or end!=self.last_end+n:
                self.scanner.reset();self.origin=end-n
            for a in range(0,n,480):
                for e in self.scanner.feed(q[a:a+480]):
                    shift=self.origin/24000
                    events.append(dict(e,start=e["start"]+shift,end=e["end"]+shift,
                                       available=e["available"]+shift))
        elif self.mode=="key":
            q/=max(float(np.max(abs(q))),1e-8)
            v=np.asarray(self.key_model(q.reshape(1,1,-1)))
            if v.shape!=(1,24) or not np.isfinite(v).all() or np.any(v<0) or abs(float(v.sum())-1)>1e-4:
                raise ValueError("invalid key probabilities")
            events=[dict(key=self.key_map[int(v.argmax())],end=end/22050)]
        else:
            v=np.asarray(self.context_model(q.reshape(1,-1)))
            if v.shape!=(1,100,1024) or not np.isfinite(v).all():
                raise ValueError("invalid context embedding")
            norm=float(np.linalg.norm(v.astype(np.float64).mean(axis=1)))
            if not isfinite(norm):raise ValueError("invalid context norm")
            events=[dict(norm=norm,end=end/24000)]
        self.last=seq;self.epoch=gen;self.last_end=end
        return dict(seq=seq,gen=gen,events=events,ms=(time.monotonic()-t)*1000)


def serve(inp,out,worker):
    out.write("READY\n");out.flush()
    while True:
        line=inp.readline(REQUEST_LIMIT+1)
        if not line:return
        if len(line)>REQUEST_LIMIT or not line.endswith("\n"):
            raise ValueError("invalid request line")
        result=worker.request(json.loads(line,object_pairs_hook=_pairs))
        out.write(json.dumps(result,allow_nan=False,separators=(",",":"))+"\n");out.flush()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audio",type=Path,required=True,help="Explicit local mono 24 kHz float32 .npy")
    parser.add_argument("--gallery",type=Path,required=True,help="Explicit local motif template JSON")
    args=parser.parse_args()
    with args.gallery.open("rb") as f:raw=f.read(GALLERY_LIMIT+1)
    if len(raw)>GALLERY_LIMIT:raise ValueError("gallery file too large")
    gallery=json.loads(raw)
    pcm=np.load(args.audio,mmap_mode="r",allow_pickle=False)
    serve(sys.stdin,sys.stdout,Worker("motif",pcm,gallery=gallery))


if __name__=="__main__":
    try:main()
    except (ValueError,TypeError,OSError,KeyError,RuntimeError):
        sys.stderr.write("OBSERVATION_WORKER_STOPPED\n");raise SystemExit(2)
