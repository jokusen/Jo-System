# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoLight.music_research.telemetry import Histogram,Matcher
from collections import deque
import tracemalloc

class OriginalChecks(unittest.TestCase):
    def test_original_checks(self):
        h=Histogram();r=deque(maxlen=256)
        for i in range(500000):
            v=float(i%100)/10;h.append(v);r.append((i,v))
        assert h.n==500000 and len(h.counts)==1001 and len(r)==256
        assert 9.4<=h.p95()<=9.6 and h.maximum==9.9
        h.append(120);assert h.counts[-1]==1 and h.maximum==120
        m=Matcher([4,5,6],10)
        for t in (4.01,4.02,5.06,5.8,6.03):m.add(t)
        assert m.summary()==dict(ref=3,pred=5,hit=3,f1=.75,out_of_order=0)
