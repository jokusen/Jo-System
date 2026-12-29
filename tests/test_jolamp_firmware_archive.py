"""Archive contracts: hardware must not be activated by public historical builds."""
from hashlib import sha256
import csv
import json
from pathlib import Path
import re
import unittest

ARCHIVE = Path(__file__).resolve().parents[1] / "JoLamp/firmware/early-archive"

class JoLampFirmwareArchiveTests(unittest.TestCase):
    def test_inert_entrypoints_and_explicit_compile_flag(self):
        sketches=sorted(ARCHIVE.glob("*/*.ino"))
        self.assertEqual(len(sketches),3)
        for p in sketches:
            with self.subTest(sketch=p.name):
                s=p.read_text()
                self.assertTrue("#ifndef JOLAMP_ARCHIVE_COMPILE_ONLY" in s)
                self.assertRegex(s,r"void setup\(\)\s*\{\s*\}")
                self.assertRegex(s,r"void loop\(\)\s*\{\s*delay\(1000\);\s*\}")
                self.assertEqual(len(re.findall(r"\bhistorical_setup\s*\(",s)),1)
                self.assertEqual(len(re.findall(r"\bhistorical_loop\s*\(",s)),1)
                self.assertFalse('#include "secrets.h"' in s)

    def test_manifest(self):
        manifest=json.loads((ARCHIVE/"SOURCE_MANIFEST.json").read_text())
        for record in manifest["published"]:
            with self.subTest(path=record["path"]):
                self.assertEqual(sha256((ARCHIVE/record["path"]).read_bytes()).hexdigest(),record["published_sha256"])

    def test_wled_examples_never_auto_toggle_and_only_segment_zero(self):
        payloads=json.loads((ARCHIVE/"wled-comparison/api_beispiele.json").read_text())["payloads"]
        self.assertIs(payloads["aus"]["on"],False)
        for key in ("rot","gruen","blau","weiss"):
            p=payloads[key]
            self.assertEqual(p["bri"],32)
            self.assertEqual(len(p["seg"]),1)
            seg=p["seg"][0]
            self.assertEqual((seg["id"],seg["start"],seg["stop"]),(0,0,12))
            self.assertEqual(sum(seg["col"][0]),255)

    def test_wled_measurement_sheet_contains_no_fabricated_results(self):
        with (ARCHIVE/"wled-comparison/messprotokoll.csv").open(encoding="utf-8-sig",newline="") as f:
            rows=list(csv.DictReader(f,delimiter=";"))
        self.assertEqual(len(rows),22)
        for r in rows:
            self.assertEqual(r["PASS/FAIL"],"")
            self.assertEqual(r["Gesamtstrom mA"],"")
