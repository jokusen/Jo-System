import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from JoEnergy.heating_snapshot import evaluate

NOW = "2020-01-01T10:00:20Z"
T = "2020-01-01T10:00:15Z"

def word(unit, fc, addr, raw, sample=1, at=T, quality="current"):
    return dict(unit=unit, fc=fc, address0=addr, raw=raw, sample_id=sample,
                observed_at=at, quality=quality)

def fixture():
    hi, lo = struct.unpack(">HH", struct.pack(">f", 1500))
    return [
        word(7,4,8,100), word(7,4,3,350), word(7,4,2,300),
        word(7,2,3,1,2), word(7,4,1,2), word(7,2,4,0,2),
        word(7,2,5,0,2), word(8,4,52,hi,3), word(8,4,53,lo,3),
    ]

class HeatingSnapshotTests(unittest.TestCase):
    def result(self, rows):
        return evaluate(rows, NOW, heating_unit=7, meter_unit=8)

    def test_existing_estimate(self):
        r = self.result(fixture())
        self.assertEqual(r["cop"]["heat_output_estimate_w"], 3483.5)
        self.assertEqual(r["cop"]["cop_estimate"], 2.32)
        self.assertFalse(r["cop"]["confirmed"])
        self.assertFalse(r["control_enabled"])

    def test_stale_mismatched_and_error_words(self):
        for i,k,v in [(8,"sample_id",4),(8,"observed_at","2020-01-01T10:00:14Z"),
                      (8,"quality","response_timeout"),(7,"observed_at","2020-01-01T09:00:00Z")]:
            with self.subTest(i=i,k=k,v=v):
                rows=fixture(); rows[i][k]=v
                self.assertIsNone(self.result(rows)["cop"]["cop_estimate"])

    def test_all_measurements_must_be_synchronized(self):
        rows=fixture()
        rows[0]["observed_at"]="2020-01-01T10:00:05Z"
        rows[7]["observed_at"]=rows[8]["observed_at"]=NOW
        self.assertIsNone(self.result(rows)["cop"]["cop_estimate"])

    def test_defrost_dhw_or_missing_status_not_heating(self):
        for i in (5,6):
            rows=fixture(); rows[i]["raw"]=1
            self.assertIsNone(self.result(rows)["cop"]["heat_output_estimate_w"])
        self.assertIsNone(self.result(fixture()[:5]+fixture()[7:])["cop"]["cop_estimate"])

    def test_unavailable_values_and_unknown_units(self):
        rows=fixture()+[word(7,4,16,123),word(9,4,3,550),word(7,4,12,65535)]
        r=self.result(rows)
        self.assertFalse(any(x["address0"]==16 or x["unit"]==9 for x in r["registers"]))
        self.assertEqual(next(x for x in r["registers"] if x["address0"]==12)["value"],-.1)

    def test_invalid_future_duplicate_and_raw_range_rejected(self):
        for rows in (fixture()+[fixture()[0]], fixture()+[word(7,4,12,True)],
                     fixture()+[word(7,4,12,65536)],fixture()+[word(7,4,12,0,at="2020-01-01T10:01:00Z")]):
            with self.assertRaises(ValueError): self.result(rows)

    def test_candidate_thermal_register_not_compared_across_time(self):
        rows=fixture()+[word(7,4,48,0,4,"2020-01-01T10:00:00Z"),
                        word(7,4,49,3500,4,"2020-01-01T10:00:00Z")]
        self.assertIsNone(self.result(rows)["cop"]["lg_heat_register_w"])
        rows[-1]["observed_at"]=rows[-2]["observed_at"]=T
        r=self.result(rows)
        self.assertEqual(r["cop"]["lg_heat_register_w"],3500)
        self.assertFalse(r["metrics"]["thermal_power_candidate"]["confirmed"])

    def test_same_sample_words_must_also_share_observation_time(self):
        rows=fixture()+[word(7,4,38,1,4),word(7,4,39,2,4,"2020-01-01T10:00:16Z")]
        self.assertIsNone(self.result(rows)["metrics"]["electric_total"])

    def test_absolute_water_temperature_must_be_plausible(self):
        for inlet,outlet in ((64536,64586),(990,1040),(0,50)):
            with self.subTest(inlet=inlet,outlet=outlet):
                rows=fixture()
                rows[1]["raw"],rows[2]["raw"]=outlet,inlet
                r=self.result(rows)
                self.assertIsNone(r["cop"]["heat_output_estimate_w"])
                self.assertIsNone(r["cop"]["cop_estimate"])

    def test_temperature_registers_use_health_display_bounds(self):
        for fc, address, raw, expected in (
                (4, 3, 901, False), (4, 2, 65235, False),
                (3, 2, 901, False), (3, 2, 65535, False),
                (4, 12, 801, False), (4, 12, 64935, False),
                (4, 3, 900, True), (4, 2, 65236, True),
                (3, 2, 0, True), (3, 2, 900, True),
                (4, 12, 800, True), (4, 12, 64936, True)):
            with self.subTest(fc=fc, address=address, raw=raw):
                row = self.result([word(7, fc, address, raw)])["registers"][0]
                self.assertEqual(row["fresh"], expected)
                self.assertEqual(row["raw"], raw)

    def test_implausibly_high_flow_temperature_does_not_produce_heating_cop(self):
        rows = fixture()
        rows[1]["raw"], rows[2]["raw"] = 950, 900
        result = self.result(rows)
        self.assertIsNone(result["cop"]["heat_output_estimate_w"])
        self.assertIsNone(result["cop"]["cop_estimate"])

    def test_cli_preserves_input(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"input.json"
            p.write_text(json.dumps({"as_of":NOW,"registers":fixture()}))
            original=p.read_bytes()
            r=subprocess.run([sys.executable,"-B","-m","JoEnergy.heating_snapshot",str(p),
                              "--heating-unit","7","--meter-unit","8"],capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(json.loads(r.stdout)["cop"]["cop_estimate"],2.32)
            self.assertEqual(p.read_bytes(),original)

if __name__=="__main__":
    unittest.main()
