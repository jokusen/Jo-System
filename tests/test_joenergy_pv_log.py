import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


def record(minute, watts):
    return {"observed_at_utc": f"2026-01-01T10:{minute:02d}:00Z", "ac_power_w": watts}


class PVLogTest(unittest.TestCase):
    def run_log(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "pv.jsonl"
            log.write_text(text, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", "-m", "JoEnergy.pv_log", str(log)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(log.read_text(encoding="utf-8"), text)
            return result

    def test_null_zero_and_peak_are_separate(self):
        rows = [record(0, None), record(15, 0), record(30, 42.5), record(45, None)]
        result = self.run_log("\n".join(map(json.dumps, rows)) + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["records"], report["valid"], report["missing"], report["zero_w"]), (4, 2, 2, 1))
        self.assertEqual(report["peak_w"], 42.5)
        self.assertEqual(report["last_valid_utc"], "2026-01-01T10:30:00Z")

    def test_only_missing_does_not_invent_peak(self):
        result = self.run_log(json.dumps(record(0, None)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(json.loads(result.stdout)["peak_w"])

    def test_invalid_rows_abort_without_partial_report(self):
        bad_rows = [
            "{kaputt", json.dumps(record(15, True)), json.dumps(record(15, -1)),
            json.dumps(record(15, float("inf"))), '{"observed_at_utc": "2026-01-01T10:15:00Z"}',
            '{"observed_at_utc": "2026-01-01T10:15:00", "ac_power_w": 1}',
            json.dumps(record(0, 1)),
        ]
        for row in bad_rows:
            with self.subTest(row=row):
                result = self.run_log(json.dumps(record(0, 0)) + "\n" + row)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("Zeile 2", result.stderr)

    def test_journal_contradictions_abort_instead_of_inflating_peak(self):
        def journal(minute, watts):
            return record(minute,watts) | dict(schema="joenergy.pv-ac/v1",read_only=True,
                sample_period_seconds=900,online=watts is not None)
        valid=journal(0,0)
        base=journal(15,100)
        bad_rows=[dict(base,online=False),dict(base,ac_power_w=None),dict(base,online="true"),
                  dict(base,read_only=False),dict(base,sample_period_seconds=60),
                  dict(base,ac_power_w=1201),dict(base,schema="unknown"),
                  {k:v for k,v in base.items() if k!="sample_period_seconds"}]
        for row in bad_rows:
            with self.subTest(row=row):
                r=self.run_log(json.dumps(valid)+"\n"+json.dumps(row))
                self.assertEqual(r.returncode,2)
                self.assertEqual(r.stdout,"")
                self.assertIn("Zeile 2",r.stderr)

    def test_modern_exports_keep_single_source_and_true_zero(self):
        def export(minute,watts,source="fixture"):
            return record(minute,watts) | dict(schema="joenergy.pv-ac/v1",
                online=watts is not None,source_id=source,measurement="ac_generation")
        first=export(0,0);gap=export(15,None)
        self.assertEqual(json.loads(self.run_log("\n".join(map(json.dumps,[first,gap]))).stdout)["zero_w"],1)
        for second in (export(15,999,"other"),dict(export(15,999),online=False),
                       dict(export(15,999),measurement="grid"),dict(export(15,999),sample_period_seconds=True),
                       record(15,999),dict(export(15,999),ac_power_w=100001)):
            with self.subTest(second=second):
                r=self.run_log(json.dumps(first)+"\n"+json.dumps(second))
                self.assertEqual(r.returncode,2)
                self.assertEqual(r.stdout,"")

    def test_duplicate_json_keys_not_silently_overwritten(self):
        row='{"observed_at_utc":"2026-01-01T10:00:00Z","ac_power_w":0,"ac_power_w":999}'
        result=self.run_log(row)
        self.assertEqual(result.returncode,2)
        self.assertEqual(result.stdout,"")


if __name__ == "__main__":
    unittest.main()
