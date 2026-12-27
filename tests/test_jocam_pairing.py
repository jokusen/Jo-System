import copy
import json
from pathlib import Path
import tempfile
import unittest
from JoLight.jocam_pairing import RoleRegistry, summarize_evaluation, main

L, R = "kicam_left", "kicam_right"

def frame(role, start, end):
    return {"role":role,"device_id":"test-left" if role==L else "test-right",
            "request_monotonic_ns":start,"receive_monotonic_ns":end,
            "attempts":1,"timeout_count":0,"recovered":False,"retry_delays":[]}

def stats(role):
    return {"role":role,"device_id":"test-left" if role==L else "test-right",
            "invoke_attempts_total":1,"invoke_timeouts_total":0,"logical_invokes_total":1,
            "successful_invokes":1,"recovered_invokes":0,"unrecovered_invokes":0,
            "recovery_opportunities":0,"recovery_rate":0.0}

def example():
    return {"schema":"jocam-stock-evaluation-v2","hardware_action":"NONE",
            "devices":[{"role":L,"device_id":"test-left"},{"role":R,"device_id":"test-right"}],
            "pairs":[{"pair_id":1,"acquisition_mode":"serialized_stock_sscma","order":[L,R],
                      "hardware_synchronized":False,"overlapping_invoke":False,"pair_success":True,
                      "errors":{},"request_skew_ms":2,"receive_skew_ms":2,
                      "frames":[frame(L,1000000,2000000),frame(R,3000000,4000000)]}],
            "device_statistics":[stats(L),stats(R)],
            "statistics":{"successful_pairs":1,"failed_pairs":0,"pair_success_rate":1,
                          "acquisition_mode":"serialized_stock_sscma"},
            "timing":{"not_hardware_synchronized":True,"hardware_synchronized":False,"overlapping_invoke":False}}

class JoCamPairingTests(unittest.TestCase):
    def test_role_registry_reassigns_one_to_one(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"roles.json";reg=RoleRegistry(p)
            self.assertEqual(reg.load(),{})
            reg.assign("test-left",L);reg.assign("test-right",R)
            reg.assign("test-new",L)
            self.assertEqual(reg.load(),{"test-new":L,"test-right":R})
            self.assertIsNone(reg.role_for("test-left"))
            reg.assign("test-new",R)
            self.assertEqual(reg.load(),{"test-new":R})
    def test_invalid_registry_not_overwritten(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"roles.json";reg=RoleRegistry(p)
            for raw in ('{"schema":"jocam-roles-v1","roles":{"a":"kicam_left","b":"kicam_left"}}',
                        '{"schema":"jocam-roles-v1","roles":{"a":"kicam_left","a":"kicam_right"}}',
                        '{"schema":"wrong","roles":{}}'):
                p.write_text(raw)
                with self.assertRaises(ValueError): reg.assign("c",L)
                self.assertEqual(p.read_text(),raw)
    def test_registry_leaves_existing_temp_untouched(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"roles.json";tmp=p.with_suffix(".json.tmp");tmp.write_text("unchanged")
            RoleRegistry(p).assign("test-left",L)
            self.assertEqual(tmp.read_text(),"unchanged")
    def test_registry_rejects_linked_target(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"roles.json";target=Path(t)/"other";target.write_text("{}")
            p.symlink_to(target)
            with self.assertRaises(ValueError): RoleRegistry(p).assign("test-left",L)
            self.assertEqual(target.read_text(),"{}")
    def test_counters_at_least_recorded_successful_frames(self):
        d=example()
        for row in d["device_statistics"]:
            for key in row.keys()-{"role","device_id"}:row[key]=0
        with self.assertRaises(ValueError):summarize_evaluation(d)
    def test_recorded_intervals_must_not_overlap_across_pairs(self):
        d=example();other=copy.deepcopy(d["pairs"][0])
        other.update(pair_id=2,order=[R,L],frames=[frame(L,3000000,4000000),frame(R,1000000,2000000)])
        d["pairs"].append(other);d["statistics"]["successful_pairs"]=2
        for row in d["device_statistics"]:
            for key in ("invoke_attempts_total","logical_invokes_total","successful_invokes"):row[key]=2
        with self.assertRaises(ValueError):summarize_evaluation(d)
        other["frames"]=[frame(L,7000000,8000000),frame(R,5000000,6000000)]
        self.assertEqual(summarize_evaluation(d)["successful_pairs"],2)
    def test_pair_metrics(self):
        r=summarize_evaluation(example())
        self.assertEqual(r["successful_pairs"],1)
        self.assertEqual(r["cumulative_invokes"],2)
        self.assertIsNone(r["cumulative_recovery_rate"])
        self.assertEqual(r["max_request_skew_ms"],2)
        self.assertFalse(r["hardware_sync_verified"])
        self.assertNotIn("test-left",json.dumps(r))
    def test_incomplete_pair_has_no_skew(self):
        d=example();p=d["pairs"][0];p["frames"].pop();p["pair_success"]=False
        p["errors"]={R:{"camera_timeout":True}};p["request_skew_ms"]=p["receive_skew_ms"]=None
        d["statistics"].update(successful_pairs=0,failed_pairs=1,pair_success_rate=0)
        d["device_statistics"][1].update(successful_invokes=0,unrecovered_invokes=1,
                                         invoke_timeouts_total=1,recovery_opportunities=1)
        r=summarize_evaluation(d)
        self.assertEqual(r["failed_pairs"],1); self.assertIsNone(r["max_receive_skew_ms"])
    def test_pair_overlap_and_wrong_identity_rejected(self):
        for key,val in (("request_monotonic_ns",1500000),("device_id","test-left"),("role",L)):
            d=example();d["pairs"][0]["frames"][1][key]=val
            with self.assertRaises(ValueError): summarize_evaluation(d)
    def test_wrong_reported_counts_and_skew(self):
        for path,val in ((("statistics","successful_pairs"),2),(("statistics","pair_success_rate"),True),
                         (("pairs",0,"request_skew_ms"),99),(("device_statistics",0,"recovery_opportunities"),1)):
            d=example();p=d
            for key in path[:-1]:p=p[key]
            p[path[-1]]=val
            with self.assertRaises(ValueError):summarize_evaluation(d)
    def test_cli_saved_report_no_private_details(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"private.json";p.write_text(json.dumps(example()))
            self.assertEqual(main(["evaluation",str(p)]),0)
            p.write_text('{"schema":"jocam-stock-evaluation-v2","schema":"duplicate"}')
            self.assertEqual(main(["evaluation",str(p)]),2)

if __name__=="__main__":unittest.main()
