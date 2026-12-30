# SPDX-License-Identifier: EUPL-1.2
"""Original controlled rhythm-history experiment, against explicit local references.

Pure event scoring and comparison of existing file-fed session reports. No
audio acquisition, music generation, new model, live cue or output authority.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
import hashlib
import json
from math import isfinite
import os
from pathlib import Path
import re
import stat
import sys

from .telemetry import Matcher

PERIOD=.02
MAX_FRAMES=4650
MAX_EVENTS=8192
MAX_BYTES=8*1024*1024
SCORES=("timely_raw_beat","timely_raw_downbeat","accepted_beat","trusted_downbeat")
_SHA=re.compile(r"[0-9a-f]{64}\Z")
_SOURCE_FILES=(
    "../audio.py","../models.py","../rhythm_bridge.py","../rhythm_continuity.py","../rhythm_trust.py",
    "budget.py","shadow.py","telemetry.py","history_comparison.py","session_protocol.py",
    "session_driver.py","local_child.py","beatthis/session_worker.py","beatthis/incremental.py",
    "beatthis/streaming_audio.py","beatthis/zero_post.py","beatthis/zero_safe_probe.py",
    "beatthis/optimized.py","beatthis/chunk_rotary.py","beatthis/norm_fold.py",
)


def source_digest():
    """Bind the public local comparison implementation, not the user's paths."""
    root=Path(__file__).resolve().parent
    entries=[(name,hashlib.sha256((root/name).read_bytes()).hexdigest()) for name in _SOURCE_FILES]
    return hashlib.sha256(json.dumps(entries,separators=(",",":")).encode()).hexdigest()


def _need(condition, reason):
    if not condition:raise ValueError(reason)


def _number(value):
    return type(value) in (int,float) and -1e9<=value<=1e9 and isfinite(value)


def _bounds(boundaries,frames):
    _need(type(frames) is int and 1<=frames<=MAX_FRAMES and type(boundaries) in (list,tuple)
          and 0<len(boundaries)<=frames and all(type(n) is int and 0<=n<frames for n in boundaries)
          and boundaries[0]==0 and list(boundaries)==sorted(set(boundaries)),"invalid segment boundaries")
    return list(boundaries)


def _reference(doc,boundaries,frames):
    bounds=_bounds(boundaries,frames)
    _need(type(doc) is dict and set(doc)=={"schema","segments"}
          and doc["schema"]=="jolight.rhythm-reference/v1" and type(doc["segments"]) is list
          and len(doc["segments"])==len(bounds),"invalid reference schema")
    clean=[];total=0
    for segment,start,end in zip(doc["segments"],bounds,bounds[1:]+[frames]):
        _need(type(segment) is dict and set(segment)=={"start_block","end_block","beats","downbeats"}
              and type(segment["start_block"]) is int and type(segment["end_block"]) is int
              and (segment["start_block"],segment["end_block"])==(start,end),"reference segment mismatch")
        duration=(end-start)*PERIOD
        entry={"start_block":start,"end_block":end}
        for name in ("beats","downbeats"):
            values=segment[name]
            if values is None:entry[name]=None;continue
            _need(type(values) is list and total+len(values)<=MAX_EVENTS
                  and all(_number(t) and 0<=t<duration for t in values)
                  and all(a<b for a,b in zip(values,values[1:])),"invalid reference event times")
            total+=len(values);entry[name]=list(values)
        clean.append(entry)
    return {"schema":"jolight.rhythm-reference/v1","segments":clean}


