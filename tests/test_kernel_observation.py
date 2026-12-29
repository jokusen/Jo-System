# SPDX-License-Identifier: EUPL-1.2
"""Read-only UI contract: current invocation, fixed metadata, never a grant."""
import json
import subprocess
import unittest
from unittest.mock import patch
from JoTasks import kernel_observation as k

BOOT="a"*32
SERVICE=dict(ActiveState="active",SubState="running",MainPID="123",InvocationID="b"*32)
NOW=1000000000

def row(**kw):
    report=dict(schema=k.REPORT,mode="observation_only",status="OBSERVED_MATCHES",
                elapsed_seconds=120,windows=2,kernel_compared=4,pending=0,sequence_gaps=0,
                reason=None,authorizes_execution=False,continuous_capture_proven=False,
                host_receipt_created=False)
    report.update(kw)
    return dict(_UID="0",_SYSTEMD_UNIT=k.UNIT,_BOOT_ID=BOOT,_PID="123",
                _SYSTEMD_INVOCATION_ID=SERVICE["InvocationID"],
                __MONOTONIC_TIMESTAMP=str(NOW-5000000),MESSAGE=json.dumps(report))

class ReadTests(unittest.TestCase):
    def parse(self,r):
        return k.from_row(r,SERVICE,BOOT,NOW)
    def test_exact_fresh_report(self):
        v=self.parse(row())
        self.assertEqual(v["state"],"OBSERVED_MATCHES")
        self.assertEqual(v["age_seconds"],5)
        self.assertEqual(v["kernel_compared"],4)
        self.assertIs(v["authorizes_execution"],False)
        self.assertNotIn("InvocationID",v)
    def test_provenance_fields(self):
        for key in ("_UID","_SYSTEMD_UNIT","_BOOT_ID","_PID","_SYSTEMD_INVOCATION_ID"):
            with self.subTest(key=key):
                with self.assertRaises(ValueError):self.parse(row()|{key:"other"})
    def test_stale_and_future(self):
        self.assertEqual(self.parse(row()|{"__MONOTONIC_TIMESTAMP":str(NOW-151000000)}),k.unknown("STALE"))
        with self.assertRaises(ValueError):self.parse(row()|{"__MONOTONIC_TIMESTAMP":str(NOW+1)})
    def test_no_activity_and_pending(self):
        self.assertEqual(self.parse(row(status="NO_KERNEL_ACTIVITY",kernel_compared=0))["state"],"NO_KERNEL_ACTIVITY")
        self.assertEqual(self.parse(row(status="PENDING_VERIFICATION",pending=1))["pending"],1)
    def test_unknown_and_malformed_payload(self):
        for fields in (dict(authorizes_execution=True),dict(host_receipt_created=True),
                       dict(continuous_capture_proven=True),dict(extra="secret"),
                       dict(sequence_gaps=1),dict(pending=1),dict(kernel_compared=True),
                       dict(status="PENDING_VERIFICATION"),dict(reason="other")):
            with self.subTest(fields=fields):
                with self.assertRaises(ValueError):self.parse(row(**fields))
    def test_error_report_not_a_grant(self):
        v=self.parse(row(status="UNVERIFIED",sequence_gaps=1,reason="SEQUENCE_GAP"))
        self.assertEqual(v["state"],"UNVERIFIED")
        self.assertEqual(v["sequence_gaps"],1)
        self.assertNotIn("reason",v)
    def test_starting(self):
        v=self.parse(row()|{"MESSAGE":json.dumps(dict(schema=k.REPORT,status="STARTING",authorizes_execution=False))})
        self.assertEqual(v,k.unknown("STARTING"))
    def test_inactive_no_journal_read(self):
        with patch.object(k,"service",return_value=SERVICE|{"ActiveState":"inactive"}),patch.object(k,"command") as c:
            self.assertEqual(k.read(),k.unknown("INACTIVE"))
            c.assert_not_called()
    def test_changed_invocation(self):
        with patch.object(k,"service",side_effect=[SERVICE,SERVICE|{"InvocationID":"c"*32}]),patch.object(k,"command",return_value=json.dumps(row())),patch.object(k.Path,"read_text",return_value=BOOT):
            self.assertEqual(k.read(),k.unknown())
    def test_failed_or_missing_read(self):
        for exc in (OSError(),subprocess.TimeoutExpired("journal",2),ValueError()):
            with patch.object(k,"service",side_effect=exc):self.assertEqual(k.read(),k.unknown())
        with patch.object(k,"service",return_value=SERVICE),patch.object(k,"command",return_value=""),patch.object(k.Path,"read_text",return_value=BOOT):
            self.assertEqual(k.read(),k.unknown())
    def test_fixed_command_and_current_invocation(self):
        with patch.object(k,"service",return_value=SERVICE),patch.object(k,"command",return_value=json.dumps(row())) as c,patch.object(k.Path,"read_text",return_value=BOOT),patch.object(k.time,"monotonic_ns",return_value=NOW*1000):
            self.assertEqual(k.read()["state"],"OBSERVED_MATCHES")
            args=c.call_args.args[0]
            self.assertEqual(args[0],"/usr/bin/journalctl")
            self.assertIn("_PID=123",args)
            self.assertIn("_SYSTEMD_INVOCATION_ID="+"b"*32,args)
    def test_duplicate_service_property_refused(self):
        raw="ActiveState=inactive\nActiveState=active\nSubState=running\nMainPID=123\nInvocationID="+SERVICE["InvocationID"]
        with patch.object(k,"command",return_value=raw):
            with self.assertRaises(ValueError):k.service()

    def test_duplicate_report_keys_refused(self):
        r=row()
        r["MESSAGE"]=r["MESSAGE"][:-1]+', "authorizes_execution": false}'
        with self.assertRaises(ValueError):
            self.parse(r)

    def test_changed_boot_after_read(self):
        with patch.object(k,"service",return_value=SERVICE),patch.object(k,"command",return_value=json.dumps(row())),patch.object(k.Path,"read_text",side_effect=[BOOT,"c"*32]),patch.object(k.time,"monotonic_ns",return_value=NOW*1000):
            self.assertEqual(k.read(),k.unknown())

    @unittest.skipUnless(__import__("os").name=="posix", "POSIX pipe")
    def test_command_output_capped_before_read_completion(self):
        import sys
        original=subprocess.Popen
        with patch.object(k.subprocess,"Popen",side_effect=lambda *a,**kw:original([sys.executable,"-c","import sys,time;sys.stdout.write('x'*100000);sys.stdout.flush();time.sleep(5)"],**kw)):
            with self.assertRaisesRegex(ValueError,"OUTPUT_LIMIT"):
                k.command(["ignored"])
