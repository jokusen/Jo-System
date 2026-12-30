# SPDX-License-Identifier: EUPL-1.2
"""Bounded local child transport from the original paced research harness.

One outstanding request, no socket, no task queue, no arbitrary command input.
Only our own fixed JoLight worker commands. The caller owns the session.
"""
from collections import Counter
import json
import math
import os
from pathlib import Path
import select
import subprocess
import sys
import time

from .session_protocol import REPLY, packet, matches
from .telemetry import Histogram

BUFFER_LIMIT=32768
REQUEST_LIMIT=4096


class _Child:
    def __init__(self,command):
        self.pending=None;self.buf=b"";self.ready=False;self.count=Counter()
        self.latency=Histogram(10,500)
        self.closed=False
        env=dict(os.environ,PYTHONDONTWRITEBYTECODE="1",OMP_NUM_THREADS="1",
                 MKL_NUM_THREADS="1",OPENBLAS_NUM_THREADS="1",
                 CUDA_VISIBLE_DEVICES="",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",
                 TORCH_FORCE_WEIGHTS_ONLY_LOAD="1")
        self.p=subprocess.Popen(command,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL,bufsize=0)
        try:
            os.set_blocking(self.p.stdout.fileno(),False)
            os.set_blocking(self.p.stdin.fileno(),False)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.closed:return
        self.closed=True
        try:
            if self.p.poll() is None:
                try:self.p.terminate()
                except ProcessLookupError:pass
                try:self.p.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    try:self.p.kill()
                    except ProcessLookupError:pass
                    self.p.wait(timeout=2)
        finally:
            self.p.stdin.close();self.p.stdout.close()
            self.pending=None;self.buf=b"";self.ready=False

    def retire(self):
        # Signal only the owned child; never wait inside a paced optional tick.
        # The enclosing context reaps it in close().
        if self.closed:return
        if self.p.poll() is None:
            try:self.p.terminate()
            except ProcessLookupError:pass
        self.ready=False;self.pending=None;self.buf=b""

    def _fail(self):
        self.close()

    def __enter__(self):return self
    def __exit__(self,*_):self.close()

    def _read(self,n,deadline):
        if self.closed:raise ValueError("worker closed")
        fd=self.p.stdout.fileno()
        while True:
            if n is not None and len(self.buf)>=n:
                r,self.buf=self.buf[:n],self.buf[n:];return r
            if n is None and b"\n" in self.buf:
                r,self.buf=self.buf.split(b"\n",1);return r
            wait=max(0.,deadline-time.monotonic())
            if not select.select([fd],[],[],wait)[0]:return None
            try:b=os.read(fd,4096)
            except BlockingIOError:return None
            if not b:raise ValueError("worker closed output")
            self.buf+=b
            if len(self.buf)>BUFFER_LIMIT:raise ValueError("oversized response")
            # A bounded response cannot monopolize an expired budget.
            if time.monotonic()>deadline and (n is None and b"\n" not in self.buf or n is not None and len(self.buf)<n):
                return None

    def wait_ready(self,timeout=30):
        if type(timeout) not in (int,float) or not math.isfinite(timeout) or timeout<=0 or timeout>60:raise ValueError("invalid readiness timeout")
        if self.ready:return
        try:
            deadline=time.monotonic()+timeout
            r=self._read(self.ready_length,deadline)
            if r!=b"READY" or time.monotonic()>deadline:raise ValueError("worker not ready")
            self.ready=True
        except BaseException:
            self.close();raise

    def _send(self,data,identity):
        if not self.ready or self.pending is not None or not 0<len(data)<REQUEST_LIMIT:
            raise ValueError("invalid request state")
        try:
            n=os.write(self.p.stdin.fileno(),data)
        except BlockingIOError:
            self.count["send_busy"]+=1;return False
        except BrokenPipeError:
            self._fail();raise
        if n!=len(data):
            self._fail();raise ValueError("short request write")
        self.pending=(identity,time.monotonic());self.count["sent"]+=1
        return True

    def _take(self,deadline):
        if self.pending is None:return None
        try:
            raw=self._read(self.reply_length,deadline)
            if raw is None:return None
            identity,sent=self.pending;self.pending=None;at=time.monotonic()
            value=self._decode(raw,identity)
            self.latency.append((at-sent)*1000)
            self.count["received"]+=1
            return value,at
        except BaseException:
            self._fail();raise


