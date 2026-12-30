# SPDX-License-Identifier: EUPL-1.2
"""Verify the exact recovered V1.13–V1.17 development sequence."""
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_jolamp_mechanical_fit import mesh, topology, bounds

ROOT=Path(__file__).resolve().parents[1]/"JoLamp/cad"
MANIFEST=json.loads((ROOT/"CYLINDER_HISTORY_SOURCES.json").read_text())
PINS={row["path"]:row for row in MANIFEST["sources"]}

class CylinderHistoryTests(unittest.TestCase):
    def test_exact_original_file_manifest(self):
        self.assertEqual(len(PINS),30)
        self.assertFalse(MANIFEST["production_release"])
        for name,row in PINS.items():
            b=(ROOT/name).read_bytes()
            with self.subTest(path=name):
                self.assertEqual(len(b),row["bytes"])
                self.assertEqual(hashlib.sha256(b).hexdigest(),row["sha256"])
                self.assertEqual(row["license"],"CERN-OHL-S-2.0")

    def test_each_of_six_original_generators_reproduces_its_outputs(self):
        cases=[
            ("v1.13","make_tube.py",("ledzylinder.scad","ledzylinder.stl","geometry.json")),
            ("v1.14","make_system.py",tuple(f"{n}.{ext}" for n in
                ("passprobe","zylinder_133_nut10p6_ENTWURF","zylinder_133_nut12p6_ENTWURF")
                for ext in ("json","scad","stl"))),
            ("v1.14/segment","make_segment.py",("nutprobe.scad","nutprobe.stl","geometry.json")),
            ("v1.15","make_coupon.py",("kabelprobe.scad","kabelprobe.stl","geometry.json")),
            ("v1.16","make_coupon.py",("loettaschenprobe.scad","loettaschenprobe.stl","geometry.json")),
            ("v1.17","make_tube.py",("ledzylinder.scad","ledzylinder.stl","geometry.json")),
        ]
        for ver,generator,outputs in cases:
            with self.subTest(version=ver),tempfile.TemporaryDirectory() as work:
                subprocess.run([sys.executable,"-B",str(ROOT/ver/generator)],cwd=work,
                               check=True,capture_output=True,timeout=40)
                self.assertEqual({p.name for p in Path(work).iterdir()},set(outputs))
                for name in outputs:
                    self.assertEqual(hashlib.sha256((Path(work)/name).read_bytes()).hexdigest(),
                                     PINS[ver+"/"+name]["sha256"])

    def test_all_eight_meshes_closed_and_have_expected_height_and_volume(self):
        cases=[
            ("v1.13/ledzylinder.stl",2260,128,38516.42867239886),
            ("v1.14/passprobe.stl",7776,25,8894.059908243167),
            ("v1.14/segment/nutprobe.stl",676,10,1037.3702284698152),
            ("v1.14/zylinder_133_nut10p6_ENTWURF.stl",7776,133,52789.901050675464),
            ("v1.14/zylinder_133_nut12p6_ENTWURF.stl",7776,133,56503.116570408805),
            ("v1.15/kabelprobe.stl",404,24,666.4875118051972),
            ("v1.16/loettaschenprobe.stl",1332,24,602.0240051104436),
            ("v1.17/ledzylinder.stl",22728,133,51821.861210047966),
        ]
        self.assertEqual({path for path,_,_,_ in cases},{x for x in PINS if x.endswith(".stl")})
        for path,triangles,height,expected_volume in cases:
            with self.subTest(path=path):
                faces=mesh(ROOT/path);vertices,groups,volume=topology(faces)
                self.assertEqual(len(faces),triangles);self.assertEqual(len(groups),1)
                self.assertTrue(all(math.isfinite(x) for v in vertices for x in v))
                for a,b,c in faces:
                    u=tuple(b[i]-a[i] for i in range(3));v=tuple(c[i]-a[i] for i in range(3))
                    cross=tuple(u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3))
                    self.assertGreater(sum(x*x for x in cross),0)
                zmin,zmax=bounds(vertices)[2]
                self.assertAlmostEqual(zmin,0,places=4)
                self.assertAlmostEqual(zmax,height,places=4)
                self.assertAlmostEqual(volume,expected_volume,delta=.01)

    def test_distinct_predecessors_remain_explicitly_non_final(self):
        early=json.loads((ROOT/"v1.13/geometry.json").read_text())
        self.assertEqual(early["height_mm"],128)
        self.assertIn("pending physical",early["status"])
        for name,width in (("zylinder_133_nut10p6_ENTWURF",10.6),
                           ("zylinder_133_nut12p6_ENTWURF",12.6)):
            data=json.loads((ROOT/"v1.14"/(name+".json")).read_text())
            self.assertEqual(data["floor_widths_mm"],[width]*6)
            self.assertIn("not yet implemented",data["cable_openings"])
            self.assertIn("draft only",data["status"])
        cable=json.loads((ROOT/"v1.15/geometry.json").read_text())
        pocket=json.loads((ROOT/"v1.16/geometry.json").read_text())
        self.assertEqual(cable["hole_z_ranges_mm"],pocket["hole_z_ranges_mm"])
        self.assertEqual(pocket["remaining_center_wall_mm"],1.2)
        final_pre=json.loads((ROOT/"v1.17/geometry.json").read_text())
        self.assertEqual(final_pre["leds_total"],42)
        self.assertEqual(final_pre["straight_range_mm"],[8,125])
        self.assertIn("not verified",final_pre["status"])

if __name__=="__main__":unittest.main()
