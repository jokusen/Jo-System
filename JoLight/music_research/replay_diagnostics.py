# SPDX-License-Identifier: EUPL-1.2
"""Read-only replay diagnostics from the original December 19 evaluations.

Inputs are caller-supplied event times or already recorded operator metrics.
No file loading, inference, music generation, process start or output control.
Oracle hypotheses use the reference and are never runtime recommendations.
"""
from math import isfinite
from statistics import median, mean
from .telemetry import Matcher

MAX_EVENTS = 200_000
MAX_ROWS = 100_000
MAX_STAGES = 256
MAX_VARIANTS = 16


def _need(condition, reason):
    if not condition:
        raise ValueError(reason)


def _number(value, *, maximum=1e12, minimum=0):
    _need(type(value) in (float, int) and minimum <= value <= maximum
          and isfinite(value), "invalid numeric evidence")
    return value


def _sequence(values, limit):
    _need(type(values) in (list, tuple) and len(values) <= limit,
          "invalid or oversized evidence sequence")
    return values


def _times(values):
    return [_number(v) for v in _sequence(values, MAX_EVENTS)]


def _period(times):
    return median(y-x for x,y in zip(times,times[1:])) if len(times)>1 else None


def _score(ref,pred,hi):
    matcher=Matcher(ref,hi)
    for t in pred:
        matcher.add(t)
    return matcher.summary()


def beat_diagnostics(reference, predictions, duration, *, expected=None):
    """Retain the original fixed [4 s, duration-.1 s) and +/-70 ms scoring.

    Missing references remain unknown. Phase/decimation alternatives only
    explain an observed score after the fact. No event arrays are returned.
    """
    duration=_number(duration,minimum=.1)
    hi=duration-.1
    predictions=_times(predictions)
    output={"diagnostic_only":True,"baseline":None,"reference_outside_audio":None,
            "reference_period":None,"prediction_period":None,"period_ratio":None,
            "best_phase":None,"best_decimation":None}
    if reference is None:
        _need(expected is None,"cannot verify a missing reference")
        return output
    reference=_times(reference)
    _need(all(a<b for a,b in zip(reference,reference[1:])),
          "reference must be strictly increasing")
    ref=[v for v in reference if 4<=v<hi]
    pred=[v for v in predictions if 4<=v<hi]
    baseline=_score(ref,pred,hi)
    if expected is not None:
        _need(type(expected) is dict and baseline==expected,
              "stored score differs from recomputed score")
    output.update(baseline=baseline,
                  reference_outside_audio=sum(t>=duration for t in reference),
                  reference_period=_period(ref))
    # Do not interpret invalid chronology as a regular beat period.
    if baseline["out_of_order"] or any(a>=b for a,b in zip(predictions,predictions[1:])):
        return output
    d,dr=_period(pred),_period(ref)
    output.update(prediction_period=d,period_ratio=d/dr if d and dr else None)
    if d:
        hypotheses=[]
        for frac in (-.5,-.25,0,.25,.5):
            shift=frac*d
            hypotheses.append(dict(fraction=frac,shift=shift,
                              score=_score(ref,[t+shift for t in predictions],hi)))
        output["best_phase"]=max(hypotheses,key=lambda x:x["score"]["f1"])
    if ref:
        hypotheses=[]
        for n in (1,2,3,4):
            for ph in range(n):
                hypotheses.append(dict(step=n,phase=ph,score=_score(ref[ph::n],pred,hi)))
        output["best_decimation"]=max(hypotheses,key=lambda x:x["score"]["f1"])
    return output


def aggregate_scores(scores):
    """Micro-average actual one-to-one counts, not oracle F1 or track averages."""
    total=dict(ref=0,pred=0,hit=0)
    for score in _sequence(scores,MAX_ROWS):
        _need(type(score) is dict,"missing score")
        counts=tuple(score.get(k) for k in total)
        _need(all(type(v) is int and 0<=v<=MAX_EVENTS for v in counts)
              and counts[2]<=min(counts[:2]),"invalid score counts")
        for key,value in zip(total,counts):
            total[key]+=value
    total["f1"]=2*total["hit"]/max(1,total["ref"]+total["pred"])
    return total


def _timing_summary(value,count):
    _need(type(value) is dict and set(value)=={"median","p95","p99","max","over12"},
          "invalid timing summary")
    quantiles=[_number(value[k]) for k in ("median","p95","p99","max")]
    _need(quantiles==sorted(quantiles) and type(value["over12"]) is int
          and 0<=value["over12"]<=count,"invalid timing summary")
    return dict(value)


