# SPDX-License-Identifier: EUPL-1.2
from importlib.util import module_from_spec,spec_from_file_location
import json
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]/"JoMeasure/hardware/v5.6-protection-review"
SPEC=spec_from_file_location("jomeasure_v56_verify",ROOT/"verify_archive.py")
V=module_from_spec(SPEC)
SPEC.loader.exec_module(V)


class V56ReviewTests(unittest.TestCase):
    def test_exact_origins_and_unsuppressed_erc(self):
        report=V.verify()
        self.assertEqual(report["originals"],28)
        self.assertEqual(report["boards"],{
            "PCB02_V56":{"positions":137,"pins":355,"connected":337,"no_connect":18,"erc":{"power_pin_not_driven":3}},
            "PCB03_V56":{"positions":59,"pins":146,"connected":144,"no_connect":2,"erc":{"power_pin_not_driven":3}}
        })
        self.assertEqual(report["release"],"NO_GO")
        self.assertEqual(report["fabrication_approved"],False)
        self.assertEqual(report["bom"],{"positions":236,"active":224,"dnp":12})
        self.assertEqual(report["changed_references"],14)
        self.assertEqual(report["analytical_checks"],{"baseline_failed":4,"candidate_passed":6,"uv_corners":64})
        self.assertTrue(report["held_start_restart_risk"])

    def test_verify_netmap_exact_connected_and_nc(self):
        board={"J1":{"value":"Input","pins":{"1":"A","2":None}}}
        matched={"components":{"J1":"Input"},"pins":[["J1","1","/A"],["J1","2","unconnected-(J1-Pad2)"]]}
        self.assertEqual(V.verify_netmap(board,matched),(2,1))
        wrong={"components":{"J1":"Input"},"pins":[["J1","1","/A"],["J1","2","/A"]]}
        with self.assertRaises(ValueError):V.verify_netmap(board,wrong)
        duplicated={"components":{"J1":"Input"},"pins":[["J1","1","/A"],["J1","1","/A"],["J1","2","unconnected-(J1-Pad2)"]]}
        with self.assertRaises(ValueError):V.verify_netmap(board,duplicated)

    def test_manifest_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            d=V.read(ROOT/"SOURCE_MANIFEST.json")
            first=next(iter(d["originals"]))
            entry=d["originals"].pop(first)
            d["originals"]={"../outside":entry,**d["originals"]}
            (root/"SOURCE_MANIFEST.json").write_text(json.dumps(d))
            with self.assertRaisesRegex(ValueError,"invalid original path"):
                V.manifest(root)

    def test_duplicate_json_keys_and_duplicate_xml_components_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"d.json";p.write_text('{"value":1,"value":2}')
            with self.assertRaises(ValueError):V.read(p)
            p=Path(folder)/"x.xml";p.write_text('<export><components><comp ref="J1"><value>A</value></comp><comp ref="J1"><value>B</value></comp></components><nets/></export>')
            with self.assertRaises(ValueError):V.netlist_from_xml(p)

    def test_uv_original_corner_set_preserves_assumptions(self):
        corners=V.uv_corners()
        self.assertEqual(len(corners),64)
        self.assertAlmostEqual(min(x["trip_V"] for x in corners),19.4701,places=3)
        self.assertAlmostEqual(max(x["trip_V"] for x in corners),22.5888,places=3)

    def test_reproducibility_normalizes_uuid_but_not_net(self):
        with tempfile.TemporaryDirectory() as folder:
            a,b=Path(folder)/"a",Path(folder)/"b"
            a.write_text('(uuid 12345678-1111-2222-3333-444444444444)(label "A")')
            b.write_text('(uuid 87654321-1111-2222-3333-444444444444)(label "A")')
            self.assertEqual(V.normalize_schematic(a),V.normalize_schematic(b))
            b.write_text('(uuid 87654321-1111-2222-3333-444444444444)(label "B")')
            self.assertNotEqual(V.normalize_schematic(a),V.normalize_schematic(b))


if __name__=="__main__":unittest.main()
