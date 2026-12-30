import unittest
import numpy as np
from JoLight.music_research.acoustic_context.musical_context import AcousticContext
from JoLight.music_research.acoustic_context.motif_context import MotifContext
from JoLight.music_research.acoustic_context.texture_context import TextureContext
from JoLight.music_research.acoustic_context.arrangement import ArrangementContext, Gate, Evidence


class InputContract(unittest.TestCase):
    def test_malformed_pcm_and_clock_clear_history(self):
        for cls in (AcousticContext, MotifContext, TextureContext, ArrangementContext):
            for bad, stamp in ((["not pcm"], 0.62), (np.ones(320), None),
                               (np.ones(320), [0.62]), (np.ones(320)*1e300, 0.62),
                               (np.ones(320)*1j, 0.62), (np.ones(320), True)):
                with self.subTest(cls=cls, bad=type(bad), stamp=stamp):
                    ctx=cls(16000)
                    for i in range(30):
                        ctx.update(np.sin(np.arange(320)*.1)*.1, (i+1)*.02)
                    self.assertTrue(ctx.count)
                    self.assertFalse(ctx.update(bad, stamp))
                    self.assertEqual(ctx.count, 0)
                    self.assertFalse(ctx.prototypes)

    def test_invalid_rate(self):
        for cls in (AcousticContext, TextureContext, ArrangementContext):
            for rate in (16000.0, False, None, 100):
                with self.subTest(cls=cls,rate=rate):
                    with self.assertRaises(ValueError):
                        cls(rate)

    def test_invalid_gate_evidence_does_not_confirm(self):
        high=(.5,.4,.5,.5,.8,.8)
        for bad in (Evidence(float("nan"),high), Evidence(1.25, (float("inf"),)*6),
                    Evidence(1.25, (1.,)), Evidence(1.25, (-1.,)*6), Evidence(None,high)):
            g=Gate(1.15)
            self.assertIsNone(g.step(Evidence(1.,high)))
            self.assertIsNone(g.step(bad))
            self.assertIsNone(g.step(Evidence(1.5,high)))
            self.assertEqual(g.step(Evidence(1.75,high)),1.75)

    def test_invalid_gate_threshold(self):
        for val in (0,-1,float("nan"),float("inf"),True,None):
            with self.assertRaises(ValueError):
                Gate(val)

    def test_texture_observation_remains_finite_and_causal(self):
        def replay(blocks):
            ctx=TextureContext(16000)
            out=[]
            for i in range(blocks):
                freq=440 if i<250 else 660
                x=.1*np.sin(2*np.pi*freq*(np.arange(320)+320*i)/16000)
                out.extend(ctx.update(x,(i+1)*.02))
                self.assertLessEqual(len(ctx.frames),16)
                self.assertLessEqual(len(ctx.env),200)
            return out
        full=replay(600)
        self.assertTrue(full)
        self.assertTrue(all(np.isfinite(e.scores).all() and np.isfinite(e.strength) for e in full))
        self.assertEqual(replay(450),[e for e in full if e.time<=9.])
