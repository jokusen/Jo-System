# SPDX-License-Identifier: EUPL-1.2
import unittest,tempfile
from pathlib import Path
from dataclasses import replace
from JoLight.models import AudioFeatures
from JoLight.brain import LightingBrain
from JoLight.rhythm_continuity import RhythmContinuity,ModelReply
from JoLight.rhythm_bridge import RhythmEvent

class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.c=RhythmContinuity();self.c.start();self.k=0
    def tick(self,reply=True,beat=False,**kw):
        t=(self.k+1)*.02;now=t+.01
        f=AudioFeatures(timestamp=t,rms=.2,energy=.8,bass=.6,mid=.4,high=.3,beat=True,bpm=180.,beat_confidence=1.)
        if reply is True:
            e=(RhythmEvent(t,now,True),) if beat else ()
            reply=ModelReply(self.c.epoch,self.k,self.c.needs_reset,now,e)
        if "feature" in kw:f=replace(f,**kw.pop("feature"))
        r=self.c.step(f,now,self.k,reply,**kw);self.k+=1
        return r
    def warm(self):
        for i in range(25):
            r=self.tick(beat=True)
            self.assertTrue(r.source_valid);self.assertEqual(r.state,"ENERGY_ONLY")
            self.assertFalse(r.features.beat)
        self.assertEqual(self.tick().state,"RHYTHM")
    def test_warmup_and_fresh_beat(self):
        self.warm()
        r=self.tick(beat=True)
        self.assertTrue(r.features.beat);self.assertIsNone(r.features.downbeat)
        self.assertFalse(r.features.rhythm_degraded)
    def test_timeout_keeps_energy_drops_rhythm(self):
        self.warm();old=self.c.epoch
        r=self.tick(None)
        self.assertTrue(r.source_valid);self.assertEqual(r.state,"ENERGY_ONLY")
        self.assertEqual(r.features.energy,.8);self.assertEqual(r.features.bpm,0)
        self.assertFalse(r.features.beat);self.assertEqual(self.c.epoch,old+1)
        self.assertTrue(self.c.needs_reset)
        for i in range(100):self.assertTrue(self.tick(None).source_valid)
        self.assertEqual(self.c.epoch,old+1)
    def test_old_epoch_not_replayed(self):
        self.warm();old=self.c.epoch;self.tick(None)
        t=(self.k+1)*.02
        r=self.tick(ModelReply(old,self.k,False,t+.01,(RhythmEvent(t,t+.01,True),)))
        self.assertFalse(r.features.beat);self.assertTrue(self.c.needs_reset)
    def test_recovery_requires_reset_and_full_warmup(self):
        self.warm();self.tick(None)
        t=(self.k+1)*.02
        self.assertEqual(self.tick(ModelReply(self.c.epoch,self.k,False,t+.01)).state,"ENERGY_ONLY")
        self.assertTrue(self.c.needs_reset)
        self.warm()
        self.assertTrue(self.tick(beat=True).features.beat)
    def test_interrupted_warmup_restarts(self):
        for i in range(10):self.tick()
        e=self.c.epoch;self.tick(None)
        self.assertEqual(self.c.epoch,e+1);self.assertEqual(self.c.healthy,0)
        self.warm()
    def test_expired_reply_and_event(self):
        self.warm();t=(self.k+1)*.02
        r=self.tick(ModelReply(self.c.epoch,self.k,False,t-.001))
        self.assertEqual(r.state,"ENERGY_ONLY")
        self.warm();t=(self.k+1)*.02
        r=self.tick(ModelReply(self.c.epoch,self.k,False,t+.01,(RhythmEvent(t-.08,t+.01,True),)))
        self.assertFalse(r.features.beat);self.assertTrue(self.c.needs_reset)
    def test_wrong_seq_invalidates_generation(self):
        self.warm();t=(self.k+1)*.02
        r=self.tick(ModelReply(self.c.epoch,self.k-1,False,t+.01))
        self.assertEqual(r.state,"ENERGY_ONLY")
    def test_blackout_stops_and_does_not_restart(self):
        self.warm();r=self.tick(allow=False)
        self.assertFalse(r.source_valid);self.assertEqual(r.state,"STOPPED")
        for i in range(30):self.assertFalse(self.tick().source_valid)
        self.c.start();self.warm()
    def test_invalid_audio_requires_explicit_restart(self):
        self.warm();r=self.tick(None,feature={"rms":float("nan")})
        self.assertFalse(r.source_valid)
        self.assertFalse(self.tick().source_valid)
    def test_audio_gap_is_not_rhythm_only(self):
        self.warm();self.k+=8
        self.assertFalse(self.tick().source_valid)
    def test_old_feature_is_not_rhythm_only(self):
        self.warm()
        self.assertFalse(self.tick(feature={"timestamp":0.}).source_valid)
    def test_pending_event_cancelled(self):
        self.warm();t=(self.k+1)*.02
        r=self.tick(ModelReply(self.c.epoch,self.k,False,t+.01,(RhythmEvent(t+.04,t+.01,True),)))
        self.assertFalse(r.features.beat)
        self.assertIsNotNone(self.c.bridge.pending)
        self.tick(None)
        self.assertIsNone(self.c.bridge.pending)
        self.warm()

class BrainDegradedTests(unittest.TestCase):
    def test_old_accent_and_strobe_cleared_even_if_bad_beat_flag(self):
        with tempfile.TemporaryDirectory() as d:
            b=LightingBrain(str(Path(d)/"prefs.json"));b.set_mode("Party")
            f=AudioFeatures(rms=.2,energy=.9,bass=.8,high=.8,beat=True,section="steady",rhythm_observed=True,downbeat=True)
            old=b.update(f,now=1.)
            self.assertGreater(old.accent,0);self.assertGreater(old.strobe,0)
            r=b.update(replace(f,rhythm_degraded=True,section="drop"),now=1.02)
            self.assertEqual(r.accent,0);self.assertEqual(r.strobe,0);self.assertGreater(r.intensity,0)
            r=b.update(replace(f,rhythm_degraded=True,beat=False),now=1.04)
            self.assertEqual(r.accent,0);self.assertEqual(r.strobe,0)
    def test_recovered_beat_is_fresh(self):
        with tempfile.TemporaryDirectory() as d:
            b=LightingBrain(str(Path(d)/"prefs.json"));b.set_mode("Rock")
            f=AudioFeatures(rms=.2,energy=.9,bass=.8,high=.8,beat=False,section="steady",rhythm_observed=True,rhythm_degraded=True)
            self.assertEqual(b.update(f,now=1.).accent,0)
            self.assertEqual(b.update(replace(f,rhythm_degraded=False),now=1.02).accent,0)
            self.assertGreater(b.update(replace(f,rhythm_degraded=False,beat=True),now=1.5).accent,0)
if __name__=="__main__":unittest.main(verbosity=2)
