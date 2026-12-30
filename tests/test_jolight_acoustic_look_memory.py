import unittest
from JoLight.music_research.acoustic_context.look_memory import PaletteMemory
from JoLight.music_research.acoustic_context.motif_context import Motif

class Tests(unittest.TestCase):
    def make(self,change=None):
        m=PaletteMemory();self.assertTrue(m.start(0.,"Party",4))
        for i in range(1,1001):
            t=i*.02
            p=0 if change is not None and t<change else 1
            self.assertTrue(m.observe(t,"Party",p,allow=True))
        return m
    def match(self,m,**kw):
        return m.suggest(Motif(20.,2.,.98),now=20.,allow=kw.get("allow",True),generation=kw.get("generation",m.generation))
    def test_stable_prior_palette(self):
        m=self.make(9.)
        self.assertEqual(self.match(m).palette,0)
        self.assertEqual(m.history[-1][1],1)
    def test_unstable_reference(self):
        self.assertIsNone(self.match(self.make(4.)))
    def test_blackout_release_no_resume(self):
        m=self.make()
        self.assertIsNone(self.match(m,allow=False))
        self.assertFalse(m.active)
        self.assertFalse(m.observe(20.02,"Party",1,allow=True))
        self.assertIsNone(self.match(m))
    def test_generation(self):
        m=self.make();old=m.generation;m.start(20.,"Party",4)
        self.assertTrue(m.observe(20.02,"Party",2,allow=True))
        self.assertIsNone(m.suggest(Motif(20.02,2.,.99),now=20.02,allow=True,generation=old))
        self.assertFalse(m.history[0][0]<20.)
    def test_invalid_or_stale(self):
        m=self.make()
        for e in (Motif(20.,2.,.9),Motif(20.,19.,.99),Motif(19.,2.,.99),Motif(float("nan"),2.,.99)):
            self.assertIsNone(m.suggest(e,now=20.,allow=True,generation=m.generation))
    def test_mode_change_invalidates(self):
        m=self.make()
        self.assertFalse(m.observe(20.02,"Dinner",0,allow=True))
        self.assertFalse(m.active)
    def test_gap_invalidates(self):
        m=self.make()
        self.assertFalse(m.observe(20.2,"Party",0,allow=True))
        self.assertFalse(m.active)
    def test_bounded_history(self):
        m=PaletteMemory();m.start(0.,"Party",4)
        for i in range(1,18001):
            self.assertTrue(m.observe(i*.02,"Party",i%4,allow=True))
            self.assertLessEqual(len(m.history),600)
        self.assertIsNone(m.suggest(Motif(360.,2.,.99),now=360.,allow=True,generation=m.generation))

    def test_bad_types_fail_closed(self):
        for bad in (None,"bad",True,10**500):
            m=PaletteMemory()
            self.assertFalse(m.start(bad,"Party",4))
            m=self.make()
            self.assertFalse(m.observe(bad,"Party",1,allow=True))
            self.assertFalse(m.active)
        m=self.make()
        self.assertIsNone(self.match(m,generation=True))

if __name__=="__main__":unittest.main(verbosity=2)
