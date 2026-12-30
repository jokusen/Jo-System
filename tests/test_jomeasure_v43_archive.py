# SPDX-License-Identifier: EUPL-1.2
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "JoMeasure/hardware/v4.3-review-archive"
SPEC = spec_from_file_location("jomeasure_v43_verify", ROOT / "verify_archive.py")
VERIFY = module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFY)


class V43ReviewArchiveTests(unittest.TestCase):
    def test_exact_originals_and_pin_maps(self):
        actual = VERIFY.verify()
        self.assertEqual(actual, {"originals": 54, "boards": 5, "components": 286,
                                  "logical_pins": 733, "physical_pad_rows": 743,
                                  "relative_pad_checks": 8, "THL_underbody_segments": 16,
                                  "release": "NO_GO"})

    def test_source_modification_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "copy"
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns("__pycache__"))
            p = root / "review_package/Schematic/JoMeasure.kicad_sch"
            p.write_bytes(p.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "original mismatch"):
                VERIFY.manifest(root)

    def test_manifest_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = VERIFY.read_json(ROOT / "SOURCE_MANIFEST.json")
            first = next(iter(data["originals"]))
            value = data["originals"].pop(first)
            data["originals"] = {"../outside": value, **data["originals"]}
            (root / "SOURCE_MANIFEST.json").write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "invalid original path"):
                VERIFY.manifest(root)

    def test_conflicting_physical_duplicate_pad_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "board.kicad_pcb"
            path.write_text('(kicad_pcb (footprint "x" (property "Reference" "J1") '
                            '(property "Value" "test") (pad "1" thru_hole circle (net 1 "/A")) '
                            '(pad "1" thru_hole circle (net 2 "/B"))))')
            with self.assertRaisesRegex(ValueError, "conflicting duplicate pad"):
                VERIFY.board_pins(path, {"J1": {"value": "test", "pins": {"1": "A"}}})

    def test_no_go_and_license_scope(self):
        doc = (ROOT / "README.md").read_text()
        for value in ("NO_GO", "CERN-OHL-S-2.0", "EUPL-1.2", "CC BY-SA 4.0", "KiCad"):
            self.assertIn(value, doc)
        for file in ("CERN-OHL-S-2.0.txt", "EUPL-1.2.txt", "CC-BY-SA-4.0.txt"):
            self.assertTrue((ROOT / "../../../LICENSES" / file).resolve().is_file())
        self.assertFalse((ROOT / "reports/JoMeasure.xml").exists())


if __name__ == "__main__":
    unittest.main()
