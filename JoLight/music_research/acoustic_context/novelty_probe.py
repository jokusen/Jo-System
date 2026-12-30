# SPDX-License-Identifier: EUPL-1.2
"""Compare the original causal candidates on synthetic tone distributions.

No music files, audio input/output, device calls, network or file writes.
This is a numerical research fixture, not a real-world quality benchmark.
"""
from dataclasses import asdict
import json
import numpy as np
from .multiscale import MultiScaleContext
from .adaptive_context import AdaptiveContext

CASES = ("gain", "progression", "new_progression", "return")


def make_signal(rate, gain, case):
    if case not in CASES:
        raise ValueError("case")
    t = np.arange(rate*32)/rate
    tones = [sum(np.sin(2*np.pi*f*t) for f in freqs)/3 for freqs in
             ((261.626,329.628,391.995), (293.665,369.994,440),
              (311.127,415.305,493.883), (246.942,349.228,466.164))]
    seq = [0,1]*16
    if case == "new_progression":
        seq[12:] = [2,3]*10
    if case == "return":
        seq[12:20] = [2,3]*4
    x = np.concatenate([tones[ch][i*rate:(i+1)*rate] for i,ch in enumerate(seq)])*.2*gain
    if case == "gain":
        x[12*rate:20*rate] *= .3
    return x


def replay(cls, x, rate, block):
    observer = cls(rate)
    events = []
    if not 0 < block <= observer.hop:
        raise ValueError("block")
    for start in range(0,len(x),block):
        end = min(start+block,len(x))
        new = observer.update(x[start:end],end/rate)
        if any(event.time > end/rate for event in new):
            raise RuntimeError("noncausal boundary")
        events.extend(new)
        if len(observer.frames)>32 or len(observer.buf)>observer.n:
            raise RuntimeError("observer state exceeded bounds")
        if isinstance(observer, AdaptiveContext) and len(observer.history)>240:
            raise RuntimeError("adaptive history exceeded bounds")
    return events


def compare():
    results = []
    for rate in (16000,48000):
        for gain in (.4,1.):
            for case in CASES:
                x = make_signal(rate,gain,case)
                ref = [12] if case=="new_progression" else [12,20] if case=="return" else []
                for method,cls in (("fixed", MultiScaleContext),("adaptive", AdaptiveContext)):
                    ev = replay(cls,x,rate,rate//50)
                    ok = len(ev)==len(ref) and all(0<=e.time-r<=3 for e,r in zip(ev,ref))
                    results.append({"method":method,"rate":rate,"gain":gain,"case":case,
                                    "pass":ok,"reference_seconds":ref,
                                    "events":[asdict(e) for e in ev]})
    return results


def main():
    rows = compare()
    summary = {method:{"passed":sum(r["pass"] for r in rows if r["method"]==method),
                       "total":sum(r["method"]==method for r in rows)}
               for method in ("fixed","adaptive")}
    print(json.dumps({"scope":"synthetic_only","summary":summary,"cases":rows}, indent=2,
                     allow_nan=False))


if __name__=="__main__":
    main()
