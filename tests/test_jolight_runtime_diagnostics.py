from __future__ import annotations

import unittest
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from JoLight.runtime_diagnostics import analyze_runtime_text


class RuntimeDiagnosticsTests(unittest.TestCase):
    def test_native_jpeg_and_msmf_warnings_are_counted(self):
        text=(
            "Corrupt JPEG data: 12 extraneous bytes before marker 0xd9\n"
            "Corrupt JPEG data: 34 extraneous bytes before marker 0xd9\n"
            "VIDEOIO(MSMF): backend is generally available but can't be used to capture by index\n"
        )
        result=analyze_runtime_text(text)
        self.assertEqual(result["native_jpeg_warnings"],2)
        self.assertEqual(result["native_jpeg_extraneous_bytes_total"],46)
        self.assertEqual(result["native_jpeg_extraneous_bytes_max"],34)
        self.assertEqual(result["msmf_camera_index_warnings"],1)


    def test_cli_counts_only_no_literal_log_and_no_input_change(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "camera.log"
            raw = b"private example text\nCorrupt JPEG data: 5 extraneous bytes before marker\n"
            path.write_bytes(raw)
            result = subprocess.run([sys.executable, "-m", "JoLight.runtime_diagnostics", str(path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["native_jpeg_warnings"], 1)
            self.assertEqual(data["native_jpeg_extraneous_bytes_total"], 5)
            self.assertEqual(data["input_bytes"], len(raw))
            self.assertNotIn("private example text", result.stdout)
            self.assertEqual(path.read_bytes(), raw)

    def test_cli_rejects_oversized_and_missing_input(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "camera.log"
            path.write_bytes(b"x" * (2 * 1024 * 1024 + 1))
            for bad in (path, Path(temp) / "missing", Path(temp)):
                result = subprocess.run([sys.executable, "-m", "JoLight.runtime_diagnostics", str(bad)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_no_matching_warnings(self):
        self.assertEqual(analyze_runtime_text("unrelated line"), {
            "native_jpeg_warnings": 0, "native_jpeg_extraneous_bytes_total": 0,
            "native_jpeg_extraneous_bytes_max": 0, "msmf_camera_index_warnings": 0})

if __name__ == "__main__":
    unittest.main()
