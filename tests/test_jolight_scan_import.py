import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from JoLight.scan_import import load_scan, apply_scan


class ScanImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_obj_scan_and_voxelize(self):
        path = self.root / "room.obj"
        path.write_text("\n".join([
            "v 0 0 0", "v 4 0 0", "v 0 0 -3", "v 4 0 -3",
            "v 0 2.5 0", "v 4 2.5 0", "v 0 2.5 -3", "v 4 2.5 -3",
            "v 2 0 -1.5", "v 2 1.5 -1.5", "v 2 2.2 -1.5"]), encoding="utf-8")
        raw = {"room":{"width":1,"depth":1,"height":2},
               "zones":[{"name":"room","label":"Raum","x":0,"y":0,"width":1,"depth":1}],
               "objects":[]}
        scan = load_scan(str(path), up_axis="Y", voxel=.5)
        self.assertEqual((scan.width,scan.depth,scan.height),(4,3,2.5))
        self.assertGreater(len(scan.objects),0)
        out = apply_scan(raw,scan)
        self.assertEqual(out["room"]["width"],4)
        self.assertEqual(out["scan_sources"][0]["format"],"obj")
        self.assertTrue(all(o["group"]=="3D-Scan" for o in out["objects"]))
        self.assertEqual(raw["room"]["width"],1)

    def ply(self, fmt="ascii", count=5, properties="property float x\nproperty float y\nproperty float z\n", payload=None):
        path = self.root / "scan.ply"
        points = [(0,0,0),(2,0,0),(0,0,2),(2,0,2),(1,1.5,1)]
        if payload is None:
            payload = ("\n".join(" ".join(map(str,p)) for p in points)+"\n").encode() if fmt=="ascii" else b"".join(struct.pack(("<" if fmt=="binary_little_endian" else ">")+"fff",*p) for p in points)
        path.write_bytes((f"ply\nformat {fmt} 1.0\nelement vertex {count}\n"+properties+"end_header\n").encode()+payload)
        return path

    def test_ascii_and_binary_ply(self):
        for fmt in ("ascii","binary_little_endian","binary_big_endian"):
            with self.subTest(fmt=fmt):
                s=load_scan(str(self.ply(fmt)))
                self.assertEqual(s.format,"ply")
                self.assertEqual((s.width,s.depth,s.height),(2,2,1.5))

    def test_roomplan_json(self):
        p=self.root/"room.json"
        raw={"walls":[{"dimensions":[4,2.6,.12],"transform":[1,0,0,0,0,1,0,0,0,0,1,0,2,1.3,0,1]}],
             "objects":[{"category":"table","dimensions":[1.8,.8,.9],"transform":[1,0,0,0,0,1,0,0,0,0,1,0,2,.4,-1.5,1]}]}
        p.write_text(json.dumps(raw))
        s=load_scan(str(p))
        self.assertEqual(s.format,"roomplan_json")
        self.assertEqual(len(s.objects),2)
        self.assertGreaterEqual(s.width,3.9)

    def test_truncated_ascii_ply_rejected(self):
        with self.assertRaises(ValueError):
            load_scan(str(self.ply(count=6)))

    def test_truncated_binary_ply_rejected(self):
        with self.assertRaises(ValueError):
            load_scan(str(self.ply("binary_little_endian",count=6)))

    def test_nonfinite_obj_rejected(self):
        p=self.root/"bad.obj"
        p.write_text("v 0 0 0\nv 5 0 0\nv nan 1 1\n")
        with self.assertRaises(ValueError):
            load_scan(str(p))

    def test_obj_whitespace_vertices_preserve_room_extrema(self):
        p=self.root/"mixed.obj"
        p.write_text("v 0 0 0\n  v\t8\t6\t3 # corner\nv 2 2 1\n")
        scan=load_scan(str(p),up_axis="Z")
        self.assertEqual((scan.width,scan.depth,scan.height),(8,6,3))
        self.assertGreater(len(scan.objects),0)

    def test_obj_never_drops_corrupted_vertex_into_smaller_room(self):
        from JoLight.scan_import import main
        p=self.root/"mixed.obj"
        dest=self.root/"converted.json"
        for bad in ("v 8 broken 3", "v 8 6", "v"):
            with self.subTest(bad=bad):
                p.write_text("v 0 0 0\nv 2 2 1\n"+bad+"\n")
                with self.assertRaises(ValueError):
                    load_scan(str(p),up_axis="Z")
                self.assertEqual(main([str(p),"--up-axis","Z","--output",str(dest)]),2)
                self.assertFalse(dest.exists())

    def test_obj_vertex_limit_matches_ply(self):
        from unittest.mock import patch
        p=self.root/"large.obj"
        p.write_text("v 0 0 0\nv 2 2 1\nv 8 6 3\n")
        with patch("JoLight.scan_import.MAX_VERTICES",2):
            with self.assertRaises(ValueError):
                load_scan(str(p),up_axis="Z")

    def test_roomplan_malformed_geometry_collection_is_rejected(self):
        from JoLight.scan_import import main
        p=self.root/"room.json"
        dest=self.root/"converted.json"
        for data in ({"walls":[None]},{"walls":"not a list"},
                     {"objects":{"table":{}}},{"doors":[1]}):
            with self.subTest(data=data):
                p.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    load_scan(str(p))
                self.assertEqual(main([str(p),"--output",str(dest)]),2)
                self.assertFalse(dest.exists())

    def test_ply_list_vertex_property_rejected(self):
        p=self.ply(properties="property float x\nproperty float y\nproperty float z\nproperty list uchar int extra\n")
        with self.assertRaises(ValueError):
            load_scan(str(p))

    def test_invalid_axis_rejected(self):
        p=self.ply()
        with self.assertRaises(ValueError):
            load_scan(str(p),up_axis="X")

    def test_nonfinite_roomplan_rejected(self):
        p=self.root/"room.json"
        p.write_text(json.dumps({"walls":[{"dimensions":[float("inf"),2,3]}]}))
        with self.assertRaises(ValueError):
            load_scan(str(p))

    def test_size_bound(self):
        from unittest.mock import patch
        p=self.ply()
        with patch("JoLight.scan_import.MAX_SCAN_BYTES",8,create=True):
            with self.assertRaises(ValueError):
                load_scan(str(p))

    def test_cli_writes_new_room_file_and_preserves_input(self):
        from JoLight.scan_import import main
        from JoLight.spatial import RoomModel
        p=self.ply(count=6, payload=b"0 0 0\n2 0 0\n0 0 2\n2 0 2\n1 1.5 1\n2 2.5 2\n")
        original=p.read_bytes()
        dest=self.root/"converted.json"
        self.assertEqual(main([str(p),"--output",str(dest)]),0)
        room=RoomModel.load(str(dest))
        self.assertEqual((room.width,room.depth,room.height),(2,2,2.5))
        self.assertGreater(len(room.objects),0)
        snapshot=dest.read_bytes()
        self.assertEqual(main([str(p),"--output",str(dest)]),2)
        self.assertEqual(dest.read_bytes(),snapshot)
        self.assertEqual(main([str(p),"--output",str(p)]),2)
        self.assertEqual(p.read_bytes(),original)
