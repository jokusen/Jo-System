# SPDX-License-Identifier: EUPL-1.2-or-later
import unittest, random
from JoLamp.hybrid.group_fire import Group,Lamp
from test_jolamp_musicfire import f
from dataclasses import replace
A=Lamp("virtual-A",101,1,0.,True)
B=Lamp("virtual-B",101,180,.5,True)
C=Lamp("virtual-C",102,334,1.,True)
def make(style="organic",lamps=(A,B,C)):return Group(lamps,reserved_universes=(101,102),style=style)
def frames(g,t):
    return g.update(f(t),t,output_enabled=True,show_active=True,blackout=False)
def filled(g):
    g.start(0)
    for i in range(1,51):d=frames(g,i/25)
    return d
def parts(d):return d[101][:179],d[101][179:358],d[102][333:512]
class Tests(unittest.TestCase):
    def test_patch(self):
        for bad in (replace(B,address=179),replace(B,identity=A.identity),replace(B,universe=10),replace(B,address=335),replace(B,verified_v02=False),replace(B,position=float("nan"))):
            with self.assertRaises(ValueError):make(lamps=(A,bad))
    def test_sync(self):
        p=parts(filled(make("sync")));self.assertEqual(p[0],p[1]);self.assertEqual(p[1],p[2])
    def test_organic(self):
        p=parts(filled(make()));self.assertNotEqual(p[0],p[1])
        self.assertEqual(p[0][0:8],p[1][0:8]);self.assertEqual(p[0][9:11],p[1][9:11])
    def test_wave(self):
        p=parts(filled(make("wave")));self.assertNotEqual(p[0][11],p[1][11]);self.assertEqual(p[0][0],p[1][0])
    def test_reproducible(self):
        self.assertEqual(filled(make()),filled(make()))
    def test_initial_ramp(self):
        g=make();g.start(0);self.assertEqual(frames(g,.001),{})
    def test_dark_latched(self):
        g=make();filled(g)
        d=g.update(f(2.04),2.04,output_enabled=True,show_active=True,blackout=True)
        for p in parts(d):self.assertEqual(p[:2],bytes((0,64)))
        for p in parts(frames(g,2.08)):self.assertEqual(p[0],0)
    def test_output_off(self):
        g=make();filled(g)
        d=g.update(f(2.04),2.04,output_enabled=False,show_active=True,blackout=False)
        self.assertFalse(g.control.armed);self.assertTrue(all(p[0]==0 for p in parts(d)))
    def test_stale(self):
        g=make();filled(g)
        d=g.update(f(2),3.,output_enabled=True,show_active=True,blackout=False)
        self.assertTrue(all(p[0]==0 for p in parts(d)))
    def test_master_zero(self):
        g=make();filled(g)
        d=g.update(f(2.04),2.04,output_enabled=True,show_active=True,blackout=False,master=0)
        self.assertTrue(all(p[0]==0 for p in parts(d)))
    def test_unoccupied_slots(self):
        d=filled(make());self.assertEqual(d[101][358:],bytes(154));self.assertEqual(d[102][:333],bytes(333))
    def test_ten_lamps(self):
        ls=tuple(Lamp("virtual-"+str(i),200+i//2,1+(i%2)*179,i/9,True) for i in range(10))
        g=Group(ls,reserved_universes=range(200,205),style="wave")
        g.start(0);count=0
        for i in range(1,1001):
            d=frames(g,i/25)
            if not d:continue
            for l in ls:
                p=d[l.universe][l.address-1:l.address-1+179]
                self.assertEqual(len(p),179);self.assertGreater(p[0],0);self.assertLessEqual(p[0],28);self.assertEqual(p[1],160);self.assertEqual(p[14],0xa2)
                count+=1
        self.assertGreater(count,9900);print("virtual fixture frames:",count)
if __name__=="__main__":unittest.main()
