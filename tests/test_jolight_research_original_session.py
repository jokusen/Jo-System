# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoLight.music_research.session_protocol import *

class OriginalChecks(unittest.TestCase):
    def test_original_checks(self):
        g=SessionGate([0,10,20])
        assert g.step(1,0,2,True,1)
        assert not g.step(1,1,2,False,1)
        assert not g.step(1,2,3,True,1)
        assert not g.step(1,4,4,True,2)
        assert g.step(1,7,5,True,1)
        def reject(args):
            old=vars(g).copy()
            try:g.step(*args)
            except ValueError:pass
            else:raise AssertionError(args)
            assert vars(g)==old
        reject((1,10,6,True,2))
        reject((1,8,6,False,1))
        reject((2,8,5,True,1))
        reject((2,8,6,False,1))
        assert g.step(2,8,6,True,1)
        reject((1,9,7,True,1))
        reject((2,8,7,True,1))
        reject((2,10,7,False,1))
        assert g.step(2,10,7,True,1)
        reject((2,12,8,False,2))
        assert not g.step(2,12,8,True,2)
        assert g.step(2,16,9,True,1)
        assert len(packet(2,17,9,False,bytes(BLOCK)))<4096
        assert len(packet(2,18,10,True,bytes(2*BLOCK)))<4096
        assert not matches((1,18,10,True),2,18,10,True)
        assert not matches((2,17,10,True),2,18,10,True)
        assert matches((2,18,10,True),2,18,10,True)
