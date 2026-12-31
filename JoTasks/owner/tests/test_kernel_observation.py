"""Read-only UI contract: current invocation, fixed metadata, never a grant."""
import json
import subprocess
import unittest
from unittest.mock import patch
import kernel_observation as k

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
    def test_view_display_and_fail_closed(self):
        from test_development_readonly_page import SAMPLE,PLANNER,PROVIDERS
        import jocontrol_view
        for obs,label in [(self.parse(row()),"Meldungen abgeglichen"),(k.unknown("STALE"),"Bericht veraltet"),(k.unknown("INACTIVE"),"Dienst nicht aktiv"),({"secret":"DO_NOT_RENDER"},"Nachweis nicht verfügbar")]:
            page=jocontrol_view.render(SAMPLE,PLANNER|{"kernel_observation":obs},PROVIDERS).decode()
            self.assertIn("Kernelüberwachung",page)
            self.assertIn(label,page)
            self.assertIn("keine Hostfreigabe",page)
            self.assertIn("Host noch nicht bestätigt",page)
            self.assertNotIn("DO_NOT_RENDER",page)
