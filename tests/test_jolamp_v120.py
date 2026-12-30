# SPDX-License-Identifier: EUPL-1.2
"""Verify the recovered, original JoLamp V1.20 support geometry offline."""
import collections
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
MODEL=ROOT/"v1.20"
REFERENCE=ROOT/"history/v0.4/Referenz_Passring_V03d_erprobt.stl"
PINNED={
    "auflage.scad":"a32fcdada9f03a417240a8546563fec0d6d243d26ebb7ec83ddc15e804a401c3",
    "auflage.stl":"ab5af7623555f8a1b3141cb58065ed05086a7bf3069690f3e42f9a00b0a390aa",
    "make_support.py":"203d506d135d5d305b83a78d380486bb39408419eb40a4c1009fcce6ac4d3e41",
    "geometry.json":"94ee0cf7167a748c4109dc0b500254e8d864ac4ff936be696af3b46f7d9e3447",
    "DIMENSION_AUDIT.json":"034cf1643d0b71f77cef92abac2054d2ddc0627dd15be213b8246a0943c82b62",
}


def triangles(path):
    payload=path.read_bytes()
    count=struct.unpack_from("<I",payload,80)[0]
    if len(payload)!=84+50*count or count==0:
        raise ValueError("invalid binary STL")
    for i in range(count):
        fields=struct.unpack_from("<12fH",payload,84+50*i)
        yield tuple(tuple(fields[k:k+3]) for k in (3,6,9))


def radial_points(vertices,radius,z=None,center=(0,0)):
    cx,cy=center
    return {p for p in vertices if abs(math.hypot(p[0]-cx,p[1]-cy)-radius)<0.0001
            and (z is None or abs(p[2]-z)<0.0001)}


class JoLampV120Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.faces=list(triangles(MODEL/"auflage.stl"))
        cls.vertices={p for triangle in cls.faces for p in triangle}

    def test_exact_recovered_sources_and_reference(self):
        manifest=json.loads((MODEL/"SOURCE_MANIFEST.json").read_text())
        self.assertEqual({row["path"]:row["sha256"] for row in manifest["sources"]},PINNED)
        self.assertFalse(manifest["production_release"])
        for name,digest in PINNED.items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((MODEL/name).read_bytes()).hexdigest(),digest)
        self.assertEqual(hashlib.sha256(REFERENCE.read_bytes()).hexdigest(),
                         "8172a0631fe74c5faee62ea0a2e8ec1bd242f9ded7c68c75760ece4e1d2ccabb")

    def test_exact_generator_reproduces_scad_stl_and_geometry(self):
        with tempfile.TemporaryDirectory() as work:
            result=subprocess.run([sys.executable,"-B",str(MODEL/"make_support.py")],
                                  cwd=work,check=True,capture_output=True,text=True,timeout=20)
            self.assertIn("mesh 23824",result.stdout)
            self.assertEqual({p.name for p in Path(work).iterdir()},
                             {"auflage.scad","auflage.stl","geometry.json"})
            for name in ("auflage.scad","auflage.stl","geometry.json"):
                self.assertEqual(hashlib.sha256((Path(work)/name).read_bytes()).hexdigest(),PINNED[name])

    def test_mesh_closed_oriented_connected_and_dimensionally_valid(self):
        self.assertEqual(len(self.faces),23824)
        self.assertEqual(len(self.vertices),11904)
        self.assertTrue(all(math.isfinite(x) for v in self.vertices for x in v))
        directed=collections.Counter()
        neighbors=collections.defaultdict(set)
        volume6=0.0
        for a,b,c in self.faces:
            self.assertEqual(len({a,b,c}),3)
            u=tuple(b[i]-a[i] for i in range(3));v=tuple(c[i]-a[i] for i in range(3))
            cross=tuple(u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3))
            self.assertGreater(sum(x*x for x in cross),0)
            for x,y in ((a,b),(b,c),(c,a)):
                directed[x,y]+=1
                neighbors[x].add(y);neighbors[y].add(x)
            volume6+=sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3]) for i in range(3))
        self.assertTrue(all(count==directed[b,a]==1 for (a,b),count in directed.items()))
        remaining=set(self.vertices);stack=[remaining.pop()]
        while stack:
            for n in neighbors[stack.pop()]:
                if n in remaining:remaining.remove(n);stack.append(n)
        self.assertFalse(remaining,"disconnected surface")
        self.assertEqual(len(self.vertices)-len(directed)//2+len(self.faces),-8)
        self.assertAlmostEqual(volume6/6,39419.59977845616,delta=0.05)
        for i,lo,hi in ((0,-57.5,57.5),(1,-57.5,57.5),(2,0,9)):
            self.assertAlmostEqual(min(p[i] for p in self.vertices),lo,places=4)
            self.assertAlmostEqual(max(p[i] for p in self.vertices),hi,places=4)

    def test_exact_original_ring_groove_profile_all_49_levels(self):
        ref={p for triangle in triangles(REFERENCE) for p in triangle}
        geometry=json.loads((MODEL/"geometry.json").read_text())
        levels=geometry["original_profile_mm"]
        self.assertEqual(len(levels),49)
        self.assertEqual(max(levels,key=lambda pair:pair[1]),[50.7,1.30002])
        # Reference ring print z=2.8 maps to V1.20 print z=4.0, reversing
        # the recovered assembly profile. Compare every angular station.
        for radius,depth in levels:
            with self.subTest(radius=radius):
                before=radial_points(ref,radius,z=2.8-depth)
                after=radial_points(self.vertices,radius,z=4-depth)
                self.assertEqual(len(before),192)
                self.assertEqual(len(after),192)
                def stations(points):
                    return {round(math.atan2(y,x)/(2*math.pi)*192)%192:(x,y,z)
                            for x,y,z in points}
                a,b=stations(before),stations(after)
                self.assertEqual(set(a),set(range(192)))
                self.assertEqual(set(a),set(b))
                # Original STL and recovered binary STL have distinct float
                # rounding; compare geometry, not rounding-bin strings.
                for k,(x,y,z) in a.items():
                    X,Y,Z=b[k]
                    self.assertLessEqual(math.hypot(X-x,Y-y),0.0001)
                    self.assertAlmostEqual(Z-z,1.2,delta=0.00002)

    def test_mating_diameters_and_four_rail_mounts(self):
        for r,z in ((57.5,0),(54.25,4),(54.25,6.2),(20,9),(22.9,8.7),(22.6,9)):
            with self.subTest(radius=r,z=z):
                self.assertEqual(len(radial_points(self.vertices,r,z)),192)
        # Through-holes at four mounts: 3.2 mm diameter on the upper face,
        # 6.2 mm countersink at the assembly shoulder.
        for x,y in ((25,29.25),(-25,29.25),(-25,-29.25),(25,-29.25)):
            for r,z in ((1.6,0),(1.6,2.5),(3.1,4)):
                with self.subTest(x=x,y=y,r=r,z=z):
                    self.assertEqual(len(radial_points(self.vertices,r,z,center=(x,y))),32)

if __name__=="__main__":
    unittest.main()
