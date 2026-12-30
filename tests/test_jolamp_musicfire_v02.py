# SPDX-License-Identifier: EUPL-1.2-or-later
import unittest, random
from JoLamp.hybrid.musicfire_v02 import MusicFireV02,encode_extended,FireParameters
from JoLamp.hybrid.musicfire import FireCommand
from test_jolamp_musicfire import f
from JoLamp.hybrid import artnet_frame

def step(m,t,**kw):
    return m.update_extended(f(t,**kw),t,output_enabled=True,show_active=True,blackout=False)
def run(**kw):
    m=MusicFireV02();m.start(0)
    for i in range(1,151):c,p=step(m,i/25,**kw)
    return c,p
class Tests(unittest.TestCase):
    def test_negotiation(self):
        with self.assertRaises(ValueError):encode_extended(FireCommand(),FireParameters(1,2,3))
    def test_dark(self):
        m=MusicFireV02();m.start(0);step(m,.04)
        c,p=m.update_extended(f(.08),.08,output_enabled=True,show_active=True,blackout=True)
        d=encode_extended(c,p,protocol_verified=True)
        self.assertEqual(d[0],0);self.assertEqual(d[1],64);self.assertEqual(sum(d[11:]),0)
        self.assertFalse(m.armed)
    def test_ramp(self):
        m=MusicFireV02();m.start(0)
        c,p=step(m,.001)
        self.assertEqual(c.dimmer,0);self.assertIsNone(encode_extended(c,p,protocol_verified=True))
        c,p=step(m,.5)
        self.assertGreater(c.dimmer,0)
    def test_master_zero(self):
        m=MusicFireV02();m.start(0)
        c,p=m.update_extended(f(.04),.04,output_enabled=True,show_active=True,blackout=False,master=0)
        self.assertEqual(c.dimmer,0)
        self.assertFalse(m.armed)
        self.assertEqual(encode_extended(c,p,protocol_verified=True)[1],64)
    def test_rounded_zero_after_positive(self):
        m=MusicFireV02();m.start(0)
        for i in range(1,51):c,p=step(m,i/25)
        self.assertGreater(c.dimmer,0)
        c,p=m.update_extended(f(2.04),2.04,output_enabled=True,show_active=True,blackout=False,master=.00001)
        self.assertFalse(m.armed)
        self.assertEqual(encode_extended(c,p,protocol_verified=True)[0:2],bytes((0,64)))
    def test_height(self):
        self.assertGreater(run(bass=.9)[1].height,run(bass=.1)[1].height+10)
    def test_wind(self):
        self.assertGreater(run(mid=.9)[1].wind,run(mid=.1)[1].wind+20)
    def test_spread(self):
        self.assertGreater(run(energy=.9)[1].spread,run(energy=.1)[1].spread+30)
    def test_beat(self):
        m=MusicFireV02();m.start(0)
        n=MusicFireV02();n.start(0)
        for i in range(1,100):
            c,p=step(m,i/25,beat=i%12==0);d,q=step(n,i/25,beat=False)
            self.assertEqual(c.dimmer,d.dimmer)
        self.assertGreater(p.height,q.height)
    def test_frames(self):
        rng=random.Random(137);m=MusicFireV02();m.start(0);count=0
        for i in range(1,5001):
            c,p=step(m,i/25,energy=rng.random(),bass=rng.random(),mid=rng.random(),high=rng.random(),beat=i%12==0)
            d=encode_extended(c,p,protocol_verified=True)
            if d is None:continue
            count+=1
            self.assertEqual(len(d),179);self.assertEqual(d[1],160);self.assertEqual(d[14],0xa2);self.assertEqual(tuple(d[11:14]),(p.height,p.wind,p.spread))
            self.assertLessEqual(d[0],28);self.assertEqual(sum(d[15:]),0)
            self.assertEqual(artnet_frame.artdmx(d,universe=11)[14:16],b"\x0b\x00")
        self.assertGreater(count,4990)
if __name__=="__main__":unittest.main()