class RhythmChild(_Child):
    ready_length=5;reply_length=REPLY.size

    def __init__(self,checkpoint,sha256,boundaries,*,fold=False,history_mode="preserve"):
        if history_mode not in ("reset","preserve"):raise ValueError("history mode")
        cmd=[sys.executable,"-B","-m","JoLight.music_research.beatthis.session_worker",
             "--checkpoint",str(Path(checkpoint).absolute()),"--sha256",sha256,
             "--boundaries",*map(str,boundaries),"--history-mode",history_mode]
        if fold is True:cmd.append("--fold")
        super().__init__(cmd)

    def _decode(self,raw,identity):
        # Struct's bool decoder otherwise accepts a noncanonical flag byte.
        if len(raw)!=REPLY.size or any(raw[i] not in (0,1) for i in (24,33,34)):
            raise ValueError("malformed rhythm reply")
        reply=REPLY.unpack(raw)
        if (not matches(reply,*identity) or not math.isfinite(reply[4]) or reply[4]<0
                or not math.isfinite(reply[7]) or reply[7]<0
                or (not reply[5] and (reply[4]!=0 or reply[6]))):
            raise ValueError("mismatched rhythm reply")
        return reply

    def exchange(self,session,seq,epoch,reset,pcm,deadline):
        if type(deadline) not in (int,float) or not math.isfinite(deadline):raise ValueError("invalid deadline")
        # Any reply arriving after the prior tick's deadline is discarded,
        # even if it is now available before the next tick.
        if self.pending is not None:
            old=self._take(time.monotonic())
            if old is None:
                self.count["busy_drop"]+=1;return None
            self.count["late_discard"]+=1
        if time.monotonic()>=deadline:
            self.count["deadline_skip"]+=1;return None
        identity=(session,seq,epoch,reset)
        if not self._send(packet(*identity,pcm),identity):return None
        result=self._take(deadline)
        if result is None:self.count["timeout"]+=1;return None
        if result[1]>deadline:
            self.count["late_discard"]+=1;return None
        self.count["timely"]+=1
        return result


class MotifChild(_Child):
    ready_length=None;reply_length=None

    def _fail(self):
        self.retire()

    def __init__(self,audio,gallery):
        super().__init__([sys.executable,"-B","-m","JoLight.music_research.slow_worker",
                          "--audio",str(Path(audio).absolute()),"--gallery",str(Path(gallery).absolute())])

    def _decode(self,raw,identity):
        def pairs(items):
            result={}
            for k,v in items:
                if k in result:raise ValueError("duplicate motif response field")
                result[k]=v
            return result
        value=json.loads(raw,object_pairs_hook=pairs)
        seq,gen,end=identity
        if (type(value) is not dict or set(value)!={"seq","gen","events","ms"}
                or type(value["seq"]) is not int or type(value["gen"]) is not int
                or (value["seq"],value["gen"])!=(seq,gen)
                or type(value["events"]) is not list or len(value["events"])>16
                or type(value["ms"]) not in (int,float) or not math.isfinite(value["ms"]) or value["ms"]<0):
            raise ValueError("mismatched motif reply")
        events=[]
        for ev in value["events"]:
            if (type(ev) is not dict or type(ev.get("id")) is not int or not 0<=ev["id"]<2**31
                    or ev.get("kind") not in ("repeat","variation")
                    or any(type(ev.get(c)) not in (int,float) or not math.isfinite(ev[c])
                           for c in ("start","end","available","score","margin"))
                    or not 0<=ev["start"]<ev["end"]<=ev["available"]<=end/24000+1e-8
                    or not 0<=ev["score"]<=1 or not 0<=ev["margin"]<=2):
                raise ValueError("invalid motif observation")
            events.append(dict(id=ev["id"],kind=ev["kind"],start=ev["start"],
                               end=ev["end"],available=ev["available"],generation=gen))
        return events,gen

    def submit(self,seq,gen,end):
        if self.pending is not None:
            self.count["busy_drop"]+=1;return False
        if any(type(n) is not int or not 0<=n<2**53 for n in (seq,gen,end)):
            raise ValueError("invalid motif request")
        data=(json.dumps(dict(seq=seq,gen=gen,end=end),separators=(",",":"))+"\n").encode()
        return self._send(data,(seq,gen,end))

    def poll(self):
        return self._take(time.monotonic())
