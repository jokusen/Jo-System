"""Synthetic closed-loop safety checks for read-only historic heating evidence."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from JoHome.heating_coverage import history_evidence, ROOMS


class ShadowHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "existing.sqlite3"
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("CREATE TABLE samples(ts INTEGER PRIMARY KEY, payload TEXT)")
        self.now = 2_000_000_000

    def put(self, ts, payload):
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("INSERT INTO samples VALUES(?,?)", (ts, json.dumps(payload)))

    def payload(self, ts, *, confirm=False, malformed=False, verified_source=False):
        iso = lambda seconds: datetime.fromtimestamp(seconds, timezone.utc).isoformat()
        return {
            "room_climate": {
                "schema": "joenergy-room-verified-v1" if verified_source else "joenergy-room-cloud-v1",
                "state": "sensor_samples_verified" if verified_source else "cloud_ok_age_unverified",
                "cloud_polled_at": iso(ts + 3),
                "recorded_at": iso(ts + 3),
                "physical_sensor_at": iso(ts - 4) if confirm else None,
                "sample_age_confirmed": confirm,
                "rooms": {name: {"online": True, "temperature_c": 21.0,
                         "quality": "sensor_timestamp_verified" if confirm else "cloud_polled_age_unverified",
                         "physical_sample_fresh": confirm,
                         **({"physical_sample_at": iso(ts - 5)} if confirm and not malformed else {})}
                         for name in ROOMS},
            },
            "joenergy": {"7": {"fresh": True, "temperatures": {
                name: {"value_c": 36., "observed_at": ts-2}
                for name in ("flow_c", "return_c", "outdoor_c", "heating_target_c")
            }}},
        }

    def test_fourteen_day_cloud_poll_never_valid_sensor_sample(self):
        for d in range(14):
            self.put(self.now - d*86400 - 90, self.payload(self.now - d*86400 - 90))
        before = self.db.read_bytes()
        report = history_evidence(db=self.db, heating_key='7', now=self.now)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(report["lg_valid_days"], 14)
        self.assertEqual(report["room_cloud_days"]["wohnzimmer"], 14)
        self.assertEqual(report["room_verified_days"]["wohnzimmer"], 0)
        self.assertIsNone(report["recommended_shift_k"])
        self.assertFalse(report["control_enabled"])
        self.assertIn("Physisch datierte", " ".join(report["blocking_reasons"]))

    def test_forged_global_sensor_time_is_never_individual_evidence(self):
        self.put(self.now-100, self.payload(self.now-100, confirm=True, malformed=True))
        r = history_evidence(db=self.db, heating_key='7', now=self.now)
        self.assertTrue(r["room_cloud_days"]["wohnzimmer"])
        self.assertFalse(r["room_verified_days"]["wohnzimmer"])

    def test_contradictory_cloud_quality_flags_never_claim_physical_sample(self):
        self.put(self.now-100, self.payload(self.now-100, confirm=True))
        r = history_evidence(db=self.db, heating_key='7', now=self.now)
        self.assertEqual(r["room_cloud_days"]["wohnzimmer"], 1)
        self.assertEqual(r["room_verified_days"]["wohnzimmer"], 0)

    def test_versioned_verified_source_must_have_individual_timestamps(self):
        self.put(self.now-100, self.payload(
            self.now-100, confirm=True, verified_source=True))
        r = history_evidence(db=self.db, heating_key='7', now=self.now)
        self.assertEqual(r["room_verified_days"]["wohnzimmer"], 1)
        self.assertEqual(r["room_cloud_days"]["wohnzimmer"], 0)
        self.assertEqual(r["status"], "BLOCKED")
        self.assertIsNone(r["recommended_shift_k"])

    def test_future_verified_source_without_per_sensor_stamp_is_not_verified(self):
        self.put(self.now-100, self.payload(
            self.now-100, confirm=True, verified_source=True, malformed=True))
        r = history_evidence(db=self.db, heating_key='7', now=self.now)
        self.assertEqual(r["room_verified_days"]["wohnzimmer"], 0)

    def test_incomplete_and_stale_records_remain_blocked(self):
        t = self.now - 200
        x = self.payload(t)
        x["room_climate"]["rooms"]["wohnzimmer"]["temperature_c"] = float("nan")
        x["room_climate"]["rooms"]["kinderzimmer"]["online"] = False
        x["joenergy"]["7"]["fresh"] = False
        self.put(t, x)
        r = history_evidence(db=self.db, heating_key='7', now=self.now)
        self.assertEqual(r["lg_valid_days"], 0)
        self.assertEqual(r["room_cloud_days"]["wohnzimmer"], 0)
        self.assertEqual(r["room_cloud_days"]["kinderzimmer"], 0)
        self.assertTrue(r["blocking_reasons"])

    def test_missing_or_invalid_db_never_created(self):
        missing = self.db.with_name("missing.sqlite3")
        r = history_evidence(db=missing, heating_key='7', now=self.now)
        self.assertEqual(r["status"], "BLOCKED")
        self.assertFalse(missing.exists())

    def test_cloud_event_crosses_day_and_end_boundary(self):
        day_start = self.now - 86400
        # The poll is in the next 24h bucket; a separate poll just outside
        # the end must not add another day.
        self.put(day_start - 1, self.payload(day_start - 1))
        self.put(self.now - 1, self.payload(self.now - 1))
        r = history_evidence(db=self.db, heating_key='7', now=self.now)
        self.assertEqual(r["room_cloud_days"]["wohnzimmer"], 1)
        self.assertEqual(r["lg_valid_days"], 2)

    def test_cloud_poll_after_start_boundary_counts(self):
        start = self.now - 14 * 86400
        self.put(start - 1, self.payload(start - 1))
        r = history_evidence(db=self.db, heating_key='7', now=self.now)
        self.assertEqual(r["room_cloud_days"]["wohnzimmer"], 1)
        self.assertEqual(r["lg_valid_days"], 0)

    def test_invalid_metric_ranges_do_not_create_covered_days(self):
        for index,(name,value) in enumerate((("flow_c",-31),("return_c",-31),("outdoor_c",81))):
            t=self.now-100-index*86400
            payload=self.payload(t)
            payload["joenergy"]["7"]["temperatures"][name]["value_c"]=value
            self.put(t,payload)
        t=self.now-100-3*86400
        payload=self.payload(t)
        for name,value in (("flow_c",0),("return_c",-30),("outdoor_c",-60)):
            payload["joenergy"]["7"]["temperatures"][name]["value_c"]=value
        self.put(t,payload)
        r=history_evidence(db=self.db,heating_key="7",now=self.now)
        self.assertEqual(r["lg_valid_days"],1)
        self.assertEqual(r["room_cloud_days"]["wohnzimmer"],4)
        self.assertFalse(r["control_enabled"])

    def test_room_evidence_uses_same_bounds_as_history_writer(self):
        for day, indoor, outdoor in ((1,-30,-40),(2,-31,65),(3,56,66),(4,55,0)):
            for offset, verified in ((0,False),(100,True)):
                ts=self.now-day*86400+60+offset
                payload=self.payload(ts,confirm=verified,verified_source=verified)
                for name,reading in payload["room_climate"]["rooms"].items():
                    reading["temperature_c"]=outdoor if name=="draußen" else indoor
                self.put(ts,payload)
        result=history_evidence(db=self.db,heating_key="7",now=self.now)
        for key in ("room_cloud_days","room_verified_days"):
            with self.subTest(key=key):
                self.assertEqual(result[key],{name:3 if name=="draußen" else 2 for name in ROOMS})
        self.assertFalse(result["control_enabled"])

    def test_missing_outdoor_or_mixed_day_triple_not_valid(self):
        day_start = self.now - 86400
        t = day_start + 1
        payload = self.payload(t)
        payload["joenergy"]["7"]["temperatures"]["outdoor_c"]["observed_at"] = t
        self.put(t, payload)
        t = self.now - 100
        payload = self.payload(t)
        del payload["joenergy"]["7"]["temperatures"]["outdoor_c"]
        self.put(t, payload)
        r = history_evidence(db=self.db, heating_key='7', now=self.now)
        self.assertEqual(r["lg_valid_days"], 0)

    def test_sidecar_key_and_huge_temperature(self):
        t = self.now-100
        payload = self.payload(t)
        payload["room_climate"]["rooms"]["wohnzimmer"]["temperature_c"] = 10**400
        self.put(t,payload)
        r=history_evidence(db=self.db, heating_key='7', now=self.now)
        self.assertTrue(r["archive_readable"])
        self.assertEqual(r["room_cloud_days"]["wohnzimmer"],0)
        self.assertEqual(r["room_cloud_days"]["badezimmer"],1)
        before=self.db.read_bytes()
        wal=self.db.with_name(self.db.name+"-wal")
        wal.write_bytes(b"synthetic pending journal")
        self.assertFalse(history_evidence(db=self.db, heating_key='7', now=self.now)["archive_readable"])
        self.assertEqual(before,self.db.read_bytes())
        self.assertEqual(wal.read_bytes(),b"synthetic pending journal")
        with self.assertRaises(ValueError):
            history_evidence(db=self.db, heating_key='7.*', now=self.now)

    def test_trailing_rows_count_only_actual_in_window_timestamps(self):
        iso=lambda t:datetime.fromtimestamp(t,timezone.utc).isoformat()
        # A later row contains a valid passive observation just before cutoff;
        # its cloud poll is after cutoff and must not be counted.
        self.put(self.now,self.payload(self.now))
        r=history_evidence(db=self.db,heating_key='7',now=self.now)
        self.assertEqual(r["lg_valid_days"],1)
        self.assertEqual(r["room_cloud_days"]["wohnzimmer"],0)
        # A later Health row can describe an earlier cloud poll.
        ts=self.now+10
        x=self.payload(ts)
        x["room_climate"]["cloud_polled_at"]=iso(self.now-2)
        self.put(ts,x)
        # A later verified record may contain an in-window physical timestamp.
        ts=self.now+100
        x=self.payload(ts,confirm=True,verified_source=True)
        for reading in x["room_climate"]["rooms"].values():
            reading["physical_sample_at"]=iso(self.now-5)
        self.put(ts,x)
        r=history_evidence(db=self.db,heating_key='7',now=self.now)
        self.assertEqual(r["room_cloud_days"]["wohnzimmer"],1)
        self.assertEqual(r["room_verified_days"]["wohnzimmer"],1)
        self.assertEqual(r["lg_valid_days"],1)
        self.assertFalse(r["control_enabled"])

    def test_row_limit_no_partial_counts_and_selected_key_only(self):
        from unittest.mock import patch
        from JoHome import heating_coverage as coverage
        for offset in (-100,-200):
            self.put(self.now+offset,self.payload(self.now+offset))
        self.assertEqual(history_evidence(db=self.db,heating_key='8',now=self.now)["lg_valid_days"],0)
        with patch.object(coverage,"MAX_ROWS",1):
            report=history_evidence(db=self.db,heating_key='7',now=self.now)
        self.assertFalse(report["archive_readable"])
        self.assertEqual(report["lg_valid_days"],0)
        self.assertEqual(report["room_cloud_days"]["wohnzimmer"],0)

    def test_shared_read_only_connection_counts_local_and_cloud_separately(self):
        from JoHome import heating_coverage as coverage
        ts=self.now-100
        x=self.payload(ts)
        iso=lambda t:datetime.fromtimestamp(t,timezone.utc).isoformat()
        x["room_climate_local"]={"schema":"joenergy-room-local-v1","state":"local_ok_age_unverified",
            "recorded_at":iso(ts),"local_polled_at":iso(ts),"sample_age_confirmed":False,"physical_sensor_at":None,
            "rooms":{name:{"online":True,"quality":"gateway_recent_unverified","physical_sample_at":None,
                "physical_sample_fresh":False,"gateway_received_at":iso(ts-5),"temperature_c":20} for name in ROOMS}}
        self.put(ts,x)
        archive=history_evidence(db=self.db,heating_key="7",now=self.now)
        before=self.db.read_bytes()
        with closing(sqlite3.connect(self.db.as_uri()+"?mode=ro",uri=True)) as reader:
            reader.execute("PRAGMA query_only=ON")
            reader.execute("PRAGMA trusted_schema=OFF")
            report=coverage.history_evidence_from_connection(reader,heating_key="7",now=self.now)
            self.assertEqual(report,archive)
            self.assertEqual(reader.execute("SELECT COUNT(*) FROM samples").fetchone()[0],1)
        self.assertEqual(self.db.read_bytes(),before)
        self.assertEqual(report["room_local_gateway_days"],dict.fromkeys(ROOMS,1))
        self.assertEqual(report["room_verified_days"],dict.fromkeys(ROOMS,0))
        self.assertFalse(report["control_enabled"])
        self.assertIsNone(report["recommended_shift_k"])

    def test_existing_wal_reader_sees_committed_not_uncommitted_rows(self):
        from JoHome import heating_coverage as coverage
        with closing(sqlite3.connect(self.db)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
            ts=self.now-100
            writer.execute("INSERT INTO samples VALUES(?,?)",(ts,json.dumps(self.payload(ts))))
            writer.commit()
            second=ts-86400
            writer.execute("INSERT INTO samples VALUES(?,?)",(second,json.dumps(self.payload(second))))
            with closing(sqlite3.connect(self.db.as_uri()+"?mode=ro",uri=True)) as reader:
                reader.execute("PRAGMA query_only=ON")
                reader.execute("PRAGMA trusted_schema=OFF")
                report=coverage.history_evidence_from_connection(reader,heating_key="7",now=self.now)
                self.assertEqual(report["lg_valid_days"],1)
                self.assertEqual(report["room_cloud_days"]["wohnzimmer"],1)
                self.assertFalse(reader.in_transaction)
                writer.commit()
                report=coverage.history_evidence_from_connection(reader,heating_key="7",now=self.now)
                self.assertEqual(report["lg_valid_days"],2)
                self.assertEqual(report["room_cloud_days"]["wohnzimmer"],2)
                self.assertFalse(report["control_enabled"])
            self.assertFalse(history_evidence(db=self.db,heating_key="7",now=self.now)["archive_readable"])

    def test_connection_requires_readonly_query_contract_and_does_not_change_connection(self):
        from JoHome import heating_coverage as coverage
        with closing(sqlite3.connect(self.db)) as reader:
            reader.execute("PRAGMA trusted_schema=OFF")
            report=coverage.history_evidence_from_connection(reader,heating_key="7",now=self.now)
            self.assertFalse(report["archive_readable"])
            self.assertEqual(reader.execute("PRAGMA query_only").fetchone()[0],0)
            reader.execute("PRAGMA query_only=ON")
            reader.execute("PRAGMA trusted_schema=ON")
            report=coverage.history_evidence_from_connection(reader,heating_key="7",now=self.now)
            self.assertFalse(report["archive_readable"])
            self.assertEqual(reader.execute("PRAGMA trusted_schema").fetchone()[0],1)

    def test_cli_explicit_key_and_no_write(self):
        import subprocess
        import sys
        t = self.now - 100
        self.put(t,self.payload(t))
        before=self.db.read_bytes()
        r=subprocess.run([sys.executable,'-B','-m','JoHome.heating_coverage',
            str(self.db),'--heating-key','7','--at',str(self.now)],
            capture_output=True,text=True,check=True)
        report=json.loads(r.stdout)
        self.assertTrue(report["archive_readable"])
        self.assertEqual(report["lg_valid_days"],1)
        self.assertFalse(report["control_enabled"])
        self.assertIsNone(report["recommended_shift_k"])
        self.assertEqual(before,self.db.read_bytes())
        self.assertEqual(list(self.db.parent.iterdir()),[self.db])
