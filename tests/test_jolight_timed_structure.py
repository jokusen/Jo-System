# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoLight.models import AudioFeatures
from JoLight.timed_structure import TimedMusicStructureTracker
from JoLight.timed_structure_benchmark import CASES, metrics, compare_case

def labels(case,dt=.02,gain=1.):
    knots,_,_=CASES[case];g=TimedMusicStructureTracker();out=[]
    for i in range(round(knots[-1][0]/dt)):
        t=i*dt
        j=next(k for k in range(len(knots)-1) if knots[k][0]<=t<knots[k+1][0])
        a,x=knots[j];b,y=knots[j+1];r=(x+(y-x)*(t-a)/(b-a))*gain
        out.append((t,g.update(AudioFeatures(timestamp=t,rms=r),t)[0]))
    return out

class TimedStructureTests(unittest.TestCase):
    def test_quick_return_at_three_rates_and_two_gains(self):
        for dt in (.02,.05,.1):
            for gain in (.4,1.):
                out=labels("quick_return",dt,gain)
                self.assertTrue(any(8<t<12 and v=="break" for t,v in out))
                self.assertTrue(any(12<t<14 and v=="drop" for t,v in out))
    def test_slow_return_long_pause_short_gap_do_not_false_drop(self):
        for case in ("slow_return","long_pause","short_gap","quiet_start"):
            out=labels(case)
            self.assertFalse(any(v=="drop" for _,v in out),case)
            if case in ("short_gap","quiet_start"):self.assertFalse(any(v=="break" for _,v in out),case)
    def test_invalid_freshness_and_gap_disarm(self):
        g=TimedMusicStructureTracker()
        for i in range(150):g.update(AudioFeatures(timestamp=i*.02,rms=.1),i*.02)
        self.assertEqual(g.state.label,"steady")
        for t,r,now in ((5,.1,5),(5.02,True,5.02),(5.04,.1,5.5),(6,float("nan"),6),
                        (7,.1,6.99),(8,-1,8),(9,2,9)):
            self.assertEqual(g.update(AudioFeatures(timestamp=t,rms=r),now),("unknown",0.))
        self.assertEqual(g.update(AudioFeatures(timestamp=10,rms=.1),10),("unknown",0.))
        self.assertEqual(g.update(AudioFeatures(timestamp=9.9,rms=.2),9.9),("unknown",0.))
    def test_quiet_break_must_not_return_without_rising(self):
        g=TimedMusicStructureTracker();out=[]
        for i in range(700):
            t=i*.02;r=.1 if t<8 else .025
            out.append((t,g.update(AudioFeatures(timestamp=t,rms=r),t)[0]))
        entered=next(i for i,(_,label) in enumerate(out) if label=="break")
        self.assertTrue(all(label=="break" for _,label in out[entered:]))
    def test_boundary_rate_does_not_reset_due_to_float_rounding(self):
        g=TimedMusicStructureTracker()
        labels=[g.update(AudioFeatures(timestamp=i*.2,rms=.1),i*.2)[0] for i in range(101)]
        self.assertTrue(all(label=="steady" for label in labels[11:]))
        self.assertEqual(g.update(AudioFeatures(timestamp=20.20001,rms=.1),20.20001),("unknown",0.))
        g=TimedMusicStructureTracker()
        labels=[g.update(AudioFeatures(timestamp=1_800_000_000+i*.2,rms=.1),1_800_000_000+i*.2)[0] for i in range(101)]
        self.assertTrue(all(label=="steady" for label in labels[11:]))
    def test_brief_quiet_rise_does_not_clear_break_after_falling_back(self):
        g=TimedMusicStructureTracker();out=[]
        for i in range(700):
            t=i*.02;r=.1 if t<8 else .04 if 11<=t<11.4 else .025
            out.append((t,g.update(AudioFeatures(timestamp=t,rms=r),t)[0]))
        entered=next(i for i,(_,label) in enumerate(out) if label=="break")
        self.assertTrue(all(label=="break" for _,label in out[entered:]))
    def test_explicit_annotation_only_opt_in(self):
        f=AudioFeatures(timestamp=0,rms=.1,section="drop")
        self.assertEqual(TimedMusicStructureTracker().update(f,0),("unknown",0.))
        g=TimedMusicStructureTracker(allow_explicit=True)
        self.assertEqual(g.update(f,0),("drop",1.))
        self.assertEqual(g.update(f,0),("unknown",0.))
        self.assertEqual(g.update(AudioFeatures(timestamp=.02,rms=.1),.02),("unknown",0.))
    def test_metrics_and_unobserved_interval(self):
        got=metrics([0.,1.,2.],["steady","break","drop"],[(1.,2.,"break"),(5.,6.,"drop")],[(0.,3.,"drop")])
        self.assertEqual(got["targets"][0]["coverage"],1.)
        self.assertIsNone(got["targets"][1]["coverage"])
        self.assertEqual(got["forbidden"][0]["count"],1)
        with self.assertRaises(ValueError):metrics([1.,0.],["steady","break"],[],[])
    def test_single_actual_synthetic_diagnostic_case(self):
        row=compare_case("quick_return",.4,2048)
        self.assertEqual(set(row["methods"]),{"legacy","previous","candidate"})
        self.assertIsNotNone(row["methods"]["candidate"]["targets"][1]["delay"])
        self.assertFalse(row["live_music_verified"])
        self.assertFalse(row["controls_affected"])

if __name__=="__main__":unittest.main()
