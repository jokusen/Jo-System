# SPDX-License-Identifier: EUPL-1.2
from importlib.util import module_from_spec,spec_from_file_location
import json
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]/"JoMeasure/hardware/v5.5-active-schematic-review"
SPEC=spec_from_file_location("jomeasure_v55_verify",ROOT/"verify_archive.py")
V=module_from_spec(SPEC)
SPEC.loader.exec_module(V)


class V55ArchiveTests(unittest.TestCase):
    def test_exact_originals_and_unsuppressed_erc(self):
        actual=V.verify()
        self.assertEqual(actual["originals"],30)
        self.assertEqual(actual["boards"]["PCB02_V55"],
                         {"positions":137,"pins":355,"connected":337,"erc":{"power_pin_not_driven":3}})
        self.assertEqual(actual["boards"]["PCB03_V55"],
                         {"positions":57,"pins":142,"connected":140,"erc":{"power_pin_not_driven":2}})
        self.assertEqual(actual["release"],"NO_GO")

    def test_nc_is_not_a_connected_pin(self):
        board={"J1":{"value":"Input","pins":{"1":"A","2":None}}}
        master={"components":{"J1":"Input"},"pins":[["J1","1","/A"],["J1","2","unconnected-(J1-Pad2)"]]}
        self.assertEqual(V.verify_netmap(board,master,"sample"),(2,1))
        master["pins"][1][2]="/A"
        with self.assertRaisesRegex(ValueError,"pin net mismatch"):
            V.verify_netmap(board,master,"sample")

    def test_duplicate_pin_rejected(self):
        board={"J1":{"value":"Input","pins":{"1":"A"}}}
        master={"components":{"J1":"Input"},"pins":[["J1","1","/A"],["J1","1","/A"]]}
        with self.assertRaisesRegex(ValueError,"pin keys"):
            V.verify_netmap(board,master,"sample")

    def test_manifest_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            data=V.read(ROOT/"SOURCE_MANIFEST.json")
            first=next(iter(data["originals"]))
            entry=data["originals"].pop(first)
            data["originals"]={"../outside":entry,**data["originals"]}
            (root/"SOURCE_MANIFEST.json").write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,"invalid original path"):
                V.manifest(root)

    def test_schematic_uuid_normalization_retains_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            a,b=Path(tmp)/"a",Path(tmp)/"b"
            a.write_text('(uuid 12345678-1111-2222-3333-444444444444)(at 1 2)')
            b.write_text('(uuid 87654321-1111-2222-3333-444444444444)(at 1 2)')
            self.assertEqual(V.normalize_schematic(a),V.normalize_schematic(b))
            b.write_text('(uuid 87654321-1111-2222-3333-444444444444)(at 2 2)')
            self.assertNotEqual(V.normalize_schematic(a),V.normalize_schematic(b))


if __name__=="__main__":
    unittest.main()
