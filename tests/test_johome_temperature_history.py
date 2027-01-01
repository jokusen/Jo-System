"""Portable history contract using only synthetic temporary SQLite."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from JoHome import temperature_history as archive


class TemperatureHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "history # test.sqlite3"
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("CREATE TABLE samples (ts INTEGER PRIMARY KEY, payload TEXT)")
        self.now = 1000000

    def insert(self, offset, payload):
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("INSERT INTO samples VALUES (?, ?)",
                               (self.now + offset, json.dumps(payload)))

    def test_legacy_data_gaps_and_distinct_source_timestamps(self):
        self.insert(-700, {"joenergy": {"7": {"fresh": True}}})
        self.insert(-600, {
            "joenergy": {"7": {"temperatures": {
                "flow_c": {"value_c": 38.5, "observed_at": self.now - 602.5},
                "return_c": {"value_c": 32, "observed_at": self.now - 700},
                "raw": {"value_c": 33, "observed_at": self.now - 601},
            }}},
            "room_climate": {
                "schema": "joenergy-room-cloud-v1", "state": "partial",
                "cloud_polled_at": "1970-01-12T13:36:42.250000+00:00",
                "rooms": {"wohnzimmer": {"online": True, "temperature_c": 21.8},
                          "kinderzimmer": {"online": False, "temperature_c": 19}},
                "private": "never returned",
            },
        })
        not_due = {"schema": "joenergy-room-cloud-v1", "state": "not_due"}
        self.insert(-540, {"joenergy": {"7": {"temperatures": {}}}, "room_climate": not_due})
        self.insert(-480, {"joenergy": {"7": {"temperatures": {
            "flow_c": {"value_c": 40, "observed_at": self.now - 481},
        }}}, "room_climate": not_due})
        self.insert(-300, {"room_climate": {
            "schema": "joenergy-room-cloud-v1", "state": "unavailable",
        }})
        before = self.db.read_bytes()
        history = archive.temperature_history("6h", db=self.db, heating_key="7", now=self.now)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(history["series"]["flow_c"], [
            [self.now - 602.5, 38.5], [self.now - 540, None],
            [self.now - 481, 40], [self.now - 300, None]])
        self.assertEqual(history["series"]["return_c"], [])
        self.assertEqual(history["series"]["kinderzimmer"], [])
        self.assertEqual(history["series"]["wohnzimmer"], [
            [self.now - 597.75, 21.8], [self.now - 300, None]])
        self.assertNotIn("never returned", json.dumps(history))
        self.assertNotIn("raw", history["series"])
        self.assertIsNone(history["rooms_physical_sensor_at"])

    def test_absent_sources_are_gaps_but_scheduled_room_wait_is_not(self):
        from datetime import datetime, timezone
        for offset in (-600, -540, -480):
            self.insert(offset, {
                "joenergy": {"7": {"temperatures": {
                    "flow_c": {"value_c": 38, "observed_at": self.now + offset},
                }}},
                "room_climate": {
                    "schema": "joenergy-room-cloud-v1", "state": "partial",
                    "cloud_polled_at": datetime.fromtimestamp(self.now + offset, timezone.utc).isoformat(),
                    "rooms": {"wohnzimmer": {"online": True, "temperature_c": 21}},
                },
            })
        self.insert(-570, {"room_climate": {"schema": "joenergy-room-cloud-v1", "state": "not_due"}})
        self.insert(-510, {})
        series = archive.temperature_history("6h", db=self.db, heating_key="7", now=self.now)["series"]
        self.assertIn([self.now - 570, None], series["flow_c"])
        self.assertNotIn([self.now - 570, None], series["wohnzimmer"])
        self.assertIn([self.now - 510, None], series["flow_c"])
        self.assertIn([self.now - 510, None], series["wohnzimmer"])

    def test_cloud_poll_after_first_window_boundary_is_included(self):
        from datetime import datetime, timezone
        start = self.now - 21600
        self.insert(-21601, {"room_climate": {
            "schema": "joenergy-room-cloud-v1", "state": "partial",
            "cloud_polled_at": datetime.fromtimestamp(start + 1, timezone.utc).isoformat(),
            "rooms": {"wohnzimmer": {"online": True, "temperature_c": 21.8}},
        }})
        result = archive.temperature_history("6h", db=self.db, heating_key="7", now=self.now)
        self.assertEqual(result["series"]["wohnzimmer"], [[start + 1, 21.8]])

    def test_temperature_fields_use_writer_bounds_and_explicit_freshness(self):
        for offset, readings, fresh in (
            (-600, {"flow_c": 0, "return_c": -30,"heating_target_c": 0,"outdoor_c": -60}, True),
            (-540, {"flow_c": -31,"return_c": -31,"heating_target_c": -1,"outdoor_c": 81}, True),
            (-480, {"flow_c": 40,"return_c": 35,"heating_target_c": 40,"outdoor_c": 10}, False),
            (-420, {"flow_c": 40,"return_c": 35,"heating_target_c": 40,"outdoor_c": 10}, "yes"),
            (-360, {"flow_c": 90,"return_c": 90,"heating_target_c": 90,"outdoor_c": 80}, True),
        ):
            self.insert(offset, {"joenergy":{"7":{"fresh":fresh,"temperatures":{
                name:{"value_c":v,"observed_at":self.now+offset} for name,v in readings.items()
            }}}})
        series=archive.temperature_history("6h",db=self.db,heating_key="7",now=self.now)["series"]
        for name, low, high in (("flow_c",0,90),("return_c",-30,90),
                                ("heating_target_c",0,90),("outdoor_c",-60,80)):
            with self.subTest(name=name):
                self.assertEqual(series[name],[[self.now-600,low],
                    [self.now-540,None],[self.now-360,high]])

    def test_room_series_respects_existing_writer_indoor_outdoor_bounds(self):
        from datetime import datetime, timezone
        from JoHealth.room_history_writer import ROOMS
        for offset, indoor, outdoor in ((-900,-30,-40),(-600,-31,65),
                                        (-300,56,66),(-60,55,0)):
            self.insert(offset, {"room_climate":{
                "schema":"joenergy-room-cloud-v1","state":"partial",
                "cloud_polled_at":datetime.fromtimestamp(self.now+offset,timezone.utc).isoformat(),
                "rooms":{name:{"online":True,"temperature_c":outdoor if name=="draußen" else indoor}
                         for name in ROOMS}}})
        series=archive.temperature_history("6h",db=self.db,heating_key="7",now=self.now)["series"]
        for name in ROOMS:
            expected=([[self.now-900,-40],[self.now-600,65],[self.now-300,None],[self.now-60,0]]
                      if name=="draußen" else
                      [[self.now-900,-30],[self.now-600,None],[self.now-60,55]])
            with self.subTest(name=name):
                self.assertEqual(series[name],expected)

    def test_window_bounds_and_database_unavailable(self):
        self.insert(-100000, {"joenergy": {"7": {"temperatures": {
            "flow_c": {"value_c": 38, "observed_at": self.now - 100000},
        }}}})
        for span, count in (("6h", 0), ("24h", 0), ("7d", 1)):
            history = archive.temperature_history(span, db=self.db, heating_key="7", now=self.now)
            self.assertEqual(len(history["series"]["flow_c"]), count)
        missing = self.db.with_name("absent")
        with self.assertRaises(RuntimeError):
            archive.temperature_history("6h", db=missing, heating_key="7", now=self.now)
        self.assertFalse(missing.exists())


    def test_cli_explicit_copy_selection_and_no_source_mutation(self):
        import subprocess
        import sys
        from datetime import datetime
        base = Path(__file__).resolve().parents[1]
        self.insert(-2, {"joenergy": {"7":{"temperatures":{"flow_c":{
            "value_c":35, "observed_at":self.now-3}}},
            "8":{"temperatures":{"flow_c":{"value_c":45,"observed_at":self.now-3}}}}})
        before = self.db.read_bytes()
        result = subprocess.run([sys.executable, "-m", "JoHome.temperature_history",
                                 str(self.db), "--heating-key", "8", "--window", "6h",
                                 "--at", str(self.now)], cwd=base, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["series"]["flow_c"], [[self.now-3,45]])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(list(self.db.parent.iterdir()), [self.db])

    def test_refuse_journal_sidecars_and_invalid_key(self):
        wal = self.db.with_name(self.db.name+"-wal")
        wal.write_bytes(b"synthetic pending journal")
        with self.assertRaises((ValueError, RuntimeError)):
            archive.temperature_history("6h", db=self.db, heating_key="7", now=self.now)
        self.assertEqual(wal.read_bytes(), b"synthetic pending journal")
        wal.unlink()
        for key in ("", "7.*", "7\".foo"):
            with self.assertRaises(ValueError):
                archive.temperature_history("6h", db=self.db, heating_key=key, now=self.now)

    def test_row_limit_does_not_return_partial_result(self):
        self.insert(-1, {})
        self.insert(0, {})
        with patch.object(archive, "MAX_ROWS", 1):
            with self.assertRaisesRegex(RuntimeError, "History limit"):
                archive.temperature_history("6h", db=self.db, heating_key="7", now=self.now)
