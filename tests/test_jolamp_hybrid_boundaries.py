# SPDX-License-Identifier: EUPL-1.2
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace

from JoLamp.hybrid import artnet_frame
from JoLamp.hybrid.musicfire import MusicFire
from JoLamp.hybrid.musicfire_v02 import MusicFireV02, encode_extended
from JoLight.models import AudioFeatures

ACTIVE = dict(output_enabled=True, show_active=True, blackout=False)

def sample(t=0.1):
    return AudioFeatures(timestamp=t, rms=0.1, energy=0.5, bass=0.6,
                         mid=0.4, high=0.3, bpm=120, beat=True)

class HybridBoundaries(unittest.TestCase):
    def test_explicit_gate_values_only(self):
        for cls in (MusicFire, MusicFireV02):
            for bad in (dict(output_enabled=1), dict(show_active="yes"), dict(blackout=None)):
                m=cls(); m.start(0)
                c=m.update(sample(),0.1,**(ACTIVE|bad))
                self.assertEqual((c.mode,c.dimmer),(64,0))
                self.assertFalse(m.armed)

    def test_malformed_audio_fails_dark(self):
        for bad in ({"beat": None}, {"section": []}, {"beat": "false"}):
            f=sample()
            for k,v in bad.items():setattr(f,k,v)
            m=MusicFire();m.start(0)
            c=m.update(f,0.1,**ACTIVE)
            self.assertEqual((c.mode,c.dimmer),(64,0))
            self.assertFalse(m.armed)
        m=MusicFire();m.start(0)
        f=SimpleNamespace(timestamp=.1,rms=.1,energy=.5,bass=.6,mid=.4,high=.3,bpm=120,
                          beat_confidence=.7,structure_confidence=.6)
        c=m.update(f,.1,**ACTIVE)
        self.assertEqual((c.mode,c.dimmer),(64,0))
        self.assertFalse(m.armed)

    def test_zero_master_before_positive_locks_instead_of_waiting(self):
        for master in (0,0.0,"0",False):
            m=MusicFireV02();m.start(0)
            c,p=m.update_extended(sample(),.1,master=master,**ACTIVE)
            self.assertEqual(encode_extended(c,p,protocol_verified=True)[:2],b'\x00\x40')
            self.assertFalse(m.armed)

    def test_non_numeric_protocol_addresses_rejected(self):
        for fields in ({"universe":True},{"universe":1,"address":True},{"universe":1,"sequence":True}):
            with self.assertRaises(ValueError):
                artnet_frame.artdmx(artnet_frame.frame(),**fields)
        with self.assertRaises(ValueError):
            artnet_frame.pixel_channels(True,0)

    def test_v01_ramp_never_encodes_accidental_dark(self):
        m=MusicFire();m.start(0)
        c=m.update(sample(.001),.001,**ACTIVE)
        self.assertEqual((c.mode,c.dimmer),(128,0))
        self.assertIsNone(m.encode(c,artnet_frame))
        for i in range(1,51):
            t=i/25
            c=m.update(sample(t),t,**ACTIVE)
        self.assertGreater(m.encode(c,artnet_frame)[0],0)
        c=m.update(sample(2.04),2.04,master=.00001,**ACTIVE)
        self.assertEqual(m.encode(c,artnet_frame)[:2],b'\x00\x40')
        self.assertFalse(m.armed)

    def test_extended_filter_cadence(self):
        def run(rate):
            m=MusicFireV02();m.start(0)
            for i in range(1,rate*10+1):
                t=i/rate
                f=AudioFeatures(timestamp=t,rms=.2,energy=1,bass=1,mid=1,
                                high=1,bpm=120,beat=False)
                c,p=m.update_extended(f,t,**ACTIVE)
            return p
        slow,fast=run(25),run(375)
        for k in ("height","wind","spread"):
            self.assertLessEqual(abs(getattr(slow,k)-getattr(fast,k)),2,k)

    def test_native_contract_exhaustive(self):
        compiler=shutil.which("g++")
        if compiler is None:
            self.skipTest("C++17 host compiler not installed")
        source=pathlib.Path(__file__).resolve().parents[1]/"JoLamp/hybrid/test_v02.cpp"
        with tempfile.TemporaryDirectory() as d:
            binary=pathlib.Path(d)/"contract"
            subprocess.run([compiler,"-std=c++17","-Wall","-Wextra","-Werror","-pedantic",
                            str(source),"-o",str(binary)],check=True,timeout=60)
            result=subprocess.run([str(binary)],check=True,timeout=20,capture_output=True,text=True)
            self.assertIn("65792 exhaustive cases",result.stdout)
