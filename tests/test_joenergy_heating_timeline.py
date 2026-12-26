import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from JoEnergy.heating_timeline import diagnostics
RESPONSE_PREFIX = "000000000006070203"

class PassiveTimelineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)
        self.t=1577880000
    def save(self,delta,bits,**overrides):
        when=datetime.fromtimestamp(self.t+delta,timezone.utc)
        path=self.folder/when.strftime("rx_%Y-%m-%d.jsonl")
        raw=RESPONSE_PREFIX+int(bits).to_bytes(3,"little").hex()
        row={"timestamp":when.isoformat(),"direction":"bus_to_jostage","hex":raw,"length":12}
        row.update(overrides)
        with path.open("a",encoding="ascii") as f:
            f.write(json.dumps(row)+"\n")
    def report(self,end=220,**kwargs):
        return diagnostics("6h",now=self.t+end,directory=self.folder,heating_unit=7,**kwargs)
    def test_gap_cannot_count_as_confirmed_edge(self):
        for d,b in [(0,2),(5,10),(10,42),(15,34),(195,10),(200,2)]:
            self.save(d,b)
        r=self.report()
        self.assertEqual(r["transitions"]["compressor"],{"start":1,"stop":2})
        self.assertEqual(r["durations_seconds"]["compressor"],15)
        self.assertEqual(r["largest_gap_seconds"],180)
        self.assertEqual(r["coverage_seconds"],20)
        self.assertEqual(len([e for e in r["events"] if e["signal"]=="compressor"]),3)
        self.assertFalse(r["request_address_verified"])
        self.assertFalse(r["physical_runtime_verified"])
    def test_empty_is_unknown_not_zero(self):
        r=self.report()
        self.assertEqual(r["observed_status_frames"],0)
        self.assertIsNone(r["durations_seconds"]["compressor"])
        self.assertIsNone(r["last_observed_at"])
    def test_out_of_order_or_conflict_not_silently_removed(self):
        for rows in [[(0,0),(10,8),(5,0)],[(0,0),(0,8)]]:
            with self.subTest(rows=rows):
                for f in self.folder.iterdir(): f.unlink()
                for d,b in rows: self.save(d,b)
                with self.assertRaises(ValueError): self.report()
    def test_foreign_unit_ignored(self):
        self.save(0,8,hex="000000000006080203080000")
        self.save(5,0)
        self.assertEqual(self.report()["observed_status_frames"],1)
    def test_bad_payload_cannot_bridge_continuity(self):
        self.save(0,8)
        self.save(5,0,hex=RESPONSE_PREFIX+"0000ff")
        self.save(10,8)
        with self.assertRaises(ValueError): self.report()
    def test_no_spurious_edge_after_window_start(self):
        # Start is t, previous is t-5; transition is at window boundary.
        self.save(-5,0)
        self.save(0,8)
        self.save(5,0)
        r=self.report(end=21600)
        self.assertEqual(r["coverage_seconds"],5)
        self.assertEqual(r["transitions"]["compressor"],{"start":1,"stop":1})
    def test_duplicate_same_frame_collapsed(self):
        self.save(0,8)
        self.save(0,8)
        self.save(5,0)
        self.assertEqual(self.report()["observed_status_frames"],2)
    def test_larger_or_bad_query(self):
        with self.assertRaises(ValueError): diagnostics("../x",now=self.t,directory=self.folder,heating_unit=7)
        path=self.folder/"rx_2020-01-01.jsonl"
        path.symlink_to(self.folder/"missing")
        with self.assertRaises(RuntimeError): self.report()
