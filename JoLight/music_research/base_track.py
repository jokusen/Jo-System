# SPDX-License-Identifier: EUPL-1.2
"""Research-only polyphonic template following on completed audio.
No known query note timings, no output, no model training."""
import numpy as np
SR=24000;N=1920;H=480;FFT=8192
PITCH=np.arange(45,89)
F=440*2**((PITCH-69)/12)
B=np.round(F*FFT/SR).astype(int)
WIN=np.hanning(N)
def salience(x):
    frames=[]
    for i in range(0,len(x)-N+1,H):
        q=x[i:i+N];z=np.abs(np.fft.rfft(q*WIN,n=FFT))
        # Local peak support, not all energy in a pitch band.
        j=np.arange(1,len(z)-1);j=j[(z[j]>z[j-1])&(z[j]>=z[j+1])]
        j=j[(j>=B[0]-2)&(j<=B[-1]+4)]
        v=np.zeros(len(PITCH))
        if len(j) and np.sqrt(np.mean(q*q))>.005:
            a,b,c=np.log(np.maximum(np.stack([z[j-1],z[j],z[j+1]]),1e-12))
            off=np.clip(.5*(a-c)/np.minimum(a-2*b+c,-1e-12),-.5,.5)
            p=np.rint(69+12*np.log2((j+off)*SR/FFT/440)).astype(int)
            valid=(p>=PITCH[0])&(p<=PITCH[-1])
            np.maximum.at(v,p[valid]-PITCH[0],z[j[valid]])
        frames.append(v/max(v.max(),1e-12))
    return np.asarray(frames,dtype=float).reshape(-1,len(PITCH))
def template(s):
    if not len(s):return []
    v=np.argmax(s,axis=1);valid=s.max(axis=1)>.1
    runs=[]
    for i,p in enumerate(v):
        if not valid[i]:continue
        if runs and runs[-1][0]==p and i-runs[-1][2]<=3:runs[-1][2]=i
        else:runs.append([int(p),i,i])
    runs=[r for r in runs if r[2]-r[1]>=4]
    return [(p,(a+.2*(b-a))/len(s),(b-.2*(b-a))/len(s)) for p,a,b in runs]
def identify(s,gallery):
    if len(s)<20 or len(gallery)<2:return None,'unknown',0.,0.,0
    best=[]
    for g in gallery:
        if len(g)<6:best.append((0.,0,0));continue
        scores=[]
        for shift in range(-12,13):
            vals=[]
            for p,a,b in g:
                p+=shift
                q=s[int(a*len(s)):max(int(a*len(s))+1,int(b*len(s))),p] if 0<=p<s.shape[1] else np.zeros(1)
                vals.append(float(np.mean(np.minimum(q/.28,1))))
            # Mean capped relative spectral support per note, plus note coverage.
            scores.append((float(np.mean(vals)),sum(v>=.72 for v in vals),shift))
        best.append(max(scores))
    rank=sorted(range(len(best)),key=lambda i:best[i],reverse=True)
    i,j=rank[:2];score,count,shift=best[i];margin=score-best[j][0];n=len(gallery[i])
    if margin<.10 or score<.78 or count<n-1:return None,'unknown',score,margin,shift
    return i,'repeat' if count==n else 'variation',score,margin,shift
