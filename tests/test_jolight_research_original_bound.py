# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoLight.music_research.budget import Budget

class OriginalChecks(unittest.TestCase):
    def test_original_checks(self):
        b=Budget()
        for n in range(1000):
            for i in range(50):b.observe(b.tick*.02,10,i>=5)
            for i in range(150):b.observe(b.tick*.02,10,True)
        assert b.total_changes==2000 and len(b.changes)==128
        assert sum(b.level_ticks)==200000 and len(b.samples)==50 and b.level==0
        assert all(b.allows(n,749) for n in ('rhythm','key','context','motif'))
