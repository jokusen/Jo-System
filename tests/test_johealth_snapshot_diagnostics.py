import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoHealth.snapshot_diagnostics import diagnose

def snapshot(ts):
    return {"ts":ts,"mem_pct":60,"gpu":{"available":True,"temp_c":50},
            "sensors":{"synthetic/temp1_input":55},"kernel":{},
            "services":{"example.service":"active"},
            "storage":{"example":{"used_pct":50}},
            "smart":{"disk":{"serial":"synthetic-serial","smart":{"SmartNumBadSectors":0,"SmartFailing":False}}},
            "disk_io":{"disk":{"read_bytes":10000,"write_bytes":20000}},
            "network":{"eth":{"recv":10000,"sent":20000}}}

def run(current, previous=None, same=True, as_of=1060):
    return diagnose(current,previous,as_of=as_of,same_counter_sources=same)

class SnapshotTests(unittest.TestCase):
    def codes(self, report):
        return {x["code"] for x in report["findings"]}

    def test_existing_rates_and_thresholds(self):
        old=snapshot(1000); curr=snapshot(1060)
        curr["disk_io"]["disk"].update(read_bytes=16000,write_bytes=26000)
        curr["network"]["eth"].update(recv=16000,sent=26000)
        curr["gpu"]["temp_c"]=83; curr["mem_pct"]=94
        curr["sensors"]["synthetic/temp1_input"]=80
        curr["kernel"]["disk_io_error"]=1
        curr["storage"]["example"]["used_pct"]=95
        curr["services"]["example.service"]="failed"
        r=run(curr,old)
        self.assertEqual(r["rates"]["disk"]["disk"],{"read_bps":100,"write_bps":100})
        self.assertEqual(r["rates"]["network"]["eth"],{"rx_bps":100,"tx_bps":100})
        self.assertEqual(self.codes(r),{"temperature_critical","gpu_temp","memory","kernel_disk_io_error","disk_full","service_nonactive"})
        self.assertFalse(r["system_health_verified"])

    def test_counter_reset_not_negative_rate(self):
        old=snapshot(1000); curr=snapshot(1060)
        curr["disk_io"]["disk"]["write_bytes"]=0
        curr["network"]["eth"]["sent"]=0
        r=run(curr,old)
        self.assertFalse(r["rates"]["disk"])
        self.assertFalse(r["rates"]["network"])

    def test_no_counter_comparison_without_provenance(self):
        self.assertFalse(run(snapshot(1060),snapshot(1000),same=False)["rates"]["disk"])
        self.assertFalse(run(snapshot(1000),snapshot(1060))["rates"]["network"])
        self.assertFalse(run(snapshot(1060),snapshot(100))["rates"]["disk"])

    def test_smart_device_replacement_is_not_increase(self):
        old=snapshot(1000); curr=snapshot(1060)
        old["smart"]["disk"]["smart"]["SmartUpdated"]=990
        curr["smart"]["disk"]["smart"]["SmartUpdated"]=1050
        curr["smart"]["disk"]["serial"]="replacement"
        curr["smart"]["disk"]["smart"]["SmartNumBadSectors"]=2
        r=run(curr,old)
        self.assertIn("smart_bad",self.codes(r))
        self.assertNotIn("smart_increase",self.codes(r))
        curr["smart"]["disk"]["serial"]="synthetic-serial"
        self.assertIn("smart_increase",self.codes(run(curr,old)))

    def smart_pair(self):
        old=snapshot(10000); curr=snapshot(10060)
        old["smart"]["disk"]["smart"].update(SmartUpdated=9990)
        curr["smart"]["disk"]["smart"].update(SmartUpdated=10050, SmartNumBadSectors=2)
        return old,curr

    def test_smart_increase_requires_ordered_cache_observations(self):
        for old_stamp, new_stamp in ((9990,9990),(9990,9980),(None,10050),
                                     (9990,None),(9990,10061),(10001,10050),
                                     (6000,10050),
                                     (False,10050)):
            with self.subTest(old_stamp=old_stamp,new_stamp=new_stamp):
                old,curr=self.smart_pair()
                old["smart"]["disk"]["smart"]["SmartUpdated"]=old_stamp
                curr["smart"]["disk"]["smart"]["SmartUpdated"]=new_stamp
                self.assertNotIn("smart_increase",self.codes(run(curr,old,as_of=10060)))

    def test_smart_current_age_and_contradictory_future(self):
        for stamp in (None,False,10061,6000):
            with self.subTest(stamp=stamp):
                _,curr=self.smart_pair()
                curr["smart"]["disk"]["smart"].update(SmartUpdated=stamp,SmartNumBadSectors=0)
                self.assertIn("smart",run(curr,as_of=10060)["unavailable_sections"])
        _,curr=self.smart_pair()
        curr["smart"]["disk"]["smart"].update(SmartUpdated=10061,SmartFailing=True)
        self.assertNotIn("smart_failing",self.codes(run(curr,as_of=10060)))
        self.assertNotIn("smart_bad",self.codes(run(curr,as_of=10060)))
        curr["smart"]["disk"]["smart"]["SmartUpdated"]=6000
        r=run(curr,as_of=10060)
        self.assertIn("smart_bad",self.codes(r))
        self.assertIn("smart_failing",self.codes(r))
        self.assertIn("smart",r["unavailable_sections"])

    def test_smart_cache_expiry_is_independent_of_snapshot_age(self):
        old,curr=self.smart_pair()
        r=run(curr,old,as_of=10050+3700)
        self.assertIn("smart_increase",self.codes(r))
        self.assertNotIn("smart",r["unavailable_sections"])
        r=run(curr,old,as_of=10050+3701)
        self.assertNotIn("smart_increase",self.codes(r))
        self.assertIn("smart_bad",self.codes(r))
        self.assertIn("smart",r["unavailable_sections"])

    def test_valid_smart_progress_and_no_warning_for_confirmed_zero(self):
        old,curr=self.smart_pair()
        self.assertIn("smart_increase",self.codes(run(curr,old,as_of=10060)))
        curr["smart"]["disk"]["smart"]["SmartNumBadSectors"]=0
        r=run(curr,old,as_of=10060)
        self.assertNotIn("smart",r["unavailable_sections"])
        self.assertNotIn("smart_bad",self.codes(r))
        self.assertNotIn("smart_increase",self.codes(r))

    def test_missing_service_and_stale_report_not_healthy(self):
        curr=snapshot(1000); curr["services"]["example.service"]="unavailable"
        r=run(curr,as_of=1400)
        self.assertFalse(r["snapshot_recent"])
        self.assertFalse(r["system_health_verified"])
        self.assertIn("service_unavailable",self.codes(r))

    def test_malformed_numeric_and_missing_sections(self):
        curr=snapshot(1060); curr["mem_pct"]=True; curr["gpu"]["temp_c"]=1e300
        del curr["storage"]
        r=run(curr)
        self.assertNotIn("gpu_temp",self.codes(r))
        self.assertIn("storage",r["unavailable_sections"])
        self.assertIn("memory",r["unavailable_sections"])

    def test_empty_sections_and_invalid_counter_rows_are_unavailable(self):
        curr=snapshot(1060); curr["services"]={}; curr["disk_io"]["disk"]["write_bytes"]="bad"
        r=run(curr,snapshot(1000))
        self.assertIn("services",r["unavailable_sections"])
        self.assertIn("disk_io",r["unavailable_sections"])
        self.assertFalse(r["rates"]["disk"])

    def test_input_unchanged_and_cli(self):
        current=snapshot(1060); old=snapshot(1000)
        original=copy.deepcopy(current)
        run(current,old)
        self.assertEqual(current,original)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"snapshot.json"
            p.write_text(json.dumps({"as_of":1060,"current":current,"previous":old,"same_counter_sources":True}))
            data=p.read_bytes()
            r=subprocess.run([sys.executable,"-B","-m","JoHealth.snapshot_diagnostics",str(p)],capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertFalse(json.loads(r.stdout)["system_health_verified"])
            self.assertNotIn("synthetic-serial",r.stdout)
            self.assertEqual(p.read_bytes(),data)

if __name__=="__main__": unittest.main()
