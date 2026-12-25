import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

NOW=1700000000


class HealthHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db=Path(self.temp.name)/"history.sqlite3"
        self.conn=sqlite3.connect(self.db)
        self.conn.executescript("create table samples (ts integer primary key,payload text);"
                                "create table alerts (ts integer,level text,code text,detail text);")
        self.addCleanup(self.conn.close)

    def put(self,ts,**data):
        self.conn.execute("insert into samples values (?,?)",(ts,json.dumps({"ts":ts,**data})))
        self.conn.commit()

    def report(self, hours=1):
        try:
            from JoHealth.history import report
        except ModuleNotFoundError:
            self.fail("history reader not implemented")
        return report(hours,db_path=self.db,now=NOW)

    def test_missing_is_not_zero(self):
        self.put(NOW-10,cpu_pct=10)
        point=self.report()["latest"]
        for field in ("net_rx_bps","net_tx_bps","disk_read_bps","sata_events","pcie_events"):
            self.assertIsNone(point[field])
        self.assertEqual(point["cpu_pct"],10)

    def test_rates_only_complete_and_zero_preserved(self):
        self.put(NOW-10,rates={"network":{"one":{"rx_bps":3,"tx_bps":0},
                                         "two":{"rx_bps":4,"tx_bps":0}},
                              "disk":{"one":{"read_bps":0,"write_bps":42},
                                      "two":{"read_bps":None,"write_bps":2}}})
        point=self.report()["latest"]
        self.assertEqual(point["net_rx_bps"],7)
        self.assertEqual(point["net_tx_bps"],0)
        self.assertIsNone(point["disk_read_bps"])
        self.assertEqual(point["disk_write_bps"],44)

    def test_future_and_outside_window_not_selected(self):
        self.put(NOW-7200,cpu_pct=80)
        self.put(NOW-10,cpu_pct=11)
        self.put(NOW+1,cpu_pct=99)
        result=self.report()
        self.assertEqual(result["last_sample_ts"],NOW-10)
        self.assertEqual(len(result["points"]),1)
        self.assertEqual(result["latest"]["cpu_pct"],11)

    def test_corrupt_rows_are_explicit_gaps(self):
        self.put(NOW-30,mem_pct=50)
        self.conn.execute("insert into samples values (?,?)",(NOW-20,'{"ts":1}'))
        self.conn.execute("insert into samples values (?,?)",(NOW-10,'{"bad":'))
        self.conn.commit()
        result=self.report()
        self.assertEqual(result["invalid_rows"],2)
        self.assertEqual(len(result["points"]),3)
        self.assertEqual(result["points"][1]["quality"],"invalid_snapshot")
        self.assertIsNone(result["latest"]["mem_pct"])
        self.assertEqual(result["latest"]["ts"],NOW-10)

    def test_stale_historical_sample_not_substituted_for_window(self):
        self.put(NOW-7200,cpu_pct=20)
        result=self.report()
        self.assertFalse(result["available"])
        self.assertIsNone(result["latest"])
        self.assertEqual(result["points"],[])

    def test_alert_privacy_and_window(self):
        self.put(NOW-10,mem_pct=95)
        rows=[(NOW-10,"WARNING","example","PRIVATE_DETAIL"),
              (NOW-20,"CRITICAL","example","PRIVATE_DETAIL"),
              (NOW+10,"CRITICAL","example","PRIVATE_DETAIL"),
              (NOW-7200,"WARNING","example","PRIVATE_DETAIL")]
        self.conn.executemany("insert into alerts values (?,?,?,?)",rows)
        self.conn.commit()
        before=self.db.read_bytes()
        result=self.report()
        self.assertEqual(result["alerts"],{"WARNING":1,"CRITICAL":1})
        self.assertNotIn("PRIVATE_DETAIL",json.dumps(result))
        self.assertEqual(before,self.db.read_bytes())

    def test_malformed_nested_and_huge_numbers(self):
        self.put(NOW-10,sensors=None,gpu={"temp_c":10**500},rates={"disk":[]},
                 kernel={"sata_reset":True,"disk_io_error":-1,"pcie_aer":0})
        point=self.report()["latest"]
        self.assertIsNone(point["gpu_temp_c"])
        self.assertIsNone(point["sata_events"])
        self.assertEqual(point["pcie_events"],0)

    def test_journal_sidecar_rejected(self):
        self.put(NOW-10,cpu_pct=10)
        Path(str(self.db)+"-wal").write_bytes(b"not a consistent backup")
        with self.assertRaises((ValueError,RuntimeError)):
            self.report()

    def test_bad_windows(self):
        for hours in (True,1.0,2,0):
            with self.assertRaises(ValueError):
                self.report(hours)

    def test_limit_is_not_silent_truncation(self):
        from unittest.mock import patch
        self.put(NOW-20,cpu_pct=2)
        self.put(NOW-10,cpu_pct=3)
        with patch("JoHealth.history.MAX_ROWS",1):
            with self.assertRaises(ValueError):
                self.report()

    def test_oversized_and_duplicate_json_are_gaps(self):
        self.conn.execute("insert into samples values (?,?)",(NOW-20,'{"ts":1700000000,"ts":1699999980}'))
        self.conn.execute("insert into samples values (?,?)",(NOW-10," "*1048577))
        self.conn.commit()
        self.assertEqual(self.report()["invalid_rows"],2)

    def test_cli_stale_but_readable(self):
        import subprocess
        import sys
        self.put(NOW-300,cpu_pct=8)
        run=subprocess.run([sys.executable,"-B","-m","JoHealth.history",str(self.db),
                            "--hours","1","--as-of",str(NOW)],capture_output=True,text=True,check=True)
        data=json.loads(run.stdout)
        self.assertTrue(data["stale"])
        self.assertFalse(data["system_health_verified"])
        self.assertEqual(data["latest"]["cpu_pct"],8)
