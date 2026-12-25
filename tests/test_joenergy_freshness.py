import unittest


def good(now):
    return {"fresh":True,"observed_at":now-2,"reason":"current"}


def bad(now):
    return {"fresh":False,"observed_at":now-100,"reason":"stale"}


class FreshnessTests(unittest.TestCase):
    def step(self,now,observation,prev=None,source="example-a"):
        try:
            from JoEnergy.freshness import transition
        except ModuleNotFoundError:
            self.fail("transition not implemented")
        return transition(source,now,observation,previous=prev)

    def test_loss_only_after_observed_debounce(self):
        a=self.step(1000,bad(1000))
        self.assertEqual(a["phase"],"pending")
        b=self.step(1059,bad(1059),a["state"])
        self.assertIsNone(b["event"])
        c=self.step(1060,bad(1060),b["state"])
        self.assertEqual(c["event"],"data_lost")
        d=self.step(1120,bad(1120),c["state"])
        self.assertTrue(d["alarm_active"])
        self.assertIsNone(d["event"])

    def test_monitor_downtime_does_not_confirm_loss(self):
        a=self.step(1000,bad(1000))
        b=self.step(2000,bad(2000),a["state"])
        self.assertEqual(b["phase"],"pending")
        self.assertFalse(b["alarm_active"])
        self.assertIsNone(b["event"])
        self.assertEqual(self.step(2060,bad(2060),b["state"])["event"],"data_lost")

    def alarm(self):
        a=self.step(1000,bad(1000))
        return self.step(1060,bad(1060),a["state"])["state"]

    def test_recovery_not_across_downtime(self):
        a=self.step(1120,good(1120),self.alarm())
        b=self.step(2000,good(2000),a["state"])
        self.assertTrue(b["alarm_active"])
        self.assertEqual(b["phase"],"recovering")
        self.assertEqual(self.step(2060,good(2060),b["state"])["event"],"data_restored")

    def test_short_gap_and_interrupted_recovery(self):
        a=self.step(1000,bad(1000))
        b=self.step(1060,good(1060),a["state"])
        self.assertEqual(b["phase"],"healthy")
        self.assertIsNone(b["event"])
        a=self.step(1120,good(1120),self.alarm())
        b=self.step(1180,bad(1180),a["state"])
        c=self.step(1240,good(1240),b["state"])
        self.assertEqual(c["phase"],"recovering")
        self.assertIsNone(c["event"])

    def test_decoder_unavailable_is_unknown_not_confirmed_device_loss(self):
        unknown={"fresh":False,"observed_at":None,"reason":"decoder_unavailable"}
        a=self.step(1000,bad(1000))
        b=self.step(1060,unknown,a["state"])
        self.assertEqual(b["phase"],"unknown")
        self.assertFalse(b["alarm_active"])
        self.assertIsNone(b["event"])
        c=self.step(1120,bad(1120),b["state"])
        self.assertEqual(c["phase"],"pending")

    def test_unknown_keeps_previous_alarm(self):
        a=self.step(1120,None,self.alarm())
        self.assertEqual(a["phase"],"unknown")
        self.assertTrue(a["alarm_active"])
        self.assertIsNone(a["event"])

    def test_backward_time_restarts_pending(self):
        a=self.step(1000,bad(1000))
        b=self.step(900,bad(900),a["state"])
        self.assertIsNone(b["event"])
        self.assertEqual(b["phase"],"pending")
        self.assertEqual(self.step(960,bad(960),b["state"])["event"],"data_lost")

    def test_future_or_invalid_observations_never_healthy(self):
        for obs in ({"fresh":True,"observed_at":1001,"reason":"current"},
                    {"fresh":True,"observed_at":True,"reason":"current"},
                    {"fresh":True,"observed_at":10**500,"reason":"current"},
                    {"fresh":False,"observed_at":None,"reason":"stale"},
                    {"fresh":False,"observed_at":998,"reason":"stale"},
                    {"fresh":True,"observed_at":998,"reason":"missing"}):
            self.assertEqual(self.step(1000,obs)["phase"],"unknown")

    def test_out_of_order_fresh_sample_interrupts_recovery(self):
        a=self.step(1120,good(1120),self.alarm())
        b=self.step(1140,{"fresh":True,"observed_at":1117,"reason":"current"},a["state"])
        self.assertEqual(b["phase"],"unknown")
        c=self.step(1180,good(1180),b["state"])
        self.assertTrue(c["alarm_active"])
        self.assertIsNone(c["event"])

    def test_repeated_fresh_sample_does_not_clear_alarm(self):
        a=self.step(1120,good(1120),self.alarm())
        b=self.step(1150,good(1120),a["state"])
        self.assertTrue(b["alarm_active"])
        c=self.step(1180,good(1120),b["state"])
        self.assertEqual(c["phase"],"unknown")
        self.assertTrue(c["alarm_active"])

    def test_no_cross_source_state_or_corrupt_state(self):
        a=self.step(1000,bad(1000))
        with self.assertRaises(ValueError):
            self.step(1060,bad(1060),a["state"],source="example-b")
        with self.assertRaises(ValueError):
            self.step(1060,bad(1060),{**a["state"],"pending_at":9999})

    def test_explicit_missing_is_distinct_from_unknown(self):
        missing={"fresh":False,"observed_at":None,"reason":"missing"}
        a=self.step(1000,missing)
        self.assertEqual(a["phase"],"pending")
        self.assertEqual(self.step(1060,missing,a["state"])["event"],"data_lost")

    def test_stale_meter_timestamp_is_evidence_but_invalid_recent_is_not(self):
        stale={"fresh":False,"observed_at":900,"reason":"stale_or_invalid"}
        self.assertEqual(self.step(1000,stale)["phase"],"pending")
        self.assertEqual(self.step(1000,{**stale,"observed_at":990})["phase"],"unknown")

    def test_cli_round_trip_state(self):
        import json
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"input.json"
            path.write_text(json.dumps({"source_id":"example-a","now":1000,"observation":bad(1000)}))
            r=subprocess.run([sys.executable,"-B","-m","JoEnergy.freshness",str(path)],
                             capture_output=True,text=True,check=True)
            data=json.loads(r.stdout)
            self.assertEqual(data["phase"],"pending")
            path.write_text(json.dumps({"source_id":"example-a","now":1060,"observation":bad(1060),
                                        "previous":data["state"]}))
            r=subprocess.run([sys.executable,"-B","-m","JoEnergy.freshness",str(path)],
                             capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(r.stdout)["event"],"data_lost")
