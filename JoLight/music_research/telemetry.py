# SPDX-License-Identifier: EUPL-1.2
"""Fixed-cardinality online latency summaries. Quantiles are upper bin edges."""
from collections import deque
from math import isfinite,ceil
class Histogram:
    def __init__(self,width=.1,bins=1000):
        self.width=width;self.counts=[0]*(bins+1);self.n=0;self.maximum=0.
    def append(self,v):
        assert isfinite(v) and v>=0
        self.n+=1;self.maximum=max(self.maximum,v)
        self.counts[min(len(self.counts)-1,int(v/self.width))]+=1
    def p95(self):
        if not self.n:return None
        threshold=ceil(.95*self.n);n=0
        for i,v in enumerate(self.counts):
            n+=v
            if n>=threshold:return self.maximum if i==len(self.counts)-1 else (i+1)*self.width
    def summary(self):
        return dict(n=self.n,p95_upper_ms=self.p95(),max_ms=self.maximum,overflow=self.counts[-1],bins=len(self.counts))
class Matcher:
    def __init__(self,ref,hi):
        self.ref=None if ref is None else sorted(t for t in ref if 4<=t<hi)
        self.hi=hi;self.i=0;self.pred=0;self.hit=0;self.last=-1.;self.out_of_order=0
    def add(self,t):
        if self.ref is None or not 4<=t<self.hi:return
        self.pred+=1
        if t<=self.last:self.out_of_order+=1;return
        self.last=t
        while self.i<len(self.ref) and self.ref[self.i]<t-.07:self.i+=1
        if self.i<len(self.ref) and self.ref[self.i]<=t+.07:
            self.hit+=1;self.i+=1
    def summary(self):
        if self.ref is None:return None
        a,b,c=len(self.ref),self.pred,self.hit
        return dict(ref=a,pred=b,hit=c,f1=2*c/max(1,a+b),out_of_order=self.out_of_order)
