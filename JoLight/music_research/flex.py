# SPDX-License-Identifier: EUPL-1.2
"""Constrained note-duration alignment, on completed phrase candidates."""
import numpy as np
from .base_track import salience,template,identify as fixed
SHIFTS=np.arange(-12,13)
def align(s,g):
    n=len(s);m=len(g)
    if m<6 or n<20:return (0.,0,0)
    # Boundaries between observed gallery note interiors, not query annotations.
    b=np.array([0]+[(g[i-1][2]+g[i][1])/2 for i in range(1,m)]+[1.])
    centers=np.rint(b*n).astype(int)
    step=max(1,round(n/100))
    choices=[np.array([0])]+[np.unique(np.r_[np.arange(max(1,c-round(.12*n)),min(n-1,c+round(.12*n))+1,step),c]) for c in centers[1:-1]]+[np.array([n])]
    cum=np.vstack([np.zeros((1,s.shape[1])),np.cumsum(np.minimum(s/.28,1),axis=0)])
    prev=np.zeros((25,1));counts=np.zeros((25,1),int)
    for k,(p,_,_) in enumerate(g):
        a=choices[k][:,None];e=choices[k+1][None,:];length=e-a
        expected=max(1,(b[k+1]-b[k])*n)
        valid=(length>=max(4,.48*expected))&(length<=1.65*expected)
        lo=np.clip(a+np.maximum(0,(length*.22).astype(int)),0,n)
        hi=np.clip(e-np.maximum(0,(length*.22).astype(int)),0,n)
        pitches=p+SHIFTS;validpitch=(pitches>=0)&(pitches<s.shape[1])
        pp=np.clip(pitches,0,s.shape[1]-1)
        vals=(cum[hi[:,:,None],pp]-cum[lo[:,:,None],pp])/np.maximum(1,hi-lo)[:,:,None]
        vals=vals.transpose(2,0,1);vals[~validpitch]=0
        # Discourage arbitrary time warping; score and count follow same path.
        penalty=.10*np.abs(length/expected-1)
        score=prev[:,:,None]+vals-penalty[None,:,:]
        score=np.where(valid[None,:,:],score,-1e9)
        idx=score.argmax(axis=1)
        prev=np.take_along_axis(score,idx[:,None,:],axis=1)[:,0,:]
        counts=np.take_along_axis(counts,idx,axis=1)+ (np.take_along_axis(vals,idx[:,None,:],axis=1)[:,0,:]>=.72)
    i=int(np.argmax(prev[:,0]))
    return float(prev[i,0]/m),int(counts[i,0]),int(SHIFTS[i])
def identify(s,gallery):
    if len(s)<20 or len(gallery)<2:return None,'unknown',0.,0.,0
    best=[align(s,g) for g in gallery]
    rank=sorted(range(len(best)),key=lambda i:best[i],reverse=True)
    i,j=rank[:2];score,count,shift=best[i];margin=score-best[j][0];n=len(gallery[i])
    if margin<.10 or score<.78 or count<n-1:return None,'unknown',score,margin,shift
    return i,'repeat' if count==n else 'variation',score,margin,shift
