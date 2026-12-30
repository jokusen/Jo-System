# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoLight.models import AudioFeatures
from JoLight.rhythm_recovery import RhythmRecovery
from JoLight.rhythm_continuity import ModelReply
from JoLight.rhythm_bridge import RhythmEvent
class Tests(unittest.TestCase):
    def setUp(self):
        self.c=RhythmRecovery();self.c.start();self.k=0
    def tick(self,reply=True,allow=True):
        t=(self.k+1)*.02; now=t+.01
        f=AudioFeatures(timestamp=t,rms=.1,energy=.7)
        if reply is True:
            reply=ModelReply(self.c.epoch,self.k,self.c.needs_reset,now)
        r=self.c.step(f,now,self.k,reply,allow=allow);self.k+=1
        return r
    def warm(self):
        for _ in range(25):self.assertEqual(self.tick().state,"ENERGY_ONLY")
        self.assertEqual(self.tick().state,"RHYTHM")
    def miss(self):
        e,s,r=self.c.epoch,self.k,self.c.needs_reset
        self.assertEqual(self.tick(None).state,"ENERGY_ONLY")
        return e,s,r
    def ack(self,p):
        return self.c.acknowledge_state(*p,self.k,(self.k+1)*.02)
    def test_contiguous_ack_preserves_state_but_not_cues(self):
        self.warm();p=self.miss();self.assertTrue(self.ack(p))
        self.assertFalse(self.c.needs_reset);self.assertEqual(self.c.healthy,0)
        self.assertEqual(self.c.state_acks,1);self.assertIsNone(self.c.bridge.pending)
        self.warm()
    def test_wrong_epoch_sequence_reset(self):
        self.warm();e,s,r=self.miss()
        for p in ((e+1,s,r),(e,s-1,r),(e,s,not r)):
            self.assertFalse(self.ack(p))
        self.assertTrue(self.ack((e,s,r)))
    def test_no_ack_after_skipped_block(self):
        self.warm();p=self.miss();self.tick(None)
        self.assertFalse(self.ack(p));self.assertTrue(self.c.needs_reset)
    def test_no_ack_after_stop(self):
        p=self.miss();self.tick(None,False)
        self.assertFalse(self.ack(p))
    def test_duplicate_ack(self):
        p=self.miss();self.assertTrue(self.ack(p));self.assertFalse(self.ack(p))
    def test_ack_after_invalid_reply_denied(self):
        self.warm();e,s,r=self.c.epoch,self.k,self.c.needs_reset
        self.tick(ModelReply(e+1,s,r,(s+1)*.02+.01))
        self.assertFalse(self.ack((e,s,r)))
    def test_old_event_cannot_reenter_after_ack(self):
        self.warm();p=self.miss();self.assertTrue(self.ack(p))
        t=(self.k+1)*.02;now=t+.01
        r=self.tick(ModelReply(p[0],self.k,False,now,(RhythmEvent(t,now,True),)))
        self.assertFalse(r.features.beat);self.assertTrue(self.c.needs_reset)
    def test_expired_ack(self):
        p=self.miss()
        self.assertFalse(self.c.acknowledge_state(*p,self.k,100.))
if __name__=="__main__":unittest.main(verbosity=2)
