# SPDX-License-Identifier: EUPL-1.2
"""Verify the frozen WLED patch artifact, never access a device or network."""
import hashlib
import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1] / "JoLamp" / "wled-hybrid-source"
PATCH = ROOT / "jo-hybrid-v02.patch"
MANIFEST = ROOT / "SOURCE_MANIFEST.json"

class OriginalWledArchive(unittest.TestCase):
    def test_exact_source_artifact(self):
        manifest = json.loads(MANIFEST.read_text())
        self.assertEqual(hashlib.sha256(PATCH.read_bytes()).hexdigest(),
                         "199cd65e10372bf39bbd70bf31d988fa6cc8acc2c9453676221f6d5f583b097f")
        self.assertEqual(hashlib.sha256(PATCH.read_bytes()).hexdigest(), manifest["patch_sha256"])
        self.assertEqual(hashlib.sha256((ROOT / "UPSTREAM-LICENSE.txt").read_bytes()).hexdigest(),
                         manifest["upstream_license_sha256"])
        self.assertEqual(manifest["original_final_tree"], "dbf004d4a832b6a3a2e453481a735f164aff9504")
        self.assertEqual(manifest["upstream_commit"], "29b389df1c1aaec6ff53aea742d17063b985906c")
        self.assertFalse(manifest["verification"]["real_hardware"])
        self.assertFalse(manifest["verification"]["fresh_esp32_build"])

    def test_patch_paths_and_structure(self):
        expected = {"jolamp/README.md", "jolamp/artnet_frame.py", "jolamp/fixture.json",
                    "jolamp/platformio_override.example.ini", "tests/jolamp/test_core.cpp",
                    "wled00/FX_fcn.cpp", "wled00/const.h", "wled00/data/settings_sync.htm",
                    "wled00/e131.cpp", "wled00/jolamp_core.h", "wled00/jolamp_hybrid.cpp",
                    "wled00/jolamp_v02.h", "wled00/presets.cpp", "wled00/set.cpp",
                    "wled00/udp.cpp", "wled00/wled.cpp"}
        result = subprocess.run(["git", "apply", "--numstat", str(PATCH)],
                                check=True, capture_output=True, text=True, timeout=15,
                                cwd=ROOT.parents[1])
        rows = [line.split("\t") for line in result.stdout.splitlines()]
        self.assertEqual(len(rows), len(expected))
        self.assertEqual({row[2] for row in rows}, expected)
        self.assertEqual(sum(int(row[0]) for row in rows), 605)
        self.assertEqual(sum(int(row[1]) for row in rows), 1)
