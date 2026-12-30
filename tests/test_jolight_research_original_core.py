# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoLight.music_research.core_policy import CorePolicy,loads

class OriginalChecks(unittest.TestCase):
    def test_original_checks(self):
        p=CorePolicy()
        busy={1:10,5:4,3:82,7:100}
        p.observe(1,busy);assert p.proposed is None
        p.observe(2,busy);assert p.proposed==1
        p.commit(2,1);assert p.current==1 and p.total==1
        p.observe(3,{1:100,5:90,3:10,7:10})
        p.observe(4,{1:100,5:90,3:10,7:10});assert p.proposed is None
        p.observe(6,{1:100,5:90,3:10,7:10});assert p.proposed==3
        p.commit(6,3);assert p.current==3
        p.observe(10,{i:90 for i in busy});assert p.proposed is None
        p.observe(11,{});assert p.high==0
        p.observe(12,{1:0,3:float('nan'),5:0,7:0});assert p.proposed is None
        a=[f'cpu{i} 0 0 0 0 0 0 0 0' for i in busy]
        b=[f'cpu{i} 20 0 0 80 0 0 0 0' for i in busy]
        assert loads(a,b)=={i:20. for i in busy}
