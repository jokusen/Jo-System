# SPDX-License-Identifier: EUPL-1.2
"""Exact recovered fit coupons, bottom ring and separate V1.21 draft/gauge."""
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]/"JoLamp/cad"
MANIFEST=json.loads((ROOT/"MECHANICAL_FIT_SOURCES.json").read_text())
PINS={row["path"]:row for row in MANIFEST["sources"]}

def mesh(path):
    b=path.read_bytes()
    n=struct.unpack_from("<I",b,80)[0]
    if len(b)!=84+50*n or not n:raise ValueError("invalid binary STL")
    ts=[]
    for i in range(n):
        a=struct.unpack_from("<12fH",b,84+50*i)
        ts.append(tuple(tuple(a[j:j+3]) for j in (3,6,9)))
    return ts

def topology(ts):
    vertices={v for t in ts for v in t}
    directed=Counter();adj=defaultdict(set);volume=0
    for a,b,c in ts:
        if len({a,b,c})!=3:raise ValueError("degenerate face")
        for x,y in ((a,b),(b,c),(c,a)):
            directed[x,y]+=1;adj[x].add(y);adj[y].add(x)
        volume+=sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3]) for i in range(3))/6
    if not all(n==directed[b,a]==1 for (a,b),n in directed.items()):
        raise ValueError("not a closed oriented mesh")
    rem=set(vertices);groups=[]
    while rem:
        stack=[rem.pop()];cur=set(stack)
        while stack:
            for v in adj[stack.pop()]:
                if v in rem:rem.remove(v);cur.add(v);stack.append(v)
        groups.append(cur)
    for group in groups:
        faces=[(a,b,c) for a,b,c in ts if a in group]
        signed=sum(sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3])
                       for i in range(3)) for a,b,c in faces)/6
        if signed<=0:raise ValueError("component has no positive signed volume")
    return vertices,groups,volume

def bounds(vertices):
    return [(min(x[i] for x in vertices),max(x[i] for x in vertices)) for i in range(3)]

class MechanicalFitTests(unittest.TestCase):
    def test_exact_backed_up_files_only(self):
        self.assertEqual(len(PINS),17)
        self.assertFalse(MANIFEST["production_release"])
        for path,row in PINS.items():
            with self.subTest(path=path):
                data=(ROOT/path).read_bytes()
                self.assertEqual(len(data),row["bytes"])
                self.assertEqual(hashlib.sha256(data).hexdigest(),row["sha256"])
                self.assertEqual(row["license"],"CERN-OHL-S-2.0")

    def test_four_original_generators_reproduce_all_generated_files(self):
        for version,generator,outputs in (
            ("v1.10","make_coupon.py",("steckprobe.scad","steckprobe.stl","geometry.json")),
            ("v1.11","make_coupon.py",("steckprobe.scad","steckprobe.stl","geometry.json")),
            ("v1.12","make_ring.py",("bodenring.scad","bodenring.stl","geometry.json")),
            ("v1.21/passprobe","make_coupon.py",("passprobe.stl","geometry.json"))):
            with self.subTest(version=version),tempfile.TemporaryDirectory() as work:
                subprocess.run([sys.executable,"-B",str(ROOT/version/generator)],
                    cwd=work,capture_output=True,check=True,timeout=20)
                self.assertEqual({p.name for p in Path(work).iterdir()},set(outputs))
                for name in outputs:
                    self.assertEqual(hashlib.sha256((Path(work)/name).read_bytes()).hexdigest(),
                                     PINS[version+"/"+name]["sha256"])

    def test_fit_coupons_and_bottom_ring_diameters_and_volume(self):
        cases=[("v1.10/steckprobe.stl",25,6.6,22.85,1.6,3042.4891126819007,3360),
               ("v1.11/steckprobe.stl",25,6.6,22.9,1.6,3078.4028383340574,3360),
               ("v1.12/bodenring.stl",32,9,22.9,4,9660.485499653843,4320)]
        for path,outer,height,spigot,shoulder,expected_volume,count in cases:
            with self.subTest(path=path):
                faces=mesh(ROOT/path);verts,groups,volume=topology(faces)
                self.assertEqual(len(faces),count);self.assertEqual(len(groups),1)
                self.assertAlmostEqual(volume,expected_volume,delta=.01)
                b=bounds(verts)
                for i in (0,1):
                    self.assertAlmostEqual(b[i][0],-outer,places=4)
                    self.assertAlmostEqual(b[i][1],outer,places=4)
                self.assertAlmostEqual(b[2][0],0,places=4)
                self.assertAlmostEqual(b[2][1],height,places=4)
                for radius,z in ((spigot,shoulder),(spigot,height-.3),(spigot-.3,height),(20,height)):
                    ring=[p for p in verts if abs(math.hypot(*p[:2])-radius)<.0001 and abs(p[2]-z)<.0001]
                    self.assertEqual(len(ring),240)

    def test_four_gauge_tongues_and_slot_dimensions(self):
        faces=mesh(ROOT/"v1.21/passprobe/passprobe.stl")
        vertices,groups,volume=topology(faces)
        self.assertEqual(len(faces),236);self.assertEqual(len(groups),5)
        self.assertAlmostEqual(volume,10933.28,delta=.001)
        data=json.loads((ROOT/"v1.21/passprobe/geometry.json").read_text())
        groups=sorted(groups,key=lambda g:min(p[1] for p in g))
        gauge=bounds(groups[0])
        self.assertEqual(gauge,[(-32.5,32.5),(0,11.5),(0,12)])
        for expected in [(-23.25,6.5,0),(23.25,6.5,0),(-21.25,9.9,0),(21.25,9.9,0),
                         (-23.25,6.5,12),(23.25,6.5,12),(-21.25,9.9,12),(21.25,9.9,12)]:
            self.assertTrue(any(math.dist(v,expected)<.0001 for v in groups[0]))
        for points,spec in zip(groups[1:],data["tongues"]):
            bx,by,bz=bounds(points)
            self.assertAlmostEqual(bx[1]-bx[0],spec["width_mm"],places=4)
            self.assertAlmostEqual(bz[1]-bz[0],spec["thickness_mm"],places=4)
            self.assertAlmostEqual(by[1]-by[0],8+spec["tab_length_mm"],places=4)
            self.assertAlmostEqual((46.5-(bx[1]-bx[0]))/2,spec["side_clearance_mm"],places=4)
            self.assertAlmostEqual(3.4-(bz[1]-bz[0]),spec["vertical_clearance_mm"],places=4)

    def test_full_draft_is_not_the_corrected_coupon(self):
        draft=(ROOT/"v1.21/JoLamp_V1_21_Einschub.scad").read_text()
        report=json.loads((ROOT/"v1.21/passprobe/INDEPENDENT_DIMENSION_AUDIT.json").read_text())
        upper=json.loads((ROOT/"v1.20/geometry.json").read_text())
        self.assertIn("base_h=5.5",draft)
        self.assertIn("mount_x=25; mount_y=29.25; mount_d=3.2;",draft)
        self.assertEqual(report["support_mount_pitch_mm"],upper["rail_mount_pitch_mm"])
        self.assertEqual(report["rail_base_old_draft_mm"],5.5)
        self.assertEqual(report["rail_base_coupon_mm"],6.5)
        self.assertFalse(report["full_design_release"])
        self.assertEqual(report["physical_fit"],"pending")

if __name__=="__main__":unittest.main()
