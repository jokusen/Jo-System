# SPDX-License-Identifier: EUPL-1.2
"""Original timed-structure / JoLamp V0.1 combined show experiment, virtual only.

The only lighting engines are isolated NullOutput instances with fabricated
fixture addresses. No hardware configuration, music files, playback, model,
socket, real transport, live capture or output authority.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import sys

import numpy as np

from ..fixtures import FixturePatch
from ..rhythm_continuity import RhythmContinuity
from ..timed_structure import TimedMusicStructureTracker
from ..timed_structure_benchmark import CASES
from .history_comparison import read_local_json
from .preview import _features, allow, dark, init, make, render, _virtual
from JoLamp.hybrid.musicfire import MusicFire
from JoLamp.hybrid import artnet_frame
from JoLamp.hybrid.preview_frames import compose, preview_packets
from ..artdmx import decode_packet

PERIOD=.02
MAX_FRAMES=4650
UNIVERSE=11
SLOTS=(1,180)
MODES=("legacy","candidate")


def _need(condition, reason):
    if not condition:raise ValueError(reason)


def _patch():
    return [FixturePatch("synthetic-party","washq_14",1),
            FixturePatch("synthetic-room","washq_14",15,roles=("raumlicht",)),
            FixturePatch("synthetic-haze","hz200_2",29)]


def synthetic_rows(frames=1300):
    """Abstract RMS envelope only, no PCM, musical score or audio generation."""
    _need(type(frames) is int and 1<=frames<=MAX_FRAMES,"invalid synthetic length")
    knots=CASES["quick_return"][0]
    rows=[]
    for i in range(frames):
        t=(i+1)*PERIOD
        rms=float(np.interp(t,[v[0] for v in knots],[v[1] for v in knots]))
        energy=min(1.,rms/.15)
        rows.append(dict(now=t,features=dict(timestamp=t,rms=rms,peak=rms*1.4,energy=energy,
            bass=.6 if rms else 0.,mid=.4 if rms else 0.,high=.3 if rms else 0.)))
    return rows


def _validate(rows,plan):
    _need(type(rows) in (tuple,list) and 1<=len(rows)<=MAX_FRAMES,"bounded feature copy required")
    if plan is not None:
        _need(type(plan) in (tuple,list) and len(plan)==3 and all(type(n) is int for n in plan)
              and 0<plan[0]<plan[1]<plan[2]<len(rows),"invalid blackout sequence")
    checked=[];prior_t=prior_now=None
    for row in rows:
        try:now,f=_features(row)
        except (TypeError,KeyError,OverflowError) as exc:raise ValueError("invalid feature copy") from exc
        _need(0<=f.rms<=1 and 0<=f.peak<=1 and now-f.timestamp<=.1
              and (prior_t is None or abs(f.timestamp-prior_t-PERIOD)<=1e-6)
              and (prior_now is None or 0<now-prior_now<=.1),"invalid cadence or fresh audio feature")
        # No saved section annotation, model beat or trusted old cue can
        # initiate this isolated energy-only candidate.
        checked.append((now,replace(f,section="unknown",structure_confidence=0.)))
        prior_t,prior_now=f.timestamp,now
    return checked


def _group(command,active):
    if not active:
        _need(command.mode==64 and command.dimmer==0,"MusicFire gate did not request dark")
    payload=MusicFire.encode(command,artnet_frame)
    frames=compose([(UNIVERSE,address,payload) for address in SLOTS],
                   reserved_universes={UNIVERSE},output_enabled=active,
                   show_active=active,blackout=not active)
    if not frames:
        _need(active and payload is None,"missing dark group")
        return None
    data=frames[UNIVERSE]
    first,second=data[:179],data[179:358]
    _need(len(data)==512 and first==second and data[358:]==bytes(154),"group payload mismatch")
    if not active:
        _need(first[:2]==b"\x00\x40" and first[2:6]==bytes(4) and first[11:]==bytes(168),"group not dark")
    # Pure codec only. No output sender is created.
    packet=decode_packet(preview_packets(frames)[UNIVERSE])
    _need(packet.universe==UNIVERSE and packet.data==data,"preview packet mismatch")
    return data


def _dark_now(engine):
    _virtual(engine)
    engine.set_blackout(True)
    frame=bytes(engine.render_frame(engine.latest_intent,0))
    _need(frame==bytes(512) and not allow(engine),"virtual blackout failed")
    engine.sender.send(frame)


def compare(rows, *, blackout_plan=None):
    """Paired virtual section comparison with an optional explicit gate sequence.

    Selected reports may contain private feature values. The result contains
    only section labels/times and aggregate observations, not PCM, RGBW frames,
    ArtNet packets, device labels or playback data.
    """
    rows=_validate(rows,blackout_plan)
    flags=tuple(blackout_plan) if blackout_plan is not None else (None,None,None)
    counts=Counter(active_ticks=0,dark_ticks=0,energy_only_ticks=0,blackout=0,
                   release_stopped=0,explicit_restart=0,virtual_dmx_differences=0,
                   group_preview_differences=0,both_groups_present=0)
    per={mode:dict(ticks=Counter(),transitions=[],last=None,accent_nonzero=0,strobe_nonzero=0,
                   hazer_nonzero=0,group_mismatch=0,group_frames=0,group_absent_ramp=0,group_dark_mode_frames=0) for mode in MODES}
    c=RhythmContinuity()
    engines={};brains={};fires={}
    first_timestamp=rows[0][1].timestamp
    with tempfile.TemporaryDirectory(prefix="jolight-dramaturgy-") as work:
        try:
            for mode in MODES:
                path=Path(work)/mode;path.mkdir()
                brain,engine=make(_patch(),path,"Party")
                if mode=="candidate":brain.structure=TimedMusicStructureTracker()
                brains[mode]=brain;engines[mode]=engine;fires[mode]=MusicFire()
                init(engine);fires[mode].start(first_timestamp-PERIOD)
            c.start()
            for k,(now,f) in enumerate(rows):
                if k==flags[0]:
                    c.stop("VIRTUAL_BLACKOUT")
                    for mode in MODES:
                        _dark_now(engines[mode]);fires[mode].stop()
                    counts["blackout"]+=1
                if k==flags[1]:
                    for mode in MODES:
                        engine=engines[mode];_virtual(engine);engine.set_blackout(False)
                        _need(not engine.state.show_active and engine.sender.last==bytes(512)
                              and not fires[mode].armed and not c.active,"release did not remain stopped")
                    counts["release_stopped"]+=1
                if k==flags[2]:
                    for mode in MODES:
                        engine=engines[mode];_virtual(engine);engine.activate_show()
                        _need(allow(engine),"explicit virtual restart failed")
                        brains[mode].on_track_changed(now);fires[mode].start(f.timestamp-PERIOD)
                        per[mode]["last"]=None
                    c.start();counts["explicit_restart"]+=1
                active=allow(engines["legacy"])
                _need(active==allow(engines["candidate"]),"virtual gate disagreement")
                r=c.step(f,now,k,None,allow=active)
                if not active:
                    _need(not r.source_valid and not c.active,"stopped source revived")
                    for mode in MODES:
                        _need(engines[mode].sender.last==bytes(512),"main universe not dark")
                        command=fires[mode].update(r.features,now,output_enabled=False,show_active=False,blackout=True)
                        _group(command,False)
                    counts["dark_ticks"]+=1
                    continue
                _need(r.source_valid and r.state=="ENERGY_ONLY","energy-only source fault")
                output={};groups={}
                for mode in MODES:
                    brain,engine=brains[mode],engines[mode]
                    item=per[mode]
                    intent=brain.update(r.features,now)
                    item["accent_nonzero"]+=intent.accent!=0.
                    item["strobe_nonzero"]+=intent.strobe!=0.
                    _need(intent.accent==intent.strobe==0.,"degraded rhythm emitted accent or strobe")
                    item["ticks"][intent.section]+=1
                    if item["last"]!=intent.section:
                        item["transitions"].append({"seconds":round(f.timestamp-first_timestamp+PERIOD,9),
                                                    "section":intent.section})
                        item["last"]=intent.section
                    features=replace(r.features,section=intent.section,structure_confidence=brain.structure.state.confidence)
                    result=render(engine,features,intent,now)
                    _need(result is not None,"missing virtual frame")
                    item["hazer_nonzero"]+=result[28:30]!=bytes(2)
                    _need(result[28:30]==bytes(2),"virtual hazer not dark")
                    output[mode]=result
                    command=fires[mode].update(features,now,output_enabled=True,show_active=True,blackout=False)
                    group=_group(command,True)
                    groups[mode]=group
                    item["group_frames"]+=group is not None
                    item["group_absent_ramp"]+=group is None
                    item["group_dark_mode_frames"]+=group is not None and command.mode==64
                counts["virtual_dmx_differences"]+=output["legacy"]!=output["candidate"]
                if all(groups[m] is not None for m in MODES):
                    counts["both_groups_present"]+=1
                    counts["group_preview_differences"]+=groups["legacy"]!=groups["candidate"]
                counts["active_ticks"]+=1;counts["energy_only_ticks"]+=1
        finally:
            c.stop()
            cleanup_error=None
            for mode,engine in engines.items():
                try:
                    dark(engine)
                except Exception as exc:
                    cleanup_error=exc
                finally:
                    if mode in fires:fires[mode].stop()
            if cleanup_error is not None:raise ValueError("virtual cleanup failed") from cleanup_error
        _need(not c.active and all(not allow(e) and e.sender.last==bytes(512) for e in engines.values())
              and all(not f.armed for f in fires.values()),"final dark verification")
        for fire in fires.values():
            command=fire.update(rows[-1][1],rows[-1][0],output_enabled=False,show_active=False,blackout=True)
            _need(_group(command,False) is not None,"final group dark preview missing")
    methods={}
    for mode,item in per.items():
        methods[mode]={k:v for k,v in item.items() if k not in ("ticks","last")}
        methods[mode]["ticks_by_section"]=dict(item["ticks"])
        methods[mode]["seconds_by_section"]={k:round(v*PERIOD,3) for k,v in item["ticks"].items()}
    return {"schema":"jolight.dramaturgy-preview/v1","ticks":len(rows),"counts":dict(counts),
            "methods":methods,"final_dark":True,"final_group_dark_preview":True,"hardware_output":False,"live_verified":False}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    source=parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--synthetic",action="store_true")
    source.add_argument("--session-report",type=Path)
    parser.add_argument("--blackout",type=int)
    parser.add_argument("--release",type=int)
    parser.add_argument("--restart",type=int)
    args=parser.parse_args(argv)
    try:
        if args.synthetic:rows=synthetic_rows()
        else:
            report=read_local_json(args.session_report)
            _need(type(report) is dict and report.get("complete") is True,"complete local session report required")
            rows=report.get("rows")
        flags=(args.blackout,args.release,args.restart)
        if all(v is None for v in flags):plan=(999,1024,1049) if args.synthetic else None
        else:plan=flags
        print(json.dumps(compare(rows,blackout_plan=plan),allow_nan=False,indent=2))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        print("Virtual dramaturgy preview unavailable or stopped.",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":raise SystemExit(main())
