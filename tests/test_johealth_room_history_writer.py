# SPDX-License-Identifier: EUPL-1.2
"""Offline tests: no keys, sensor identifiers, or heat-pump writes."""
import json,sqlite3,tempfile,unittest
from pathlib import Path
from JoHome.temperature_history import temperature_history
from datetime import datetime,timezone
from JoHealth import room_history_writer as m

NAMES=("wohnzimmer","kinderzimmer","badezimmer","draußen")
def sample(t):
    return {"state":"ok","last_cloud_poll":datetime.fromtimestamp(t,timezone.utc).isoformat(),
       "auth_key":"secret-example","readings":[{"label":n,"id_suffix":"999999","online":True,
        "temperature_c":22,"humidity_percent":45,"battery_percent":100} for n in NAMES]}

class RoomCloudTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY,val TEXT)")
    def test_all_four_are_labeled_unknown_sample_age(self):
        x=m.normalize(sample(1000),1000)
        self.assertEqual(x["state"],"cloud_ok_age_unverified")
        self.assertEqual(set(x["rooms"]),set(NAMES))
        self.assertFalse(x["sample_age_confirmed"])
        self.assertIsNone(x["physical_sensor_at"])
        self.assertFalse(any(y["physical_sample_fresh"] for y in x["rooms"].values()))
        self.assertNotIn("secret-example",json.dumps(x))
        self.assertNotIn("999999",json.dumps(x))
    def test_300s_interval_and_duplicates(self):
        self.assertEqual(m.collect(self.db,1000,lambda:sample(1000))["state"],"cloud_ok_age_unverified")
        self.assertEqual(m.collect(self.db,1299,lambda:sample(1299))["state"],"not_due")
        self.assertEqual(m.collect(self.db,1300,lambda:sample(1000))["state"],"repeated_poll")
        self.assertEqual(m.collect(self.db,1600,lambda:sample(1600))["state"],"cloud_ok_age_unverified")
    def test_not_due_never_calls_reader(self):
        m.collect(self.db,1000,lambda:sample(1000))
        def unexpected():
            self.fail("reader called before interval")
        self.assertEqual(m.collect(self.db,1001,unexpected)["state"],"not_due")

    def test_existing_read_only_temperature_history_accepts_written_rows(self):
        now=1700000000
        self.db.execute("CREATE TABLE samples (ts INTEGER PRIMARY KEY,payload TEXT)")
        for t in (now-600,now-540,now-300):
            result=m.collect(self.db,t,lambda:sample(t))
            self.db.execute("INSERT INTO samples VALUES (?,?)",
                            (t,json.dumps({"room_climate":result})))
        self.db.commit()
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"copy.sqlite3"
            with sqlite3.connect(path) as copy:
                self.db.backup(copy)
            result=temperature_history("6h",db=path,heating_key="17",now=now)
        self.assertEqual(result["rooms_time_basis"],"cloud_poll")
        self.assertIsNone(result["rooms_physical_sensor_at"])
        self.assertEqual(result["series"]["wohnzimmer"],
                         [[now-600,22],[now-300,22]])

    def test_failure_hides_exception_and_readings(self):
        def broken():raise OSError("auth_key=secret-example")
        out=m.collect(self.db,1000,broken)
        self.assertEqual(out["state"],"unavailable")
        self.assertEqual(out["rooms"],{})
        self.assertNotIn("secret-example",json.dumps(out))
    def test_valid_cloud_reply_after_poll_start_is_accepted(self):
        result=m.collect(self.db,1000,lambda:sample(1001),clock=lambda:1001.5)
        self.assertEqual(result["state"],"cloud_ok_age_unverified")
        self.assertEqual(len(result["rooms"]),4)

    def test_no_configuration_disables_poll(self):
        self.assertIsNone(m.collect(self.db,1000))
        self.assertEqual(self.db.execute("SELECT count(*) FROM meta").fetchone()[0],0)
    def test_future_old_and_missing_poll_times(self):
        self.assertEqual(m.normalize(sample(800),1000)["state"],"cloud_ok_age_unverified")
        self.assertEqual(m.normalize(sample(300),1000)["state"],"invalid_poll_time")
        self.assertEqual(m.normalize(sample(1100),1000)["state"],"invalid_poll_time")
    def test_offline_partial_unknown_labels(self):
        x=sample(1000)
        x["readings"][0]["online"]=False
        self.assertEqual(m.normalize(x,1000)["state"],"partial")
        self.assertIsNone(m.normalize(x,1000)["rooms"]["wohnzimmer"]["temperature_c"])
        x["readings"][1]["label"]="untrusted"
        self.assertEqual(m.normalize(x,1000)["state"],"invalid_room")
    def test_invalid_numeric_fail_closed(self):
        x=sample(1000)
        x["readings"][0]["temperature_c"]=float("nan")
        self.assertEqual(m.normalize(x,1000)["state"],"partial")
    def test_huge_integer_becomes_individual_missing_value(self):
        x=sample(1000)
        x["readings"][0]["temperature_c"]=10**400
        result=m.normalize(x,1000)
        self.assertEqual(result["state"],"partial")
        self.assertIsNone(result["rooms"]["wohnzimmer"]["temperature_c"])
        self.assertEqual(result["rooms"]["badezimmer"]["temperature_c"],22)

    def test_clock_rollback_does_not_stall(self):
        m.collect(self.db,1000,lambda:sample(1000))
        self.assertIsNotNone(m.collect(self.db,800,lambda:sample(800)))

if __name__=="__main__":unittest.main()