def reference_digest(doc):
    """Fingerprint only validated, title-free annotation data."""
    _need(type(doc) is dict and type(doc.get("segments")) is list and doc["segments"],"invalid reference")
    segments=doc["segments"]
    _need(all(type(s) is dict for s in segments),"invalid reference")
    clean=_reference(doc,[s.get("start_block") for s in segments],segments[-1].get("end_block"))
    raw=json.dumps(clean,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _totals(segments):
    result={}
    for name in SCORES:
        scores=[segment["scores"][name] for segment in segments if segment["scores"][name] is not None]
        if not scores:
            result[name]=None;continue
        row={key:sum(s[key] for s in scores) for key in ("ref","pred","hit","out_of_order")}
        row["f1"]=2*row["hit"]/max(1,row["ref"]+row["pred"])
        row["reference_segments"]=len(scores)
        result[name]=row
    return result


class ReferenceScores:
    """Four original one-to-one scores, independently per physical segment.

    Raw here means a timely worker response, not an expired or discarded reply.
    Accepted events use the bridge's actual accepted event time and trust bit.
    """
    def __init__(self,reference,boundaries,frames):
        self.reference=_reference(reference,boundaries,frames)
        self.boundaries=tuple(boundaries);self.frames=frames;self.previous=-1
        self.invalid_events=0;self.matchers=[]
        for segment in self.reference["segments"]:
            duration=(segment["end_block"]-segment["start_block"])*PERIOD
            self.matchers.append({name:Matcher(segment["downbeats" if "downbeat" in name else "beats"],duration-.1)
                                  if duration>4.1 else None for name in SCORES})

    def observe(self,k,raw,accepted,*,now):
        _need(type(k) is int and k==self.previous+1 and k<self.frames and _number(now)
              and now>=(k+1)*PERIOD-1e-6,"invalid score tick")
        index=bisect_right(self.boundaries,k)-1
        segment=self.reference["segments"][index]
        match=self.matchers[index]
        start,end=segment["start_block"]*PERIOD,segment["end_block"]*PERIOD
        pending=[]
        for event,keys,is_accepted in ((raw,SCORES[:2],False),(accepted,SCORES[2:],True)):
            if event is None:continue
            _need(type(event) in (tuple,list) and len(event)==2 and _number(event[0])
                  and type(event[1]) is bool,"invalid event shape")
            t,down=event
            pending.append((keys,t,down,start<=t<end and (not is_accepted or t<=now+1e-8)))
        # Do not advance score state on malformed input.
        self.previous=k
        for keys,t,down,valid in pending:
            if not valid:
                self.invalid_events+=1;continue
            local=t-start
            if match[keys[0]] is not None:match[keys[0]].add(local)
            if down and match[keys[1]] is not None:match[keys[1]].add(local)

    def summary(self):
        segments=[]
        for segment,match in zip(self.reference["segments"],self.matchers):
            segments.append({"start_block":segment["start_block"],"end_block":segment["end_block"],
                "scores":{name:value.summary() if value is not None else None for name,value in match.items()}})
        return {"segments":segments,"totals":_totals(segments),"frames_observed":self.previous+1,
                "invalid_events":self.invalid_events,"diagnostic_only":True}


def _validated_report(report,mode):
    _need(type(report) is dict and report.get("complete") is True and report.get("history_mode")==mode,
          "complete selected history mode required")
    identity=report.get("comparison_identity");frames=report.get("expected_frames")
    _need(type(identity) is dict and set(identity)=={"pcm_sha256","reference_sha256","checkpoint_sha256","source_sha256","boundaries","fold"}
          and all(type(identity[k]) is str and _SHA.fullmatch(identity[k]) for k in
                  ("pcm_sha256","reference_sha256","checkpoint_sha256","source_sha256"))
          and type(identity["fold"]) is bool,"invalid comparison identity")
    boundaries=_bounds(identity["boundaries"],frames)
    counts=report.get("counts")
    _need(type(counts) is dict and type(counts.get("frames")) is int and counts["frames"]==frames
          and type(counts.get("missing",0)) is int and 0<=counts.get("missing",0)<=frames
          and type(counts.get("timely",0)) is int and counts.get("timely",0)>=0
          and counts.get("timely",0)+counts.get("missing",0)==frames,"invalid observed counts")
    evidence=report.get("reference_scores")
    _need(type(evidence) is dict and type(evidence.get("frames_observed")) is int
          and evidence["frames_observed"]==frames and type(evidence.get("invalid_events")) is int
          and evidence["invalid_events"]==0 and evidence.get("diagnostic_only") is True
          and type(evidence.get("segments")) is list and len(evidence["segments"])==len(boundaries),
          "incomplete or invalid reference evidence")
    for s,start,end in zip(evidence["segments"],boundaries,boundaries[1:]+[frames]):
        _need(type(s) is dict and type(s.get("start_block")) is int and type(s.get("end_block")) is int
              and (s["start_block"],s["end_block"])==(start,end) and type(s.get("scores")) is dict
              and set(s["scores"])==set(SCORES),"score segment mismatch")
        for score in s["scores"].values():
            if score is None:continue
            _need(type(score) is dict and set(score)=={"ref","pred","hit","f1","out_of_order"}
                  and all(type(score[k]) is int and 0<=score[k]<=MAX_EVENTS for k in ("ref","pred","hit","out_of_order"))
                  and score["pred"]<=end-start and score["hit"]<=min(score["ref"],score["pred"]) and score["out_of_order"]<=score["pred"]
                  and _number(score["f1"]) and abs(score["f1"]-2*score["hit"]/max(1,score["ref"]+score["pred"]))<1e-12,
                  "inconsistent score")
        for raw,accepted in ((SCORES[0],SCORES[2]),(SCORES[1],SCORES[3])):
            a,b=s["scores"][raw],s["scores"][accepted]
            _need((a is None and b is None) or (a is not None and b is not None and a["ref"]==b["ref"]),
                  "raw/accepted reference mismatch")
        for beat,down in ((SCORES[0],SCORES[1]),(SCORES[2],SCORES[3])):
            a,b=s["scores"][beat],s["scores"][down]
            if a is not None and b is not None:
                _need(b["pred"]<=a["pred"],"downbeat prediction count exceeds beats")
    totals=_totals(evidence["segments"])
    _need(evidence.get("totals")==totals,"stored score totals mismatch")
    return identity,evidence,counts.get("missing",0)


def compare_runs(baseline,candidate):
    """Compare two complete actual reports on identical declared local inputs.

    This is not independent provenance verification or a runtime model choice.
    """
    first,a,miss_a=_validated_report(baseline,"reset")
    second,b,miss_b=_validated_report(candidate,"preserve")
    _need(first==second and baseline["expected_frames"]==candidate["expected_frames"],
          "comparison input differs")
    for x,y in zip(a["segments"],b["segments"]):
        for key in SCORES:
            xs,ys=x["scores"][key],y["scores"][key]
            _need((xs is None and ys is None) or (xs is not None and ys is not None and xs["ref"]==ys["ref"]),
                  "comparison reference counts differ")
    delta={}
    for key in SCORES:
        x,y=a["totals"][key],b["totals"][key]
        delta[key]=None if x is None else {k:y[k]-x[k] for k in ("pred","hit","f1","out_of_order")}
    return {"diagnostic_only":True,"provenance_verified":False,"runtime_recommendation":False,
            "baseline":a["totals"],"candidate":b["totals"],"delta":delta,
            "missing_reply_difference":miss_b-miss_a}


def read_local_json(path):
    def pairs(items):
        result={}
        for k,v in items:
            _need(k not in result,"duplicate JSON key");result[k]=v
        return result
    def invalid(_):raise ValueError("nonfinite JSON")
    path=Path(path);before=path.lstat()
    def identity(info):return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns,info.st_mode)
    _need(stat.S_ISREG(before.st_mode) and before.st_size<=MAX_BYTES,"bounded regular copy required")
    flags=os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0)|getattr(os,"O_BINARY",0)
    with os.fdopen(os.open(path,flags),"rb") as source:
        _need(identity(os.fstat(source.fileno()))==identity(before),"copy changed")
        raw=source.read(MAX_BYTES+1)
        _need(len(raw)<=MAX_BYTES and identity(os.fstat(source.fileno()))==identity(before)
              and identity(path.lstat())==identity(before),"copy changed or too large")
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=invalid)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reset_report",type=Path);parser.add_argument("preserve_report",type=Path)
    args=parser.parse_args(argv)
    try:
        result=compare_runs(read_local_json(args.reset_report),read_local_json(args.preserve_report))
        print(json.dumps(result,allow_nan=False,indent=2))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        print("History comparison unavailable or inconsistent.",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":raise SystemExit(main())
