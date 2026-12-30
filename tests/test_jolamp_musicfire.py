# SPDX-License-Identifier: EUPL-1.2-or-later
import unittest, math, random
from JoLamp.hybrid.musicfire import MusicFire
from JoLight.models import AudioFeatures
from JoLamp.hybrid import artnet_frame
def f(t, **kw):
    d=dict(timestamp=t,energy=.55,rms=.1,bass=.6,mid=.4,high=.3,bpm=124,beat_confidence=.95);d.update(kw);return AudioFeatures(**d)
def step(m,t,**kw):
    return m.update(f(t,**kw),t,output_enabled=True,show_active=True,blackout=False)
def run(**kw):
    m=MusicFire();m.start(0)
    for i in range(1,151): c=step(m,i/25,**kw)
    return c
class Tests(unittest.TestCase):
    def test_idle(self):
        self.assertEqual(step(MusicFire(),1).dimmer,0)
    def test_silence(self):
        c=run(energy=0,rms=0,bass=1,mid=1,high=1,beat=True)
        self.assertLessEqual(c.dimmer,7);self.assertLess(c.intensity,65)
    def test_energy(self):
        self.assertGreater(run(energy=.9).intensity,run(energy=.2).intensity+40)
    def test_bass(self):
        self.assertGreater(run(bass=.9).speed,run(bass=.1).speed+10)
    def test_high(self):
        self.assertGreater(run(high=.9).intensity,run(high=.1).intensity)
    def test_tempo(self):
        self.assertGreater(run(bpm=175).speed,run(bpm=75).speed)
    def test_sections(self):
        self.assertGreater(run(section="drop",structure_confidence=1).intensity,run(section="break",structure_confidence=1).intensity+15)
    def test_beat_no_brightness_pulse(self):
        a,b=MusicFire(),MusicFire();a.start(0);b.start(0)
        for i in range(1,80):
            x=step(a,i/25,beat=i%12==0);y=step(b,i/25,beat=False)
            self.assertEqual(x.dimmer,y.dimmer)
        self.assertGreater(a.intensity,b.intensity)
    def test_duplicate_beat(self):
        m=MusicFire();m.start(0);step(m,.04,beat=True);p=m.pulse
        m.update(f(.04,beat=True),.08,output_enabled=True,show_active=True,blackout=False)
        self.assertLess(m.pulse,p)
    def test_gate_latches(self):
        for gates in [(True,True,True),(False,True,False),(True,False,False)]:
            m=MusicFire();m.start(0);step(m,.04)
            c=m.update(f(.08),.08,output_enabled=gates[0],show_active=gates[1],blackout=gates[2])
            self.assertEqual(c.dimmer,0);self.assertEqual(c.mode,64)
            self.assertEqual(step(m,.12).dimmer,0)
    def test_stale(self):
        m=MusicFire();m.start(0);step(m,.04)
        self.assertEqual(m.update(f(.04),.7,output_enabled=True,show_active=True,blackout=False).dimmer,0)
        self.assertFalse(m.armed)
    def test_bad_values(self):
        for k,v in [("timestamp",-1),("timestamp",math.nan),("bass",math.inf),("rms",-1),("bpm",math.nan)]:
            m=MusicFire();m.start(0)
            d=f(.04);setattr(d,k,v)
            self.assertEqual(m.update(d,.04,output_enabled=True,show_active=True,blackout=False).dimmer,0)
            self.assertFalse(m.armed)
    def test_fresh_restart(self):
        m=MusicFire();m.start(1)
        self.assertEqual(step(m,1).dimmer,0)
        m.start(2);self.assertEqual(step(m,2.04).mode,128)
    def test_master_zero(self):
        m=MusicFire();m.start(0)
        for i in range(1,50):step(m,i/25)
        c=m.update(f(2),2,output_enabled=True,show_active=True,blackout=False,master=0)
        self.assertEqual(c.dimmer,0)
    def test_frames(self):
        rng=random.Random(137);m=MusicFire();m.start(0)
        count=0
        for i in range(1,5001):
            c=step(m,i/25,energy=rng.random(),bass=rng.random(),mid=rng.random(),high=rng.random(),beat=i%12==0)
            d=MusicFire.encode(c,artnet_frame)
            if d is None:continue
            count+=1
            self.assertEqual(len(d),179);self.assertEqual(d[1],128);self.assertLessEqual(d[0],28);self.assertEqual(sum(d[11:]),0)
            self.assertIn(d[6],range(8,13));self.assertEqual(d[9],11)
            p=artnet_frame.artdmx(d,universe=11)
            self.assertEqual(p[14:16],b"\x0b\x00")
        self.assertGreater(count,4990)
    def test_presets(self):
        for p,pal in [(8,35),(9,36),(10,36),(11,11),(12,6)]:
            m=MusicFire(p);m.start(0);c=step(m,.04);self.assertEqual((c.preset,c.palette),(p,pal))
        with self.assertRaises(ValueError):MusicFire(7)
if __name__=="__main__":unittest.main()
