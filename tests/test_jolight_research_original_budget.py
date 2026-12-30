# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoLight.music_research.budget import Budget

class OriginalChecks(unittest.TestCase):
    def test_original_checks(self):
        b=Budget()
        def window(bad):
            for i in range(50):b.observe(b.tick*.02,10,i>=bad)
        window(0);assert b.level==0
        window(5);assert b.level==1 and not b.allows('context',199)
        window(5);assert b.level==2 and not b.allows('key',749) and b.allows('key',1499)
        window(5);assert b.level==3 and not b.allows('motif',9)
        assert b.allows('rhythm',0)
        window(0);window(0);assert b.level==3
        window(0);assert b.level==2
        for i in range(6):window(0)
        assert b.level==0
        assert len(b.samples)==50
        window(2);assert b.level==1
        window(1);assert b.level==1
