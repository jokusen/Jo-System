import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from test_johome_heating_overview import NOW, EPOCH, REG, ROOMS, LOCAL, CLOUD

class HeatingReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.snapshot = dict(as_of=NOW, registers=REG, heating_unit=7, meter_unit=8,
                             rooms=ROOMS, local=LOCAL, cloud=CLOUD)

    def save(self, *rows):
        p = self.directory / "rx_2020-01-01.jsonl"
        with p.open("w") as stream:
            for delta, bits in rows:
                t = datetime.fromtimestamp(EPOCH+delta, timezone.utc).isoformat()
                stream.write(json.dumps(dict(timestamp=t, direction="bus_to_jostage",
                    hex="000000000006070203"+bits.to_bytes(3,"little").hex()))+"\n")

    def render(self):
        from JoHome.heating_report import render
        return render(self.snapshot, self.directory, "6h")

    def test_existing_readers_combined(self):
        self.save((-200, 8),(-195, 0),(-5, 0),(0, 0))
        page = self.render()
        for text in ("Room A", "20.1 °C", "19.8 °C", "0.3 K", "37.0 °C",
                     "5.000 s", "10.000 s", "190.000 s", "UTC"):
            self.assertIn(text, page)
        self.assertIn('class="observed-off"', page)
        self.assertIn('class="observed-on"', page)
        self.assertEqual(page.count('class="observed-on"'),1)
        self.assertEqual(page.count('class="observed-off"'),7)
        self.assertNotIn("<script",page)

    def test_coverage_summary_discloses_partial_gateway_state(self):
        self.snapshot["local"]=dict(LOCAL,devices=[LOCAL["devices"][0]])
        page=self.render()
        for value in ("Lokal: 1 / 2","Cloud: 2 / 2",
                      "Beide: 1","Nur lokal: 0","Nur Cloud: 1",
                      "Keiner: 0","partial","keine Freigabe"):
            self.assertIn(value,page)

    def test_no_observation_is_unknown(self):
        page = self.render()
        self.assertIn("Keine belegten Zeitintervalle",page)
        self.assertNotIn('class="observed-on"',page)
        self.assertNotIn('class="observed-off"',page)

    def test_missing_local_and_escaped_labels(self):
        self.snapshot["rooms"]=[dict(ROOMS[0],name='<script>alert(1)</script>')]
        self.snapshot["local"]=None
        page=self.render()
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;",page)
        self.assertIn("missing",page)
        self.assertNotIn("<script",page)

    def test_window_does_not_extrapolate_or_round_reference(self):
        self.snapshot["as_of"]="2020-01-01T12:00:00.500+00:00"
        with self.assertRaises(ValueError):
            self.render()

    def test_conflicting_input_not_rendered(self):
        self.save((-5,0),(-5,8))
        with self.assertRaises(ValueError):
            self.render()

if __name__=="__main__":
    unittest.main()
