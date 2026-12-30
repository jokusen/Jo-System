# SPDX-License-Identifier: EUPL-1.2
import unittest,torch
from unittest.mock import patch
from JoLight.music_research.beatthis.advisory import RhythmAdvisory
class Clock:
    def __init__(self):self.t=10.
    def __call__(self):return self.t
class Fake:
    def __init__(self,model):self.reset()
    def reset(self):self.pos=0;self.fail=False;self.nan=False;self.delay=None
    def step(self,x):
        if self.fail:raise RuntimeError("model error")
        if self.delay:self.delay.t+=.2
        v=3. if self.pos%10==1 else 0.
        if self.nan:v=float("nan")
        self.pos+=1
        return {"beat":torch.tensor([[v]]),"downbeat":torch.tensor([[v]])}
class Tests(unittest.TestCase):
    def setUp(self):
        self.clock=Clock()
        with patch("JoLight.music_research.beatthis.advisory.IncrementalBeatThis",Fake):
            self.a=RhythmAdvisory(None,22050,self.clock)
        self.origin=self.clock.t
        self.assertTrue(self.a.start(self.origin))
    def push(self):
        i=self.a.next_sample
        self.clock.t=self.a.origin+(i+441)/22050
        return self.a.push(i,torch.ones(441))
    def test_event_clock_and_generation(self):
        events=[]
        for _ in range(8):events.extend(self.push())
        self.assertGreater(len(events),0)
        e=events[0]
        self.assertEqual(e.generation,1)
        self.assertGreaterEqual(e.available_time,e.event_time)
        self.assertLessEqual(e.available_time-e.event_time,.1)
        self.a.stop();self.assertEqual(self.a.push(0,torch.ones(441)),())
        self.assertTrue(self.a.start(self.clock.t))
        self.assertEqual(self.a.generation,2)
        self.assertEqual(self.a.next_sample,0)
        self.assertEqual(self.a.model.pos,0)
    def test_gap_and_replay_latch(self):
        self.push()
        self.assertEqual(self.a.push(0,torch.ones(441)),())
        self.assertFalse(self.a.active)
        self.assertEqual(self.a.reason,"SAMPLE_GAP_OR_REPLAY")
        self.assertEqual(self.a.push(441,torch.ones(441)),())
    def test_stale_pcm_and_future_pcm(self):
        self.clock.t=self.origin+.3
        self.assertEqual(self.a.push(0,torch.ones(441)),())
        self.assertFalse(self.a.active)
        self.assertTrue(self.a.start(self.clock.t))
        self.assertEqual(self.a.push(0,torch.ones(441)),())
        self.assertFalse(self.a.active)
    def test_invalid_pcm(self):
        self.clock.t=self.origin+.02
        self.assertEqual(self.a.push(0,torch.full((441,),float("nan"))),())
        self.assertFalse(self.a.active)
        self.assertEqual(self.a.mel.frames,0)
    def test_model_exception(self):
        self.push()
        self.a.model.fail=True
        self.assertEqual(self.push(),())
        self.assertFalse(self.a.active)
    def test_nonfinite_model_result(self):
        self.push()
        self.a.model.nan=True
        self.assertEqual(self.push(),())
        self.assertFalse(self.a.active)
    def test_processing_deadline(self):
        self.push()
        self.a.model.delay=self.clock
        self.assertEqual(self.push(),())
        self.assertFalse(self.a.active)
        self.assertEqual(self.a.reason,"CLOCK_OR_STALE_INFERENCE")
if __name__=="__main__":
    torch.set_num_threads(1)
    unittest.main(verbosity=2)
