# SPDX-License-Identifier: EUPL-1.2
"""Explicit optional model-backed observation worker; no automatic loading."""
import argparse
import contextlib
from pathlib import Path
import sys
import numpy as np
from ..slow_worker import Worker,serve
from .adapter import load_skey_research,load_musicfm


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode",choices=("key","context"),required=True)
    parser.add_argument("--audio",type=Path,required=True)
    parser.add_argument("--checkpoint",type=Path,required=True)
    parser.add_argument("--sha256",required=True)
    parser.add_argument("--noncommercial-research",action="store_true")
    parser.add_argument("--stats",type=Path)
    parser.add_argument("--config",type=Path)
    args=parser.parse_args()
    pcm=np.load(args.audio,mmap_mode="r",allow_pickle=False)
    if not isinstance(pcm,np.ndarray) or pcm.ndim!=1 or pcm.dtype!=np.float32:
        raise ValueError("mono float32 PCM required")
    with contextlib.redirect_stdout(sys.stderr):
        if args.mode=="key":
            if args.stats or args.config:parser.error("MusicFM configuration is not a key input")
            fn,labels=load_skey_research(args.checkpoint,args.sha256,noncommercial_research=args.noncommercial_research)
            worker=Worker("key",pcm,key_model=fn,key_map=labels)
        else:
            if not args.stats or not args.config:parser.error("MusicFM requires explicit stats and config files")
            fn=load_musicfm(args.checkpoint,args.sha256,stats=args.stats,config=args.config)
            worker=Worker("context",pcm,context_model=fn)
    serve(sys.stdin,sys.stdout,worker)


if __name__=="__main__":
    try:main()
    except (ValueError,TypeError,OSError,RuntimeError,KeyError):
        sys.stderr.write("CONTEXT_MODEL_WORKER_STOPPED\n");raise SystemExit(2)
