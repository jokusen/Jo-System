# SPDX-License-Identifier: EUPL-1.2
"""Finite-window fixture qualification; no real kmsg or privileged operations."""
import errno
import unittest
from unittest.mock import patch
from test_kernel_monitor import m,raw
from JoTasks import kernel_observation as display
from test_kernel_observation import row as display_row, SERVICE, BOOT, NOW

def journal(stamp,msg,priority=6,facility=0):
    return dict(_BOOT_ID="b",_TRANSPORT="kernel",_SOURCE_MONOTONIC_TIMESTAMP=str(stamp),
                SYSLOG_FACILITY=str(facility),PRIORITY=str(priority),MESSAGE=msg)

class WindowTests(unittest.TestCase):
    def setUp(self):
        self.v=m.Monitor()
        self.v.previous=100
        self.v.baseline=self.v.verified_cutoff=1_000_000
        self.end=61_000_000
    def verify(self,rows=(),end=None,drained=None):
        end=self.end if end is None else end
        self.v.verify_window(end,rows,"b",end+1 if drained is None else drained,0)
        return self.v.qualification()
    def test_quiet_anchored_window(self):
        q=self.verify()
        self.assertTrue(q["qualified_window"])
        self.assertEqual(q["error_count"],0)
        self.assertFalse(q["authorizes_execution"])
        self.assertFalse(self.v.report(65)["continuous_capture_proven"])
    def test_forward_and_reverse_matching_priority_and_facility(self):
        self.v.ingest(raw(101,2_000_000,br"hello\x09there"))
        self.v.ingest(raw(102,3_000_000,b"other",priority=14))
        q=self.verify([journal(2_000_000,"hello\tthere"),journal(3_000_000,"other",facility=1)])
        self.assertTrue(q["qualified_window"])
        self.assertEqual(self.v.compared,1)
    def test_mismatch_and_unseen_journal_record(self):
        for rows in ([],[journal(2_000_000,"bad")],[journal(2_000_000,"x",priority=5)],
                     [journal(2_000_000,"x"),journal(3_000_000,"extra")]):
            self.setUp();self.v.ingest(raw(101,2_000_000))
            self.assertFalse(self.verify(rows)["qualified_window"])
            self.assertEqual(self.v.failed,"WINDOW_MISMATCH")
    def test_errors_latch_over_following_quiet_window(self):
        self.v.ingest(raw(101,2_000_000,b"buffer I/O error",priority=4))
        self.v.ingest(raw(102,3_000_000,b"failure",priority=3))
        q=self.verify([journal(2_000_000,"buffer I/O error",4),journal(3_000_000,"failure",3)])
        self.assertEqual(q["error_count"],2)
        self.assertEqual(self.verify(end=121_000_000)["error_count"],2)
    def test_short_window_and_missing_drain(self):
        self.assertFalse(self.verify(end=60_999_999)["qualified_window"])
        self.assertFalse(self.verify(drained=60_999_999)["qualified_window"])
        self.assertEqual(self.v.failed,"WINDOW_BOUNDARY")
    def test_late_record_invalidates_previous_window(self):
        self.assertTrue(self.verify()["qualified_window"])
        self.v.ingest(raw(101,2_000_000))
        self.assertFalse(self.v.qualification()["qualified_window"])
        self.assertEqual(self.v.failed,"LATE_RECORD")
    def test_bad_metadata_denies_even_quiet_window(self):
        for field in ("_BOOT_ID","_TRANSPORT","_SOURCE_MONOTONIC_TIMESTAMP","SYSLOG_FACILITY","PRIORITY"):
            self.setUp();r=journal(2_000_000,"x");del r[field]
            self.assertFalse(self.verify([r])["qualified_window"])
    def test_baseline_requires_sequence_and_end(self):
        v=m.Monitor()
        with patch.object(m.os,"read",side_effect=[raw(10,1),raw(11,2),BlockingIOError()]),patch.object(m,"mono_us",return_value=100):
            v.establish_baseline(123)
        self.assertEqual((v.previous,v.baseline),(11,100))
        self.assertFalse(v.qualification()["qualified_window"])
        for chunks in ([BlockingIOError()],[raw(10,1),raw(12,2)],
                       [OSError(errno.EPIPE,"overrun")]):
            v=m.Monitor()
            with patch.object(m.os,"read",side_effect=chunks):
                with self.assertRaises((ValueError,OSError)):v.establish_baseline(123)
    def test_drain_count_and_byte_caps(self):
        with patch.object(m.os,"read",return_value=raw(1,1)):
            for count,size in ((0,1000),(10,1)):
                with self.assertRaises(ValueError):m.drain(123,lambda _:None,count,size)
    def test_display_compatibility_and_no_authority(self):
        q=self.verify()
        d=display.from_row(display_row(qualification=q),SERVICE,BOOT,NOW)
        self.assertFalse(d["authorizes_execution"])
        self.assertNotIn("qualification",d)
        with self.assertRaises(ValueError):
            display.from_row(display_row(qualification=q|{"authorizes_execution":True}),SERVICE,BOOT,NOW)
