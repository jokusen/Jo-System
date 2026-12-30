# SPDX-License-Identifier: EUPL-1.2
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]/"JoMeasure/hardware/v4.4-wandler-review"
SPEC=spec_from_file_location("jomeasure_v44_verify",ROOT/"verify_archive.py")
V=module_from_spec(SPEC)
SPEC.loader.exec_module(V)


class V44ArchiveTests(unittest.TestCase):
    def test_exact_sources_and_copper_delta(self):
        actual=V.verify()
        self.assertEqual(actual["originals"],18)
        self.assertEqual(actual["pins"],93)
        self.assertEqual(actual["copper_items"],[384,411,457])
        self.assertEqual(actual["historical_drc"],[0,0,12])
        self.assertEqual(actual["underbody_mm"],[37.437791,15.412791,17.930291])
        self.assertEqual(actual["release"],"NO_GO")

    def test_open_rectangle_centerline_length(self):
        bounds=(0,0,10,10)
        self.assertAlmostEqual(V.clipped_length((-1,5),(11,5),bounds),10.)
        self.assertEqual(V.clipped_length((-1,0),(11,0),bounds),0.)
        self.assertEqual(V.clipped_length((10,5),(11,5),bounds),0.)
        self.assertAlmostEqual(V.clipped_length((2,2),(5,6),bounds),5.)

    def test_kicad9_and_10_net_syntax(self):
        base='(kicad_pcb (net 1 "/A") (segment (start 0 0) (end 1 1) (width .25) (layer "F.Cu") (net 1) (uuid a)))'
        newer='(kicad_pcb (segment (start 1 1) (end 0 0) (width 0.250) (layer "F.Cu") (net "/A") (uuid b)))'
        self.assertEqual(V.geometry(V.V43.sexpr(base)),V.geometry(V.V43.sexpr(newer)))

    def test_manifest_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            data=V.read_json(ROOT/"SOURCE_MANIFEST.json")
            first=next(iter(data["originals"]))
            entry=data["originals"].pop(first)
            data["originals"]={"../outside":entry,**data["originals"]}
            (root/"SOURCE_MANIFEST.json").write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,"invalid original path"):
                V.manifest(root)

    def test_duplicate_copper_uuid_rejected(self):
        board=V.V43.sexpr('(kicad_pcb (segment (uuid a)) (via (uuid a)))')
        with self.assertRaisesRegex(ValueError,"duplicate copper UUID"):
            V.copper(board)


if __name__=="__main__":
    unittest.main()
