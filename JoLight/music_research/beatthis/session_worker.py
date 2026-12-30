# SPDX-License-Identifier: EUPL-1.2
"""Explicit local file-fed Beat This! Live worker, adapted from original pilot.

Binary standard input/output only. No sockets, device access, scheduling,
music files, or self-start. Caller is the existing session and show owner.
"""
import argparse
import contextlib
import sys
import time
import numpy as np
import torch

from ..session_protocol import HEADER, REPLY, BLOCK, SessionGate
from .zero_safe_probe import load
from .incremental import IncrementalBeatThis
from .optimized import configure
from .streaming_audio import StreamingMel
from .zero_post import ZeroPost
from .chunk_rotary import install as chunk_rotary
from .norm_fold import install as norm_fold


def serve(inp,out,model,boundaries,*,clock=time.perf_counter,history_mode="preserve"):
    gate=SessionGate(boundaries,history_mode=history_mode)
    mel=StreamingMel(22050)
    post=ZeroPost()
    worker=IncrementalBeatThis(model)
    origin=0.
    # No model warmup results may become session events.
    with torch.inference_mode():
        out.write(b"READY");out.flush()
        while True:
            header=inp.read(HEADER.size)
            if not header:return
            if len(header)!=HEADER.size or header[-2] not in (0,1):
                raise ValueError("invalid header")
            session,seq,epoch,reset,blocks=HEADER.unpack(header)
            if blocks not in (1,2):raise ValueError("block count")
            payload=inp.read(blocks*BLOCK)
            if len(payload)!=blocks*BLOCK:raise ValueError("short PCM")
            samples=np.frombuffer(payload,dtype="<f4")
            if not np.isfinite(samples).all():raise ValueError("invalid PCM")
            hard=gate.step(session,seq,epoch,reset,blocks)
            if hard:
                worker.reset();mel.reset();post.reset();origin=(seq-blocks+1)*.02
            event=None;start=clock()
            for j in range(blocks):
                # Discard ALL events produced while repairing the old block.
                # Only the current block's reply can reach the parent.
                event=None
                x=torch.from_numpy(samples[j*441:(j+1)*441].copy())
                for idx,spec,_ in mel.push(x):
                    v=worker.step(spec)
                    q=post.step(idx,float(v["beat"][0,0]),float(v["downbeat"][0,0]))
                    if q is not None:
                        if event is not None:raise ValueError("multiple events")
                        event=q
            wall=(clock()-start)*1000
            if not np.isfinite(wall) or wall<0:raise ValueError("worker clock")
            out.write(REPLY.pack(session,seq,epoch,reset,origin+event[0] if event else 0.,
                                 event is not None,event[1] if event else False,wall))
            out.flush()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint",required=True)
    parser.add_argument("--sha256",required=True)
    parser.add_argument("--boundaries",nargs="+",type=int,required=True)
    parser.add_argument("--fold",action="store_true",help="isolated CPU norm/rotary optimization")
    parser.add_argument("--history-mode",choices=("reset","preserve"),default="preserve")
    args=parser.parse_args()
    torch.set_num_threads(1);torch.set_num_interop_threads(1)
    # A CLI process owns this isolated model; no changes to a caller's model.
    with contextlib.redirect_stdout(sys.stderr):
        model=load(args.checkpoint,args.sha256)
        restore=configure(model,"conv+rope")
        if args.fold:chunk_rotary(model);norm_fold(model)
    try:
        serve(sys.stdin.buffer,sys.stdout.buffer,model,args.boundaries,history_mode=args.history_mode)
    finally:
        restore()


if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,RuntimeError,KeyError):
        sys.stderr.write("RHYTHM_WORKER_STOPPED\n")
        raise SystemExit(2)
