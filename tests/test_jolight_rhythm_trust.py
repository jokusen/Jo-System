# SPDX-License-Identifier: EUPL-1.2
import unittest,tempfile
from pathlib import Path
from JoLight.models import AudioFeatures
from JoLight.brain import LightingBrain
from JoLight.rhythm_trust import DownbeatTrust
from JoLight.rhythm_bridge import RhythmBridge,RhythmEvent

class TrustTests(unittest.TestCase):
    def test_confirm_observed_meter_only(self):
        for meter in (3,4,5,6,7):
            t=DownbeatTrust()
            result=[t.observe(i*.5,i%meter==0) for i in range(4*meter)]
            self.assertTrue(all(x is None for x in result[:3*meter]))
            self.assertIs(result[3*meter],True)
            self.assertIs(result[3*meter+1],False)
            self.assertEqual(t.locked_meter,meter)
    def test_wrong_short_meter_never_locks(self):
        t=DownbeatTrust()
        self.assertTrue(all(t.observe(i*.5,i%2==0) is None for i in range(50)))
    def test_missed_and_extra_downbeat_unlock(self):
        for extra in (False,True):
            t=DownbeatTrust()
            for i in range(13):t.observe(i*.5,i%4==0)
            self.assertEqual(t.locked_meter,4)
            if extra:self.assertIsNone(t.observe(6.5,True))
            else:
                for i in range(13,17):r=t.observe(i*.5,False)
                self.assertIsNone(r)
            self.assertIsNone(t.locked_meter)
    def test_tempo_change_and_reset(self):
        t=DownbeatTrust()
        for i in range(13):t.observe(i*.5,i%4==0)
        self.assertIsNone(t.observe(6.8,False))
        self.assertIsNone(t.locked_meter)
        self.assertIsNone(t.observe(float("nan"),True))
        self.assertEqual(t.beats,0)
    def test_invalid_meter_change_relocks(self):
        t=DownbeatTrust()
        for i in range(13):t.observe(i*.5,i%4==0)
        for i in range(13,22):
            r=t.observe(i*.5,(i-12)%3==0)
            if i<21:self.assertIsNone(t.locked_meter if i>=15 else None)
        self.assertIs(r,True)
        self.assertEqual(t.locked_meter,3)

class BrainTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.b=LightingBrain(str(Path(self.tmp.name)/"learning.json"))
        self.b.set_mode("Party")
    def feat(self,obs=False,down=None,beat=True):
        return AudioFeatures(rms=.2,energy=.9,bass=.8,high=.8,beat=beat,section="steady",rhythm_observed=obs,downbeat=down)
    def test_legacy_first_beat_unchanged(self):
        self.assertGreater(self.b.update(self.feat(),now=1.).strobe,0)
    def test_explicit_unknown_never_assumes_four(self):
        for i in range(15):
            self.assertEqual(self.b.update(self.feat(True,None),now=1+i*.5).strobe,0)
    def test_true_downbeat_not_four_counter(self):
        values=[self.b.update(self.feat(True,i%3==2),now=1+i*.5).strobe>0 for i in range(9)]
        self.assertEqual(values,[False,False,True]*3)
    def test_false_or_no_beat_is_not_strong(self):
        self.assertEqual(self.b.update(self.feat(True,True,False),now=1.).strobe,0)
        self.assertEqual(self.b.update(self.feat(True,False),now=2.).strobe,0)
    def test_phase_count_resets_unknown_and_track(self):
        self.b.update(self.feat(True,True),now=1.)
        self.assertEqual(self.b._confirmed_bar_count,1)
        self.b.update(self.feat(True,None,False),now=1.1)
        self.assertEqual(self.b._confirmed_bar_count,0)
        self.b.update(self.feat(True,True),now=2.)
        self.b.on_track_changed(3.)
        self.assertEqual(self.b._confirmed_bar_count,0)

class BridgeTests(unittest.TestCase):
    def setUp(self):self.b=RhythmBridge();self.b.start()
    def tick(self,t,events=(),**kwargs):
        return self.b.step(AudioFeatures(timestamp=t,rms=.1,energy=.8,beat=True),t,events,**kwargs)
    def test_unknown_explicit_and_early_once(self):
        r=self.tick(.02,(RhythmEvent(.04,.02,True),))
        self.assertTrue(r.features.rhythm_observed)
        self.assertFalse(r.features.beat)
        r=self.tick(.04)
        self.assertTrue(r.features.beat)
        self.assertIsNone(r.features.downbeat)
        self.assertFalse(self.tick(.06).features.beat)
    def test_late_event_latches_stopped(self):
        r=self.tick(.1,(RhythmEvent(.02,.08,False),))
        self.assertFalse(r.source_valid)
        self.assertFalse(r.features.beat)
        self.assertFalse(self.tick(.12).features.beat)
    def test_blackout_invalidates_pending(self):
        self.tick(.02,(RhythmEvent(.06,.02,True),))
        self.assertFalse(self.tick(.04,allow=False).source_valid)
        self.assertFalse(self.tick(.06).features.beat)
        self.b.start()
        self.assertFalse(self.tick(.08).features.beat)
    def test_silence_veto(self):
        for i in range(1,51):
            t=i/50
            r=self.b.step(AudioFeatures(timestamp=t,rms=0.),t,
                 (RhythmEvent(t,t,True),) if i in (15,35) else ())
            self.assertFalse(r.features.beat)
            self.assertIsNone(r.features.downbeat)
    def test_gap_and_invalid(self):
        self.tick(.02)
        self.assertFalse(self.tick(.2).source_valid)
        self.b.start()
        self.assertFalse(self.tick(.22,(RhythmEvent(float("nan"),.22,True),)).source_valid)
    def test_non_boolean_allow_never_enables_bridge(self):
        r=self.tick(.02,(RhythmEvent(.02,.02,True),),allow="yes")
        self.assertFalse(r.source_valid)
        self.assertFalse(r.features.beat)
    def test_negative_audio_never_passes_bridge(self):
        r=self.b.step(AudioFeatures(timestamp=.02,rms=-1.,energy=.8),.02)
        self.assertFalse(r.source_valid)
        self.assertFalse(r.features.beat)
if __name__=="__main__":unittest.main(verbosity=2)
