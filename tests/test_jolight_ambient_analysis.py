from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from JoLight.ambient_analysis import (HueLight, analyze_ambient_influence,
    should_retry_probe, assess_ambient_separability, AmbientScenarioPlanner, load_frame)

def light(name,reachable=True,color=False):
    return HueLight(name,name,reachable,supports_color=color)

def off():
    return np.full((40,60,3),20,dtype=np.uint8)

def footprint(side,light):
    a=off();b=a.copy()
    if side=="left": b[8:30,2:15]=80
    else: b[8:30,45:58]=80
    return analyze_ambient_influence(a,b,light,5)

class AmbientTests(unittest.TestCase):
    def test_diffuse_light_is_not_discarded(self):
        a=off();b=a.copy();b[:]=70
        r=analyze_ambient_influence(a,b,light("diffuse"),5)
        self.assertTrue(r.visible)
        self.assertAlmostEqual(r.coverage,1)
        self.assertAlmostEqual(r.centroid_x,.5)

    def test_no_change_and_retry(self):
        a=off();r=analyze_ambient_influence(a,a,light("quiet"),5)
        self.assertFalse(r.visible);self.assertEqual(r.signal,0)
        self.assertTrue(should_retry_probe(r))
        self.assertIsNone(r.suggested_roi)

    def test_saturation_recommends_lower_virtual_level(self):
        a=off();b=a.copy();b[5:35,5:55]=255
        r=analyze_ambient_influence(a,b,light("bright"),8)
        self.assertEqual(r.recommended_percent,3)
        self.assertGreater(r.changed_overexposed_fraction,.22)

    def test_reject_invalid_dtype_and_shape_and_percentage(self):
        a=off()
        for bad in (a.astype(float),a.astype(np.int16),a[:0],a[...,0],a[:,:-1]):
            with self.assertRaises(ValueError):analyze_ambient_influence(a,bad,light("bad"),5)
        for pct in (True,0,16,3.5):
            with self.assertRaises(ValueError):analyze_ambient_influence(a,a,light("bad"),pct)

    def test_left_right_groups_correspond_to_visible_reachable_lights(self):
        left=light("left",color=True);right=light("right");unmapped=light("unmapped")
        p=AmbientScenarioPlanner([left,right,unmapped],[footprint("left",left),footprint("right",right)])
        self.assertTrue(p.separability.separable)
        scenes={s.name:s.states for s in p.scenes}
        self.assertGreater(scenes["Bildhälfte links"]["left"]["percent"],0)
        self.assertEqual(scenes["Bildhälfte rechts"]["unmapped"]["percent"],0)
        self.assertEqual(scenes["Rot niedrig"]["right"]["percent"],0)

    def test_unreachable_measurement_does_not_create_spatial_group(self):
        left=light("left");right=light("right",False)
        p=AmbientScenarioPlanner([left,right],[footprint("left",left),footprint("right",right)])
        self.assertFalse(p.separability.separable)
        self.assertNotIn("Bildhälfte links",[s.name for s in p.scenes])

    def test_duplicates_and_nonfinite_centroids(self):
        left=light("left");r=footprint("left",left)
        with self.assertRaises(ValueError):AmbientScenarioPlanner([left,left],[r])
        with self.assertRaises(ValueError):assess_ambient_separability([r,r])
        with self.assertRaises(ValueError):assess_ambient_separability([replace(r,centroid_x=float("nan"))])

    def test_nan_and_overstated_npy_header(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"frame.npy";np.save(p,off())
            np.testing.assert_array_equal(load_frame(p),off())
            np.save(p,off().astype(float))
            with self.assertRaises(ValueError):load_frame(p)
            with p.open("wb") as stream:
                np.lib.format.write_array_header_1_0(stream,{"descr":"|u1","fortran_order":False,"shape":(9000000,9000000,3)})
            with self.assertRaises(ValueError):load_frame(p)

    def test_cli_no_image_data(self):
        with tempfile.TemporaryDirectory() as d:
            a=Path(d)/"a.npy";b=Path(d)/"b.npy";np.save(a,off()); np.save(b,off()+60)
            proc=subprocess.run([sys.executable,"-B","-m","JoLight.ambient_analysis",str(a),str(b),"--percent","5"],
                                capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            report=json.loads(proc.stdout)
            self.assertTrue(report["influence"]["visible"])
            self.assertFalse(report["physical_measurement_verified"])
            self.assertFalse(report["hardware_control"])
            self.assertNotIn(str(a),proc.stdout)
