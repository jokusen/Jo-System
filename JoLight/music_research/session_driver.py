# SPDX-License-Identifier: EUPL-1.2
"""Adapted paced file-fed JoLight research session.

Existing binary worker and RhythmContinuity, optional slower motif worker.
Fresh local PCM only, no hardware, audio device, CPU affinity or new queue.
"""
import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
import json
from math import isfinite
from pathlib import Path
import time

import numpy as np
from ..audio import AudioAnalyzer
from ..rhythm_bridge import RhythmEvent
from ..rhythm_continuity import ModelReply,RhythmContinuity
from .budget import Budget
from .local_child import RhythmChild,MotifChild
from .shadow import Shadow
from .telemetry import Histogram
from .history_comparison import ReferenceScores, read_local_json, reference_digest, source_digest

BLOCK_SAMPLES=441
MAX_FRAMES=4650
PERIOD=.02
REPLY_WINDOW=.012


def validate_input(pcm,boundaries):
    if (not isinstance(pcm,np.ndarray) or pcm.dtype!=np.float32 or pcm.ndim!=1
            or len(pcm)%BLOCK_SAMPLES or not 1<=len(pcm)//BLOCK_SAMPLES<=MAX_FRAMES):
        raise ValueError("bounded 22050 Hz mono PCM required")
    if (type(boundaries) not in (tuple,list) or not boundaries
            or any(type(n) is not int or not 0<=n<len(pcm)//BLOCK_SAMPLES for n in boundaries)
            or boundaries[0]!=0 or list(boundaries)!=sorted(set(boundaries))):
        raise ValueError("invalid segment boundaries")


def replay(pcm,boundaries,rhythm,*,motif=None,clock=time.monotonic,sleep=time.sleep,reference=None):
    """Run the original 20-ms paced research path with an explicit worker.

    Deadline misses discard the old reply; they do not invent a beat.
    The returned accepted feature rows may feed paired NullOutput preview.
    Measured timing is a local observation, not a realtime guarantee.
    Caller owns and closes workers; no new model/child is started here.
    """
    validate_input(pcm,boundaries)
    frame_count=len(pcm)//BLOCK_SAMPLES
    evaluator=ReferenceScores(reference,boundaries,frame_count) if reference is not None else None
    boundaries=set(boundaries)
    c=RhythmContinuity();shadow=Shadow();budget=Budget()
    session=0;motif_gen=0;segment_start=0;motif_available=motif is not None
    motif_last=-2
    hist=Histogram();wake=Histogram();worker_compute=Histogram()
    counts=Counter();reasons=Counter();rows=[];events=[]
    origin=clock()
    if not isfinite(origin):raise ValueError("invalid clock")
    final_reason="COMPLETE"

    def invalidate(t):
        nonlocal motif_gen
        events.append(dict(completion=max(0.,t),kind="invalidate",event=dict(generation=motif_gen)))
        motif_gen+=1

    for k in range(frame_count):
        timestamp=(k+1)*PERIOD
        arrival=origin+timestamp
        before=clock()
        if before<arrival:sleep(arrival-before)
        now=clock()
        if not isfinite(now) or now<arrival-1e-6 or now<before:
            final_reason="CLOCK_FAULT";break
        wake.append(max(0.,(now-arrival)*1000))
        if k in boundaries:
            if session and motif_available:invalidate(now-origin)
            session+=1;segment_start=k;c.start();shadow.reset()
            analyzer=AudioAnalyzer(samplerate=22050,blocksize=BLOCK_SAMPLES)
        block=np.array(pcm[k*BLOCK_SAMPLES:(k+1)*BLOCK_SAMPLES],copy=True)
        if not np.isfinite(block).all() or np.max(np.abs(block))>1.:
            final_reason="INVALID_PCM";break
        # The parent's deadline is relative to the intended PCM arrival, not
        # to processing start after a scheduler delay. No late result reused.
        epoch=c.epoch;reset=c.needs_reset
        raw=None;reply=None
        try:
            result=rhythm.exchange(session,k,epoch,reset,block.astype("<f4",copy=False).tobytes(),
                                  arrival+REPLY_WINDOW)
        except (ValueError,OSError):
            final_reason="RHYTHM_TRANSPORT_FAULT";break
        if result is not None:
            v,received=result
            if (v[:4]!=(session,k,epoch,reset) or not isfinite(received) or received<arrival
                    or not isfinite(v[7]) or v[7]<0):
                final_reason="RHYTHM_REPLY_MISMATCH";break
            if received<=arrival+REPLY_WINDOW:
                available=received-origin
                raw=(v[4],v[6]) if v[5] else None
                reply=ModelReply(epoch,k,reset,available,(RhythmEvent(raw[0],available,raw[1]),) if raw else ())
                worker_compute.append(v[7]);counts["timely"]+=1
            else:counts["late"]+=1
        if reply is None:shadow.mark=None;counts["missing"]+=1

        f=analyzer.process_block(block,timestamp=timestamp)
        now=clock()-origin
        r=c.step(f,now,k,reply)
        reasons[r.reason]+=1
        if not r.source_valid:
            final_reason=r.reason;break
        if r.reason not in ("WARMUP","ACTIVE","MISSING_OR_LATE_REPLY"):shadow.reset()
        candidate=shadow.step(now,f.rms,raw,c.bridge.last_event if r.features.beat else None,valid=r.source_valid)
        if candidate and (not r.features.beat or r.features.rhythm_degraded):
            final_reason="SHADOW_CONTRADICTION";break

        if motif_available:
            try:
                result=motif.poll()
                if result is not None:
                    (ready,gen),received=result
                    completed=received-origin
                    for event in ready:
                        if gen!=motif_gen or event["end"]<segment_start*PERIOD:
                            counts["retired_motif"]+=1
                        elif not event["end"]<=completed<=now+.1 or completed-event["end"]>1.3:
                            counts["expired_motif"]+=1
                        else:
                            events.append(dict(completion=completed,kind="motif",event=event))
                if motif.pending is not None and clock()-motif.pending[1]>.9:
                    # Optional worker cannot remain indefinitely pending.
                    # Close only our owned child, retire its generation.
                    motif.retire();invalidate(clock()-origin);motif_available=False
                    counts["motif_timeout"]+=1
                local=k-segment_start+1
                if motif_available and (k+1)%10==0 and local>=10 and budget.allows("motif",k):
                    seq=(k+1)//10-1
                    if seq!=motif_last+1 and motif_last>=0 and motif.pending is None:
                        invalidate(now)
                    if motif.submit(seq,motif_gen,(k+1)*480):motif_last=seq
            except (ValueError,OSError):
                # Optional observation failure cannot supply stale palette cues.
                motif.retire();invalidate(now);motif_available=False;counts["motif_fault"]+=1
        if evaluator is not None:
            accepted=(c.bridge.last_event,r.features.downbeat is True) if r.features.beat else None
            evaluator.observe(k,raw,accepted,now=now)
        rows.append(dict(now=now,features=asdict(r.features)))
        counts["frames"]+=1;counts["beats"]+=bool(r.features.beat)
        counts["trusted_downbeats"]+=bool(r.features.beat and r.features.downbeat is True)
        counts["shadow"]+=bool(candidate);counts["degraded"]+=bool(r.features.rhythm_degraded)
        end=clock()
        if end<arrival or end<origin+now-1e-8 or not isfinite(end):
            final_reason="CLOCK_FAULT";break
        dt=(end-arrival)*1000;hist.append(dt)
        old=budget.level;budget.observe(timestamp,dt,reply is not None)
        if motif_available and old<3 and budget.level==3:invalidate(end-origin)

    c.stop()
    report=dict(complete=final_reason=="COMPLETE" and counts["frames"]==frame_count,
                reason=final_reason,expected_frames=frame_count,counts=dict(counts),
                reasons=dict(reasons),timing=hist.summary(),wake=wake.summary(),
                worker_compute=worker_compute.summary(),budget=dict(level_ticks=budget.level_ticks,changes=list(budget.changes)),
                rows=rows,events=events)
    if evaluator is not None:report["reference_scores"]=evaluator.summary()
    return report


def _pcm(path,rate):
    data=np.load(path,mmap_mode="r",allow_pickle=False)
    if not isinstance(data,np.ndarray) or data.ndim!=1 or data.dtype!=np.float32:
        raise ValueError(f"explicit {rate} Hz mono float32 array required")
    return data


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audio",type=Path,required=True,help="Explicit local 22050 Hz mono float32 .npy")
    parser.add_argument("--checkpoint",type=Path,required=True)
    parser.add_argument("--sha256",required=True)
    parser.add_argument("--boundaries",nargs="+",type=int,default=[0])
    parser.add_argument("--fold",action="store_true")
    parser.add_argument("--history-mode",choices=("reset","preserve"),default="preserve")
    parser.add_argument("--reference",type=Path,help="Explicit local rhythm-only annotation JSON")
    parser.add_argument("--motif-audio",type=Path)
    parser.add_argument("--gallery",type=Path)
    parser.add_argument("--include-features",action="store_true",help="Include private local feature rows/events")
    parser.add_argument("--virtual-preview",action="store_true",help="Compare accepted rows with synthetic fixtures after the paced run")
    args=parser.parse_args()
    pcm=_pcm(args.audio,22050);validate_input(pcm,args.boundaries)
    if bool(args.motif_audio)!=bool(args.gallery):parser.error("provide both optional motif files")
    if args.motif_audio and len(_pcm(args.motif_audio,24000))!=len(pcm)//441*480:
        raise ValueError("motif audio length must align to the rhythm audio")
    if args.reference and args.motif_audio:
        parser.error("reference comparison uses the isolated rhythm-only path")
    reference=read_local_json(args.reference) if args.reference is not None else None
    identity=None
    if args.reference is not None:
        # A bounded immutable in-memory copy binds the actual scored input,
        # not a mutable memory-mapped pathname or merely its metadata.
        pcm=np.array(pcm,copy=True);validate_input(pcm,args.boundaries)
        pcm.flags.writeable=False
        ReferenceScores(reference,args.boundaries,len(pcm)//BLOCK_SAMPLES)
        identity=dict(pcm_sha256=hashlib.sha256(pcm.astype("<f4",copy=False).tobytes()).hexdigest(),
                      reference_sha256=reference_digest(reference),checkpoint_sha256=args.sha256,source_sha256=source_digest(),
                      boundaries=args.boundaries,fold=args.fold)
    with RhythmChild(args.checkpoint,args.sha256,args.boundaries,fold=args.fold,history_mode=args.history_mode) as rhythm:
        rhythm.wait_ready()
        if args.motif_audio:
            with MotifChild(args.motif_audio,args.gallery) as motif:
                motif.wait_ready()
                report=replay(pcm,args.boundaries,rhythm,motif=motif)
                report["motif_transport"]=dict(motif.count)
        else:report=replay(pcm,args.boundaries,rhythm,reference=reference)
        report["rhythm_transport"]=dict(rhythm.count)
    report["history_mode"]=args.history_mode
    if identity is not None:
        if (hashlib.sha256(pcm.astype("<f4",copy=False).tobytes()).hexdigest()!=identity["pcm_sha256"]
                or source_digest()!=identity["source_sha256"]):
            raise ValueError("PCM or comparison source changed during evaluation")
        report["comparison_identity"]=identity
    if args.virtual_preview and report["rows"]:
        from .preview import compare,synthetic
        _,_,patch=synthetic()
        result=compare(report["rows"],report["events"],patch)
        result.pop("timeline")
        report["virtual_preview"]=result
    if not args.include_features:
        report.pop("rows");report.pop("events")
    print(json.dumps(report,allow_nan=False,separators=(",",":")))
    return 0 if report["complete"] else 2


if __name__=="__main__":
    try:raise SystemExit(main())
    except (ValueError,TypeError,OSError,RuntimeError,KeyError):
        raise SystemExit("FILE_RESEARCH_SESSION_STOPPED")
