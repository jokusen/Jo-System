# SPDX-License-Identifier: EUPL-1.2
"""Pure monitor tests; no /dev/kmsg, service start or privileged writes."""
import importlib.util
import pathlib
import subprocess
import sys
import unittest
from unittest.mock import patch

path=pathlib.Path(__file__).resolve().parents[1]/"JoTasks/ops/host-monitor/kernel_monitor.py"
spec=importlib.util.spec_from_file_location("kernel_monitor",path)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def raw(seq,stamp,body=b"x",priority=6):
    return str(priority).encode()+b","+str(seq).encode()+b","+str(stamp).encode()+b",-;"+body+b"\n"

def row(stamp,msg,boot="b"):
    return dict(_BOOT_ID=boot,_SOURCE_MONOTONIC_TIMESTAMP=str(stamp),MESSAGE=msg)

class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.monitor=m.Monitor()
    def test_exact_and_escaped_messages_across_windows(self):
        v=self.monitor
        v.ingest(raw(100,10,b"abc"))
        v.ingest(raw(101,20,br"b\x09c"))
        v.verify(10,[row(10,"abc")],"b")
        self.assertEqual((v.compared,len(v.pending)),(1,1))
        v.ingest(raw(102,30,b"end"))
        v.verify(30,[row(20,"b\tc"),row(30,"end")],"b")
        self.assertEqual((v.compared,len(v.pending),v.pending_bytes),(3,0,0))
        report=v.report(120)
        self.assertEqual(report["status"],"OBSERVED_MATCHES")
        for field in ("authorizes_execution","host_receipt_created","continuous_capture_proven"):
            self.assertIs(report[field],False)
    def test_sequence_gap_latched_across_verified_batch(self):
        v=self.monitor
        v.ingest(raw(1,1));v.verify(1,[row(1,"x")],"b")
        v.ingest(raw(3,2));v.ingest(raw(4,3))
        self.assertEqual(v.failed,"SEQUENCE_GAP")
        self.assertEqual(v.report(60)["sequence_gaps"],1)
        self.assertEqual(v.report(120)["status"],"UNVERIFIED")
    def test_missing_and_mismatched_messages_fail(self):
        for rows in ([],[row(1,"wrong")],[row(1,"x","other")]):
            v=m.Monitor();v.ingest(raw(1,1));v.verify(1,rows,"b")
            self.assertEqual(v.failed,"JOURNAL_MISMATCH")
    def test_duplicate_match_not_reused(self):
        v=self.monitor
        v.ingest(raw(1,1));v.ingest(raw(2,1))
        v.verify(1,[row(1,"x")],"b")
        self.assertEqual(v.failed,"JOURNAL_MISMATCH")
    def test_pending_not_counted_until_settled(self):
        v=self.monitor
        v.ingest(raw(1,10));v.verify(9,[],"b")
        self.assertEqual(v.report(60)["status"],"PENDING_VERIFICATION")
        self.assertEqual(len(v.pending),1)
    def test_non_kernel_facility_not_compared_but_sequence_preserved(self):
        v=self.monitor
        v.ingest(raw(1,1,priority=14));v.ingest(raw(2,2))
        v.verify(2,[row(2,"x")],"b")
        self.assertEqual(v.compared,1)
        self.assertIsNone(v.failed)
    def test_buffer_count_and_bytes(self):
        for name,value in (("MAX_RECORDS",1),("MAX_BYTES",len(raw(1,1)))):
            v=m.Monitor()
            with patch.object(m,name,value):
                v.ingest(raw(1,1));v.ingest(raw(2,2))
            self.assertEqual(v.failed,"BUFFER_LIMIT")
    def test_invalid_record_and_no_activity(self):
        self.assertEqual(self.monitor.report(60)["status"],"NO_KERNEL_ACTIVITY")
        self.monitor.ingest(b"not-a-record")
        self.assertEqual(self.monitor.failed,"RECORD_FORMAT")
    def test_late_record_cannot_reuse_previous_match(self):
        v=self.monitor
        v.ingest(raw(1,1));v.verify(2,[row(1,"x")],"b")
        v.ingest(raw(2,1))
        self.assertEqual(v.failed,"LATE_RECORD")

    def test_restart_new_epoch_not_inherited(self):
        v=self.monitor;v.ingest(raw(1,1));v.verify(1,[row(1,"x")],"b")
        self.assertEqual(m.Monitor().report(0)["kernel_compared"],0)
    def test_nonroot_never_opens_stream(self):
        with patch.object(m.os,"geteuid",return_value=1000),patch.object(m.os,"open") as op:
            self.assertEqual(m.main(),2);op.assert_not_called()

@unittest.skipUnless(hasattr(m.select,"poll"),"POSIX nonblocking pipe fixture")
class QueryTests(unittest.TestCase):
    def fake(self,code,**kw):
        original=subprocess.Popen
        with patch.object(m.subprocess,"Popen",side_effect=lambda *a,**k:original([sys.executable,"-c",code],**k)):
            return m.journal_rows(1)
    def test_bounded_pipe(self):
        self.assertEqual(self.fake('print(\'{"MESSAGE":"a"}\')'),[{"MESSAGE":"a"}])
    def test_byte_limit(self):
        with patch.object(m,"MAX_OUTPUT",20):
            with self.assertRaises(ValueError):self.fake("print('x'*2000)")
    def test_non_object_record_denied(self):
        with self.assertRaises(ValueError):self.fake("print('[]')")
    def test_entry_limit(self):
        with patch.object(m,"JOURNAL_LIMIT",2):
            with self.assertRaises(ValueError):self.fake("print('{}');print('{}')")
    def test_timeout_and_exit_failure(self):
        with patch.object(m,"MAX_QUERY_SECONDS",.1):
            with self.assertRaises(ValueError):self.fake("import time;time.sleep(5)")
        with self.assertRaises(ValueError):self.fake("raise SystemExit(2)")

    def test_duplicate_journal_fields_refused(self):
        with self.assertRaises(ValueError):self.fake("print('{\"MESSAGE\": \"a\", \"MESSAGE\": \"b\"}')")
