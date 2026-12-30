# SPDX-License-Identifier: EUPL-1.2
"""Original synthetic motif comparison, adapted to the public V2 scanner.

Only seeded diagnostic tone sequences in memory. No recordings, devices,
network, model download, or output of audio. No real-world validation.
"""
import argparse
import json
import time

import numpy as np

from .flex import identify, salience, template
from .stream_v2 import Scanner

SR = 24000
BLOCK = 480
MOTIFS = ((0,5,3,8,2,7,10,5), (0,2,8,3,11,5,9,2),
          (0,7,11,4,9,2,5,7), (0,3,10,6,2,9,4,1),
          (0,6,2,8,3,11,7,5), (0,4,1,7,10,3,6,2))
DURATIONS = (.44,.36,.63,.40,.48,.54,.35,.60)
STREAM_CASES = ((202612140835,False), (202612140836,False),
                (202612141055,False), (202612140837,True),
                (202612141056,True))


def synth(rng, seq, stretch=1., shift=0, mix=0., jitter=0., reed=False):
    chunks = []
    for pitch, duration in zip(seq, DURATIONS):
        t = np.arange(round(SR*duration*stretch*(1+rng.uniform(-jitter,jitter))))/SR
        f = 440*2**((60+pitch+shift-69)/12)
        phase = rng.uniform(0,2*np.pi)
        a = np.sin(2*np.pi*f*t+phase)
        if reed:
            a = .7*a+.25*np.sin(2*np.pi*2*f*t+.4)+.15*np.sin(2*np.pi*3*f*t+.8)
        envelope = np.minimum(1,t/.025)*np.minimum(1,(len(t)/SR-t)/.045)
        chunks.append(.3*a*envelope)
    x = np.r_[np.zeros(2400),np.concatenate(chunks),np.zeros(2400)]
    if mix:
        t = np.arange(len(x))/SR
        notes = rng.choice(np.arange(60,77),size=int(len(x)/SR/.29)+2,replace=True)
        f = 440*2**((notes[(t/.29).astype(int)]-69)/12)
        other = .7*np.sin(2*np.pi*np.cumsum(f)/SR)+.18*np.sin(2*np.pi*82.4*t)+.12*rng.normal(size=len(t))*np.exp(-18*(t%.43))
        other *= np.sqrt(np.mean(x*x))/max(1e-12,np.sqrt(np.mean(other*other)))
        x = x+mix*other
    return x


def _gallery(rng):
    result = [template(salience(synth(rng,p))) for p in MOTIFS]
    if not all(len(t)==8 for t in result):
        raise ValueError('synthetic reference extraction did not yield eight tones')
    return result


def transfer_report(jitters=(0.,.15,.30), levels=(0.,1.,1.5), motif_ids=range(6)):
    """Original 216 completed-clip cases by default; timings are observational."""
    rng = np.random.default_rng(202612140723)
    gallery = _gallery(rng)
    rows = []
    levels = tuple(levels)
    motif_ids = tuple(motif_ids)
    for jitter in jitters:
        for level in levels:
            for i in motif_ids:
                p = MOTIFS[i]
                q = list(p); q[3] += 1
                cases = [('repeat',p,1.22,-4,False), ('repeat',p,.80,3,True),
                         ('variation',q,.93,2,True), ('unknown',p[::-1],1,0,False)]
                for j,(truth,seq,tempo,shift,reed) in enumerate(cases):
                    x = synth(rng,seq,tempo,shift,level,jitter,reed)
                    start = time.perf_counter()
                    pred,kind,score,margin,sh = identify(salience(x),gallery)
                    wall = time.perf_counter()-start
                    rows.append(dict(jitter=jitter,level=level,id=i,case=j,truth=truth,
                                     pred=pred,kind=kind,score=score,margin=margin,shift=sh,
                                     wall=wall,duration=len(x)/SR,
                                     correct=truth==kind and (truth=='unknown' or pred==i)))
    return rows


def generate(seed, negative=False):
    """One original six-occurrence stream, or reversed-tone negative stream."""
    rng = np.random.default_rng(seed)
    gallery = _gallery(rng)
    audio=[]; truth=[]; pos=0
    def add(x):
        nonlocal pos
        audio.append(x); pos+=len(x)
    def distract(duration):
        t = np.arange(round(SR*duration))/SR
        f = 440*2**((rng.choice(np.arange(59,78),int(duration/.31)+2)[(t/.31).astype(int)]-69)/12)
        return .17*np.sin(2*np.pi*np.cumsum(f)/SR)+.035*rng.normal(size=len(t))
    for i in (3,0,5,1,4,2):
        add(distract(float(rng.uniform(1.3,2.7))))
        p = list(MOTIFS[i]); kind = 'variation' if i%2 else 'repeat'
        if negative:
            p = p[::-1]
        elif kind=='variation':
            p[3] += 1
        start = pos/SR
        add(synth(rng,p,float(rng.uniform(.85,1.15)),int(rng.integers(-4,5)),.7,.12,True))
        if not negative:
            truth.append(dict(start=start,end=pos/SR,id=i,kind=kind))
    add(distract(3))
    return np.concatenate(audio),gallery,truth


def run_stream(x, gallery):
    scanner=Scanner(gallery); events=[]; costs=[]; max_buffer=0
    for i in range(0,len(x)-BLOCK+1,BLOCK):
        t=time.perf_counter(); found=scanner.feed(x[i:i+BLOCK]); costs.append(time.perf_counter()-t)
        now=(i+BLOCK)/SR
        for event in found:
            if not (0 <= event['start'] < event['end'] <= event['available'] <= now+1e-8):
                raise ValueError('non-causal motif event in benchmark')
        events.extend(found); max_buffer=max(max_buffer,len(scanner.features))
    return events,costs,max_buffer,scanner.gate


def match_events(events, truth):
    """Match one prediction per same-ID reference at IoU >= 0.6."""
    used=set(); hits=[]
    for event in events:
        scores=[]
        for j,r in enumerate(truth):
            iou=max(0,min(event['end'],r['end'])-max(event['start'],r['start']))/max(1e-9,max(event['end'],r['end'])-min(event['start'],r['start']))
            if j not in used and r['id']==event['id'] and iou>=.6:
                scores.append((iou,j))
        if scores:
            iou,j=max(scores); used.add(j); r=truth[j]
            hits.append(dict(id=event['id'],iou=iou,delay=event['available']-r['end'],
                             kind_ok=event['kind']==r['kind']))
    return hits


def evaluate(x,gallery,truth):
    events,costs,buf,gate=run_stream(x,gallery); hits=match_events(events,truth)
    return dict(duration=len(x)/SR,reference=len(truth),predicted=len(events),hits=len(hits),
                false=len(events)-len(hits),kind_correct=sum(h['kind_ok'] for h in hits),
                max_buffer=buf,stale=gate.stale,suppressed=gate.duplicates,compute=sum(costs),
                p99_ms=float(np.quantile(costs,.99)*1000) if costs else None,
                max_ms=max(costs)*1000 if costs else None,events=events,matches=hits,
                references=list(truth))


def stream_report():
    rows=[]
    for seed,negative in STREAM_CASES:
        x,gallery,truth=generate(seed,negative)
        row=evaluate(x,gallery,truth); row.update(seed=seed,negative=negative)
        rows.append(row)
    return rows


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=('transfer','stream','all'),default='all')
    args=parser.parse_args(argv)
    report={'synthetic_only':True,'scanner':'stream_v2'}
    if args.mode in ('transfer','all'):
        report['transfer']=transfer_report()
    if args.mode in ('stream','all'):
        report['stream']=stream_report()
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=='__main__':
    main()
