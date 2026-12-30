# SPDX-License-Identifier: EUPL-1.2
import unittest,torch,torchaudio
from unittest.mock import patch
from beat_this.preprocessing import LogMelSpect
from JoLight.music_research.beatthis.streaming_audio import StreamingMel,ShiftedLocalMax
from beat_this.model.postprocessor import Postprocessor
class Tests(unittest.TestCase):
    def setUp(self):
        guard=patch("socket.socket",side_effect=AssertionError("network forbidden"))
        guard.start();self.addCleanup(guard.stop)
    def test_mel_reference_regular_and_irregular(self):
        for rate in (22050,44100,48000):
            for irregular in (False,True):
                with self.subTest(rate=rate,irregular=irregular):
                    x=torch.rand(rate*3,generator=torch.Generator().manual_seed(rate))-.5
                    ref=LogMelSpect()(torchaudio.functional.resample(x,rate,22050) if rate!=22050 else x)
                    s=StreamingMel(rate);actual=[];i=0
                    while i<len(x):
                        n=min(len(x)-i,rate//50 if not irregular else (i*17)%(rate//50)+1)
                        for idx,mel,avail in s.push(x[i:i+n]):
                            self.assertEqual(idx,len(actual))
                            self.assertGreaterEqual(avail,idx*.02+512/22050-1e-8)
                            actual.append(mel.flatten())
                        self.assertLess(len(s.raw),1000)
                        self.assertLess(len(s.pcm),1024)
                        i+=n
                    a=torch.stack(actual)
                    err=(a-ref[:len(a)]).abs().max().item()
                    self.assertGreaterEqual(len(a),148)
                    print("MEL",rate,irregular,len(a),err,flush=True)
                    self.assertLess(err,0.0002)
    def test_postprocessor_equivalence(self):
        x=torch.randn(700,generator=torch.Generator().manual_seed(7))
        y=torch.randn(700,generator=torch.Generator().manual_seed(8))
        b,d=Postprocessor(type="shifted_causal_local_max",fps=50)(x,y,shift=1)
        s=ShiftedLocalMax();bb=[];dd=[]
        for i in range(len(x)):
            q=s.step(i,float(x[i]),float(y[i]))
            if q:
                bb.append(q[0])
                if q[1]:dd.append(q[0])
        torch.testing.assert_close(torch.tensor(bb),torch.tensor(b))
        torch.testing.assert_close(torch.tensor(dd),torch.tensor(d))
    def test_zero_postprocessor_matches_current_model_shift(self):
        from JoLight.music_research.beatthis.zero_post import ZeroPost
        x=torch.randn(700,generator=torch.Generator().manual_seed(7))
        y=torch.randn(700,generator=torch.Generator().manual_seed(8))
        b,d=Postprocessor(type="shifted_causal_local_max",fps=50)(x,y,shift=3,sclm_lookahead_size=1)
        s=ZeroPost();bb=[];dd=[]
        for i in range(len(x)):
            q=s.step(i,float(x[i]),float(y[i]))
            if q:
                bb.append(q[0])
                if q[1]:dd.append(q[0])
        torch.testing.assert_close(torch.tensor(bb),torch.tensor(b))
        torch.testing.assert_close(torch.tensor(dd),torch.tensor(d))
    def test_invalid_resets(self):
        for bad in (torch.tensor([float("nan")]),torch.zeros(961),torch.zeros(5,dtype=torch.float64),torch.empty(0)):
            s=StreamingMel(48000);s.push(torch.zeros(960))
            with self.assertRaises(ValueError):s.push(bad)
            self.assertEqual(s.received,0)
            self.assertEqual(s.frames,0)
        p=ShiftedLocalMax();p.step(0,0,0)
        with self.assertRaises(ValueError):p.step(2,0,0)
        self.assertEqual(p.last,-1)
    def test_reset_matches_fresh(self):
        s=StreamingMel(44100)
        s.push(torch.ones(882))
        s.push(torch.ones(882))
        s.reset()
        fresh=StreamingMel(44100)
        for i in range(5):
            x=torch.rand(882,generator=torch.Generator().manual_seed(i))
            a=s.push(x);b=fresh.push(x)
            self.assertEqual(len(a),len(b))
            for u,v in zip(a,b):
                self.assertEqual(u[0],v[0])
                torch.testing.assert_close(u[1],v[1])
if __name__=="__main__":
    torch.set_num_threads(1)
    unittest.main(verbosity=2)
