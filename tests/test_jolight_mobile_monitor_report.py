import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from JoLight.mobile_monitor_report import project_snapshot, render_html, read_snapshot


class MobileMonitorReportTests(unittest.TestCase):
    def snapshot(self):
        return dict(running=True, status="Test läuft", mode="Langzeit", fixture="Demo",
                    cycle=3, completed_runs=8, accepted_runs=5, diagnostic_runs=3,
                    locator_failures=0, progress_percent=25.5, remaining="4 min",
                    hue="aus", last_error="", updated_at=100.0, frame_available=True)

    def test_existing_fields_reused_but_extra_fields_excluded(self):
        raw = self.snapshot()
        raw["unexpected_private_field"] = "private-marker"
        report = project_snapshot(raw, as_of=110)
        self.assertEqual(report["freshness"], "fresh")
        self.assertEqual(report["completed_runs"], 8)
        self.assertEqual(report["progress_percent"], 25.5)
        self.assertNotIn("unexpected_private_field", report)
        self.assertNotIn("private-marker", render_html(report))
        self.assertFalse(report["camera_image_verified"])

    def test_missing_is_distinct_from_real_zero(self):
        raw = self.snapshot()
        del raw["completed_runs"]
        raw["accepted_runs"] = 0
        report = project_snapshot(raw, as_of=110)
        self.assertIsNone(report["completed_runs"])
        self.assertEqual(report["accepted_runs"], 0)
        html = render_html(report)
        self.assertIn("Nicht gemeldet", html)
        self.assertIn("0</b>", html)

    def test_freshness_is_source_age_not_presence_of_frame(self):
        raw = self.snapshot()
        self.assertEqual(project_snapshot(raw, as_of=130)["freshness"], "stale")
        self.assertEqual(project_snapshot(raw, as_of=99)["freshness"], "future")
        raw.pop("updated_at")
        self.assertEqual(project_snapshot(raw, as_of=130)["freshness"], "unknown")
        self.assertFalse(project_snapshot(raw, as_of=130)["camera_image_verified"])

    def test_bad_values_are_not_represented_as_measurements(self):
        raw = self.snapshot()
        raw.update(running="false", completed_runs=-1, accepted_runs=True,
                   diagnostic_runs=2.5, progress_percent=float("nan"), updated_at=True)
        report = project_snapshot(raw, as_of=110)
        for key in ("running", "completed_runs", "accepted_runs", "diagnostic_runs",
                    "progress_percent", "updated_at"):
            self.assertIsNone(report[key], key)
        self.assertEqual(report["freshness"], "unknown")
        with self.assertRaises(ValueError):
            project_snapshot(raw, as_of=float("inf"))

    def test_html_is_static_and_escapes_text(self):
        raw = self.snapshot()
        raw.update(status='<script>synthetic</script>', last_error='<img src=x>')
        html = render_html(project_snapshot(raw, as_of=110))
        self.assertIn("&lt;script&gt;synthetic", html)
        self.assertIn("&lt;img src=x&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("fetch(", html)
        self.assertNotIn("frame.jpg", html)
        self.assertIn("Kein Kamerabild", html)

    def test_json_is_bounded_and_rejects_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"snapshot.json"
            p.write_text('{"updated_at":100,"updated_at":101}', encoding="utf-8")
            with self.assertRaises(ValueError):
                read_snapshot(p)
            p.write_bytes(b" "*65537)
            with self.assertRaises(ValueError):
                read_snapshot(p)

    def test_cli_uses_only_supplied_file(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/"snapshot.json"
            p.write_text(json.dumps(self.snapshot()), encoding="utf-8")
            before = p.read_bytes()
            r = subprocess.run([sys.executable, "-B", "-m", "JoLight.mobile_monitor_report",
                                str(p), "--as-of", "110"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("JoLight Testmonitor", r.stdout)
            self.assertEqual(before, p.read_bytes())
