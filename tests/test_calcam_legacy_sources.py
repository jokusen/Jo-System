"""Contract checks for the two historical CalCam source packages; no hardware."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1] / "JoLight/firmware/legacy-arduino"


class LegacyCalCamSourceTests(unittest.TestCase):
    def test_both_original_board_packages_are_present(self):
        for board, model in (("JoLight_CalCam_ESP32S3_OV5640", "ESP32-S3-CAM-OV5640"),
                             ("JoLight_CalCam_XIAO_ESP32S3_Sense", "XIAO-ESP32S3-Sense-OV3660")):
            with self.subTest(board=board):
                folder = ROOT / board
                sketch = (folder / (board + ".ino")).read_text()
                self.assertIn(model, sketch)
                for route in ("/api/v1/status", "/api/v1/control", "/api/v1/calbox/lock",
                              "/api/v1/calbox/auto", "/capture.jpg", "/stream"):
                    self.assertIn('"' + route + '"', sketch)
                self.assertIn("jolight-calcam-v1", sketch)
                self.assertIn("JOLIGHT_CALCAM_DISCOVER_V1", sketch)
                self.assertIn("stream_cfg.server_port=81", sketch)
                self.assertFalse((folder / "wifi_config.h").exists())
                example = (folder / "wifi_config.h.example").read_text()
                self.assertIn('CALCAM_WIFI_SSID "DEIN_WLAN"', example)
                self.assertIn('CALCAM_WIFI_PASSWORD "DEIN_PASSWORT"', example)
                self.assertIn("nicht authentifiziert", (folder / "README.md").read_text())

    def test_wifi_config_is_gitignored(self):
        self.assertIn("wifi_config.h", (ROOT / ".gitignore").read_text().splitlines())


if __name__ == "__main__":
    unittest.main()
