import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree

from JoLight import spatial_report as report
from JoLight.spatial import RoomModel, Zone


def snapshot(blocked=True):
    return {"section": "Intro <tag>", "time": 1.0, "fixtures": [{
        "name": "Virtual & spot", "fixture": [1, 1, 2], "target": [7, 5, 0],
        "beam_blocked": blocked, "beam_hit_point": [4, 3, 1] if blocked else None,
        "beam_hit_object": "Wall <tag>" if blocked else None, "beam_radius_m": .3,
        "target_zone": "room"}]}


def sample():
    return {"version": "offline-preview-v2", "overall_ok": False,
            "room": {"name": "Test & room", "width": 8, "depth": 6, "height": 3,
                     "zones": [{"name": "room", "label": "Zone <script>", "x": 0, "y": 0,
                                "width": 8, "depth": 6}]},
            "results": [{"scenario": {"name": "Scenario <script>"}, "teacher_score": 86,
                         "snapshots": [snapshot(), snapshot(False)], "fixtures": [{
                             "name": "Virtual & spot", "target_zone": "room",
                             "target_zone_hit_pct": 100, "room_escape_pct": 0,
                             "beam_blocked_pct": 50, "target_speed_max_m_s": 1,
                             "target_accel_max_m_s2": 0, "target_accel_sample_count": 0,
                             "coverage_cells_0_5m": 10}]}]}


class SpatialReportTests(unittest.TestCase):
    def test_blocked_beam_stops_and_never_renders_target_ring(self):
        room = RoomModel("Example", 8, 6, 3, {"room":Zone("room","Room",0,0,8,6)}, {})
        svg = report._svg(room, snapshot())
        self.assertIn('class="beam-blocked"', svg)
        self.assertIn('class="hit-cross"', svg)
        self.assertIn("Wall &lt;tag&gt;", svg)
        self.assertNotIn("<circle", svg)
        ns = {"s": "http://www.w3.org/2000/svg"}
        line = ElementTree.fromstring(svg).find("s:line", ns)
        self.assertEqual((line.attrib["x2"], line.attrib["y2"]), ("260.0", "190.0"))
        self.assertIn("<circle", report._svg(room, snapshot(False)))

    def test_html_escapes_labels_and_preserves_no_measurement(self):
        data = sample()
        old = copy.deepcopy(data)
        html = report.render_report(data)
        self.assertIn("Scenario &lt;script&gt;", html)
        self.assertIn("Zone &lt;script&gt;", html)
        self.assertIn("Virtual &amp; spot", html)
        self.assertNotIn("<script>", html)
        self.assertIn("50.0%", html)
        self.assertIn("nicht gemessen", html)
        self.assertIn("FAIL", html)
        self.assertEqual(data, old)

    def test_geometry_and_schema_errors_do_not_render(self):
        cases = []
        bad = sample(); bad["room"]["width"] = 0; cases.append(bad)
        bad = sample(); bad["room"]["width"] = 10**400; cases.append(bad)
        bad = sample(); bad["results"][0]["snapshots"][0]["fixtures"][0]["beam_hit_point"] = None; cases.append(bad)
        bad = sample(); bad["results"][0]["snapshots"][1]["fixtures"][0]["target"][0] = float("nan"); cases.append(bad)
        bad = sample(); bad["results"][0]["fixtures"][0]["beam_blocked_pct"] = -1; cases.append(bad)
        bad = sample(); bad["version"] = "old"; cases.append(bad)
        for data in cases:
            with self.subTest(data=str(data)[:120]), self.assertRaises(ValueError):
                report.render_report(data)

    def test_empty_snapshot_and_missing_geometry_are_not_clearance(self):
        data = sample()
        data["results"][0]["snapshots"] = []
        data["results"][0]["fixtures"] = []
        html = report.render_report(data)
        self.assertIn("Keine räumlichen Messwerte", html)
        self.assertIn("Keine gespeicherten Momentaufnahmen", html)

    def test_cli_writes_new_file_only(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/"result.json"
            dest = Path(folder)/"new.html"
            original = json.dumps(sample())
            source.write_text(original)
            cmd = [sys.executable, "-B", "-m", "JoLight.spatial_report", str(source), "--output"]
            run = subprocess.run(cmd+[str(dest)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            before = dest.read_text()
            self.assertIn("beam-blocked", before)
            for path in (source, dest):
                run = subprocess.run(cmd+[str(path)], capture_output=True, text=True)
                self.assertNotEqual(run.returncode, 0)
            self.assertEqual(dest.read_text(), before)
            self.assertEqual(source.read_text(), original)
            source.write_text('{"version":"offline-preview-v2", "version":"other"}')
            self.assertEqual(subprocess.run(cmd+[str(Path(folder)/"invalid.html")], capture_output=True).returncode, 2)
            self.assertFalse((Path(folder)/"invalid.html").exists())


if __name__ == "__main__":
    unittest.main()
