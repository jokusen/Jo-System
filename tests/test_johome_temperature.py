# SPDX-License-Identifier: MIT
import os
import subprocess
import sys
import unittest

from JoHome.temperature_demo import render


class TemperatureDemoTest(unittest.TestCase):
    def test_missing_value_stays_a_gap(self):
        lines = render().splitlines()
        self.assertIn("10:00  [Messlücke]", lines)
        self.assertFalse(any("10:00  0.0" in line for line in lines))

    def test_real_zero_does_not_disappear(self):
        lines = render((("08:00", 0.0),)).splitlines()
        self.assertIn("08:00  0.0 °C", lines)

    def test_module_entrypoint(self):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "JoHome.temperature_demo"],
            check=True, capture_output=True, encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1"}, timeout=10,
        )
        self.assertEqual(result.stdout.strip(), render())
        self.assertEqual(result.stderr, "")
