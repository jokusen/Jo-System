# SPDX-License-Identifier: EUPL-1.2
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from JoHealth import history
from JoHealth.hardware_details import project

NOW=1767261600

def raw_sample(ts=NOW-30):
    return {"ts":ts,"cpu_pct":20,"mem_pct":32,
        "extra":{"cpu":{"frequency_mhz":3200,"logical_cpus":4,"physical_cores":2,
                        "per_core_pct":[0,20,None,50],"process_count":100,"context_switches":1234},
            "network_links":{"eth0":{"up":True,"speed_mbps":1000},"private-interface":{"up":None}},
            "mounts":{"/":{"used_percent":30,"free_bytes":2_000_000_000,"filesystem":"ext4"},
                      "/home/private-path":{"used_percent":None,"free_bytes":None,"filesystem":"private-FS"}},
            "fan_rpm_available":False,"ac_power_meter":{"available":False,"private":"secret"}},
        "gpu":{"available":True,"name":"Example GPU","power_w":0,"fan_pct":0,"vram_used_mib":1024,
               "vram_total_mib":4096,"performance_state":"P8","graphics_clock_mhz":210,"memory_clock_mhz":400,
               "serial":"private-serial"},
        "sensors":{"chip/CPU/temp1_input":32.5,"chip/Fan/fan1_input":0,"chip/Voltage/in1_input":1.1,
                   "/private-path/secret":44},
        "network":{"eth0":{"errin":0,"errout":2,"recv":99,"private":"secret"}},
        "rates":{"network":{"eth0":{"rx_bps":0,"tx_bps":20},"private-interface":{"rx_bps":None}},
                 "disk":{"sda":{"read_bps":120,"write_bps":0},"private-path":{"read_bps":None,"write_bps":None}}}}

class HardwareDetailTests(unittest.TestCase):
    def test_numeric_fields_explicit_unknowns_and_safe_labels(self):
        d=project(raw_sample(),snapshot_ts=NOW-30)
        self.assertEqual(d["observed_ts"],NOW-30)
        self.assertEqual(d["cpu"]["per_core_pct"],[0,20,None,50])
        self.assertEqual(d["gpu"]["power_w"],0)
        self.assertEqual(d["gpu"]["performance_state"],"P8")
        self.assertEqual(d["network"][0]["rx_bps"],0)
        self.assertEqual(d["network"][0]["errin"],0)
        self.assertIsNone(d["network"][1]["up"])
        self.assertEqual(d["disks"][1]["write_bps"],0)
        self.assertEqual({row["unit"] for row in d["sensors"]},{"°C","U/min","V"})
        self.assertIs(d["fan_rpm_available"],False)
        self.assertIs(d["ac_power_meter_available"],False)
        self.assertNotIn("private-path",json.dumps(d))
        self.assertNotIn("private-interface",json.dumps(d))
        self.assertNotIn("private-serial",json.dumps(d))
        self.assertNotIn("secret",json.dumps(d))

    def test_malformed_and_absent_never_become_zero_false_or_live(self):
        self.assertIsNone(project({"ts":NOW},snapshot_ts=NOW))
        self.assertIsNone(project(raw_sample(),snapshot_ts=NOW))
        r=raw_sample();r["gpu"]={"available":False,"power_w":99};r["extra"]["fan_rpm_available"]="false"
        r["extra"]["cpu"]["per_core_pct"]=[True,-1,101,0]
        r["extra"]["network_links"]["eth0"]["up"]="yes"
        r["rates"]["network"]["eth0"]["tx_bps"]=-1
        d=project(r,snapshot_ts=NOW-30)
        self.assertIsNone(d["gpu"]["power_w"])
        self.assertEqual(d["cpu"]["per_core_pct"],[None,None,None,0])
        self.assertIsNone(d["fan_rpm_available"]);self.assertIsNone(d["network"][0]["up"])
        self.assertIsNone(d["network"][0]["tx_bps"])

    def test_projection_limit_is_explicit(self):
        r=raw_sample();r["extra"]["cpu"]["per_core_pct"]=[0]*1025
        with self.assertRaisesRegex(ValueError,"detail limit"):
            project(r,snapshot_ts=NOW-30)

    def test_immutable_database_latest_only_and_older_report_format(self):
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/"test.sqlite"
            with sqlite3.connect(db) as c:
                c.execute("CREATE TABLE samples(ts INTEGER PRIMARY KEY,payload TEXT)")
                c.execute("CREATE TABLE alerts(ts INTEGER,level TEXT,code TEXT,detail TEXT)")
                for r in (raw_sample(NOW-30),raw_sample(NOW+1)):
                    c.execute("INSERT INTO samples VALUES (?,?)",(r["ts"],json.dumps(r)))
            before=db.read_bytes()
            report=history.report(1,db_path=db,now=NOW,monitor=True)["health"]
            self.assertEqual(report["details"]["observed_ts"],NOW-30)
            self.assertEqual(report["details"]["gpu"]["fan_pct"],0)
            self.assertNotIn("details",history.report(1,db_path=db,now=NOW))
            self.assertEqual(before,db.read_bytes())
            with sqlite3.connect(db) as c:c.execute("INSERT INTO samples VALUES (?,?)",(NOW,"invalid JSON"))
            report=history.report(1,db_path=db,now=NOW,monitor=True)["health"]
            self.assertIsNone(report["details"])
            self.assertEqual(report["last_sample_ts"],NOW)
