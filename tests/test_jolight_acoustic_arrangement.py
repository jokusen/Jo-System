import unittest
import numpy as np
from JoLight.music_research.acoustic_context.arrangement import ArrangementContext,Gate,Evidence
class Tests(unittest.TestCase):
    def replay(self,x,offset=0):
        c=ArrangementContext(16000);g=Gate(1.15);out=[];events=[]
        for i in range(0,len(x)-319,320):
            for e in c.update(x[i:i+320],offset+(i+320)/16000):
                out.append(e)
                if (t:=g.step(e)) is not None:events.append(t)
            assert len(c.env)<=300 and len(c.frames)<=24 and len(c.buf)<=c.n
        return out,events
    def test_constant_tone_gain(self):
        sr=16000;t=np.arange(sr*20)/sr
        x=.1*np.sin(2*np.pi*440*t);x[10*sr:]*=.5
        _,ev=self.replay(x);self.assertEqual(ev,[])
    def test_prefix_independent_of_future(self):
        sr=16000;t=np.arange(sr*20)/sr
        x=.1*np.sin(2*np.pi*440*t);x[10*sr:]=.1*np.sin(2*np.pi*660*t[10*sr:])
        a,ev=self.replay(x);b,bv=self.replay(x[:12*sr])
        self.assertEqual([e for e in a if e.time<=12],b)
        self.assertEqual([e for e in ev if e<=12],bv)
    def test_reset_after_invalid_block(self):
        c=ArrangementContext(16000)
        for i in range(350):c.update(np.sin(np.arange(320)*.1)*.1,(i+1)*.02)
        self.assertTrue(c.frames)
        self.assertEqual(c.update(np.full(320,np.nan),7.02),())
        self.assertFalse(c.frames);self.assertFalse(c.env)
    def test_clock_gap(self):
        c=ArrangementContext(16000)
        for i in range(350):c.update(np.sin(np.arange(320)*.1)*.1,(i+1)*.02)
        self.assertEqual(c.update(np.ones(320)*.1,10.),())
        self.assertEqual(len(c.env),1);self.assertFalse(c.frames)
    def test_gate_requires_confirmation_and_rearm(self):
        g=Gate(1.15);high=(.5,.4,.5,.5,.8,.8);low=(0.,)*6
        self.assertIsNone(g.step(Evidence(1.,high)))
        self.assertEqual(g.step(Evidence(1.25,high)),1.25)
        self.assertIsNone(g.step(Evidence(1.5,high)))
        for i in range(2,18):self.assertIsNone(g.step(Evidence(1.25+i*.25,low)))
        self.assertIsNone(g.step(Evidence(5.75,high)))
        self.assertEqual(g.step(Evidence(6.,high)),6.)
if __name__=="__main__":unittest.main(verbosity=2)