def _run(data):
    _need(type(data) is dict,"invalid run")
    rows=_sequence(data.get("rows"),MAX_ROWS)
    positions=[]
    for k,row in enumerate(rows):
        _need(type(row) is dict and type(row.get("k")) is int and row["k"]==k,"invalid frame row")
        pos,frames=row.get("pos"),row.get("frames")
        _need(type(pos) is int and 0<=pos<=MAX_ROWS and type(frames) is int
              and frames in (0,1),"invalid frame position/count")
        positions.append((pos,frames))
    logits=_sequence(data.get("logits"),MAX_ROWS)
    _need(len(logits)==sum(v[1] for v in positions),"logits/frame count differs")
    for row in logits:
        _need(len(_sequence(row,MAX_STAGES))>0,"empty logits row")
        for v in row:
            _number(v,minimum=-1e12)
    events=[]
    last=-1
    for event in _sequence(data.get("events"),MAX_EVENTS):
        _need(len(_sequence(event,3))==3,"invalid event tuple")
        k,t,down=event
        _need(type(k) is int and last<k<len(rows) and type(down) is bool,
              "invalid emitted event")
        events.append((k,_number(t),down))
        last=k
    cache=data.get("cache")
    _need(type(cache) is int and 0<=cache<=10**12,"invalid cache bytes")
    return positions,logits,events,_timing_summary(data.get("wall"),len(rows)),_timing_summary(data.get("cpu"),len(rows)),cache


def _stage_group(name):
    if name.endswith("_freq"):return "frontend_frequency"
    if name.endswith("_time"):return "frontend_time"
    if name.endswith("_conv") or name=="stem":return "frontend_conv"
    if name.endswith("_attn"):return "main_attention"
    if name.endswith("_ff"):return "main_ff"
    return "other"


def operator_comparison(baseline, profile, alternatives):
    """Compare same-position replay traces and original CPU-stage groups.

    Wall and CPU summaries are kept separate. Equal emitted events are a
    replay invariant, not evidence that the underlying rhythm is correct.
    """
    basepos,base_logits,base_events,wall,cpu,cache=_run(baseline)
    _need(type(alternatives) is dict and len(alternatives)<=MAX_VARIANTS
          and not {"profile","base"} & alternatives.keys(),"invalid variant list")
    comparison=[dict(mode="base",wall=wall,cpu=cpu,cache_bytes=cache,event_count=len(base_events),
                     events_equal=True,max_logit_error=0 if base_logits else None)]
    for mode,data in {"profile":profile,**alternatives}.items():
        _need(type(mode) is str and 0<len(mode)<=64,"invalid variant name")
        pos,logits,events,wall,cpu,cache=_run(data)
        _need(pos==basepos and len(logits)==len(base_logits)
              and all(len(a)==len(b) for a,b in zip(logits,base_logits)),
              "replays do not share positions/logit dimensions")
        error=max((abs(x-y) for a,b in zip(logits,base_logits)
                   for x,y in zip(a,b)),default=None)
        comparison.append(dict(mode=mode,wall=wall,cpu=cpu,cache_bytes=cache,event_count=len(events),
                               events_equal=events==base_events,max_logit_error=error))
        if mode=="profile":
            _need(events==base_events,"profile changed emitted events")
    names=_sequence(profile.get("names"),MAX_STAGES)
    _need(len(names)>0 and all(type(n) is str and 0<len(n)<=128 for n in names)
          and len(set(names))==len(names),"invalid stage names")
    groups={}
    for i,n in enumerate(names):
        groups.setdefault(_stage_group(n),[]).append(i)
    active=[]
    for row in profile["rows"]:
        values=_sequence(row.get("stages"),MAX_STAGES)
        _need(len(values)==len(names),"profile stage dimension differs")
        for v in values:
            _number(v)
        for key in ("mel","post","cpu"):
            _number(row.get(key))
        if row["frames"]:
            active.append(row)
    def summarize(rows):
        if not rows:return {}
        result={}
        for g,ix in groups.items():
            vals=[sum(r["stages"][i] for i in ix) for r in rows]
            result[g]=dict(mean_ms=mean(vals),median_ms=median(vals))
        return result|dict(mel_mean_ms=mean(r["mel"] for r in rows),
                           post_mean_ms=mean(r["post"] for r in rows),
                           mean_cpu_ms=mean(r["cpu"] for r in rows),n=len(rows))
    return dict(diagnostic_only=True,comparison=comparison,
                normal=summarize([r for r in active if r["cpu"]<=12]),
                over12=summarize([r for r in active if r["cpu"]>12]),
                position={f"{lo}:{hi}":summarize([r for r in active if lo<=r["pos"]<hi])
                          for lo,hi in ((0,32),(32,128),(128,257),(257,1000))})
