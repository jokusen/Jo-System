# SPDX-License-Identifier: EUPL-1.2
"""Synthetic local observations; no real queue or device access."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from JoTasks import host_resource_reader as reader

class ResourceReaderTests(unittest.TestCase):
    def setUp(self):
        self.rows=[("reserve","DONE",90,90),("archive","DONE",90,90),("copies","DONE",90,90)]
    def test_explicit_archive_snapshot(self):
        self.assertEqual(reader.archive_observation(self.rows,100),"archive_jobs_done")
        self.assertEqual(reader.archive_observation([*self.rows[:2],("copies","RUNNING",99,None)],100),"archive_running")
        self.assertEqual(reader.archive_observation([*self.rows[:2],("copies","CONTINUE",90,90)],100),"archive_work_pending")
    def test_invalid_archive_is_unknown(self):
        for rows,now in [(self.rows,0),(self.rows,True),(self.rows,10**1000),(self.rows,10000000),([],100),([self.rows[0]]*3,100),([[],[],[]],100),([("reserve","DONE",90,True),*self.rows[1:]],100),([("reserve","DONE",90,10**1000),*self.rows[1:]],100),(None,100)]:
            self.assertEqual(reader.archive_observation(rows,now),"unknown")
    def test_default_no_queue_read_or_assumed_inactivity(self):
        host=SimpleNamespace(available_ram_mib=8192)
        with patch.object(reader.shutil,"disk_usage",return_value=SimpleNamespace(free=40*1024**3)),patch.object(reader.Path,"read_text",side_effect=["full avg10=0.1 ","full avg10=0.2 ","SwapTotal: 100 kB\nSwapFree: 50 kB"]):
            d=reader.read_observation(host)
        self.assertEqual(d["archive"],"unknown")
        self.assertIn("JODATA_UNKNOWN",d["reasons"])
    def test_explicit_summary_same_observation_contract(self):
        host=SimpleNamespace(available_ram_mib=8192)
        with patch.object(reader.shutil,"disk_usage",return_value=SimpleNamespace(free=40*1024**3)),patch.object(reader.Path,"read_text",side_effect=["full avg10=0.1 ","full avg10=0.2 ","SwapTotal: 100 kB\nSwapFree: 50 kB"]):
            d=reader.read_observation(host,archive_rows=self.rows,now=100)
        self.assertEqual(d["archive"],"archive_jobs_done")
        self.assertEqual(reader.validate(d),d)
