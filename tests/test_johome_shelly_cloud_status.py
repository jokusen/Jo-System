import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoHome import shelly_cloud_status as c

NOW = 1700000000
IDS = ["EXAMPLE01", "EXAMPLE02", "EXAMPLE03", "EXAMPLE04"]

def row(index=0, age=10):
    return {"id": IDS[index], "gen": "GBLE", "code": "SBHT-203C", "online": 1,
            "status": {"_updated": dt.datetime.fromtimestamp(NOW-age, dt.timezone.utc).isoformat(),
                       "packetid:0": {"id": 0, "pid": 50},
                       "temperature:0": {"tC": 22.7},
                       "humidity:0": {"rh": 34},
                       "devicepower:0": {"battery": {"percent": 100}}}}

def snapshot(rows, ids=IDS):
    return c.analyze({"as_of": NOW, "device_ids": ids, "rows": rows})

class CloudStatusTests(unittest.TestCase):
    def test_metrics_and_time_boundaries(self):
        self.assertIsNone(c._metric(10**400, -40, 125))
        self.assertIsNone(c._metric(True, -40, 125))
        self.assertIsNone(c._metric(float("nan"), -40, 125))
        self.assertEqual(c._metric(6.5, -40, 125), 6.5)

    def test_fractional_stale_age_not_rounded_into_freshness(self):
        stamp = dt.datetime.fromtimestamp(NOW-600.02, dt.timezone.utc).isoformat()
        self.assertEqual(c.cloud_status_update(stamp, now=NOW)[2], "stale")
        self.assertEqual(c.cloud_status_update("2023-11-14 22:13:20", now=NOW)[2], "recent_unverified")
        self.assertEqual(c.cloud_status_update("2023-11-14T22:13:20", now=NOW)[2], "unknown")
        self.assertEqual(c.cloud_status_update("2099-01-01 00:00:00", now=NOW)[2], "invalid_or_future")

    def test_packet_id_types(self):
        self.assertIsNone(c.cloud_packet_id({"id": False, "pid": 23}))
        self.assertIsNone(c.cloud_packet_id({"id": 0.0, "pid": 23}))
        self.assertIsNone(c.cloud_packet_id({"id": 0, "pid": True}))
        self.assertEqual(c.cloud_packet_id({"id": 0, "pid": 255}), 255)

    def test_four_rows_and_identifiers_hidden(self):
        result = snapshot([row(i) for i in range(4)])
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["as_of"], NOW)
        for i, reading in enumerate(result["readings"], 1):
            self.assertEqual(reading["sensor"], f"Sensor {i}")
            self.assertEqual(reading["temperature_c"], 22.7)
            self.assertEqual(reading["humidity_percent"], 34)
            self.assertEqual(reading["battery_percent"], 100)
            self.assertTrue(reading["status_recent"])
            self.assertFalse(reading["physical_sample_time_verified"])
            self.assertIsNone(reading["physical_sample_at"])
        self.assertNotIn("EXAMPLE", json.dumps(result))
        self.assertFalse(result["control_enabled"])

    def test_stale_missing_unknown_and_offline(self):
        bad = row(1)
        bad["status"]["packetid:0"]["pid"] = 999
        offline = row(2)
        offline["online"] = 1.0
        result = snapshot([row(0, 601), bad, offline])
        self.assertEqual(result["readings"][0]["status_quality"], "stale")
        self.assertTrue(all(r["temperature_c"] is None for r in result["readings"]))
        self.assertFalse(result["readings"][2]["online"])
        self.assertEqual(result["readings"][3]["status_quality"], "missing")
        wrong = row()
        wrong["code"] = "UNKNOWN"
        self.assertIsNone(snapshot([wrong])["readings"][0]["temperature_c"])

    def test_invalid_identity_payloads(self):
        for rows, ids in [([row(), row()], IDS), ([dict(row(), id="OTHER00")], IDS),
                          ([dict(row(), id=[])], IDS), ([], [IDS[0], IDS[0]])]:
            with self.subTest(rows=rows, ids=ids), self.assertRaises(ValueError):
                snapshot(rows, ids)

    def test_invalid_reference(self):
        for value in (True, "1700000000", float("nan"), 10**400, -1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                c.analyze({"as_of": value, "device_ids": IDS, "rows": []})

    def test_cli_and_invalid_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"input.json"
            original = json.dumps({"as_of": NOW, "device_ids": IDS, "rows": [row()]})
            path.write_text(original)
            cmd = [sys.executable, "-B", "-m", "JoHome.shelly_cloud_status", str(path)]
            run = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)["readings"][0]["temperature_c"], 22.7)
            self.assertEqual(path.read_text(), original)
            for raw in ('{"as_of":1,"as_of":2}', ' ' * 200001, '{"as_of":NaN}'):
                path.write_text(raw)
                run = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(run.returncode, 2)
                self.assertEqual(run.stdout, "")

if __name__ == "__main__":
    unittest.main()
