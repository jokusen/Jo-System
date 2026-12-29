# SPDX-License-Identifier: EUPL-1.2
"""Qualification adapter fixtures; no privileged production publication."""
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch
from JoTasks import project_kernel_review as k
from test_kernel_observation import row, SERVICE, BOOT, NOW

P=SERVICE|dict(User="root",FragmentPath=str(k.UNIT),DropInPaths="",
    ExecStart="{ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 -B -I "+str(k.MONITOR)+" ; ignore_errors=no ; }",
    NoNewPrivileges="yes",ProtectSystem="strict",ProtectHome="yes",PrivateNetwork="yes",
    CapabilityBoundingSet="cap_syslog",DevicePolicy="closed",DeviceAllow=("/dev/kmsg r","char-rtc r"),NRestarts="0")
Q=dict(schema="jotasks-kernel-window-v2",qualified_window=True,
    start_us=NOW-70_000_000,end_us=NOW-6_000_000,end_boot_us=NOW-6_000_000,error_count=0,authorizes_execution=False)

class ReviewTests(unittest.TestCase):
    def test_exact_pins_match_source_payloads(self):
        for path,digest in k.PINS.items():
            source=Path(__file__).resolve().parents[1]/"JoTasks/ops/host-monitor"/path.name
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),digest)
    def test_qualified_current_report(self):
        v=k.from_row(row(qualification=Q),P,BOOT,NOW,NOW)
        self.assertTrue(v["qualified_window"])
        self.assertIs(v["authorizes_execution"],False)
        self.assertEqual(k.from_row(row(qualification=Q|{"error_count":2}),P,BOOT,NOW,NOW)["error_count"],2)
    def test_legacy_observer_not_qualified(self):
        with self.assertRaises(ValueError):k.from_row(row(),P,BOOT,NOW,NOW)
    def test_stale_pending_invalid_and_future(self):
        for changes in (dict(qualification=Q|{"start_us":NOW-150_000_000,"end_us":NOW-80_000_000}),
                        dict(qualification=Q|{"end_us":NOW-1}),
                        dict(qualification=Q|{"authorizes_execution":True}),
                        dict(qualification=Q,status="PENDING_VERIFICATION",pending=1),
                        dict(qualification=Q|{"qualified_window":False,"start_us":None,"end_us":None,"end_boot_us":None})):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                k.from_row(row(**changes),P,BOOT,NOW,NOW)
    def test_suspended_or_discontinuous_clock_denies(self):
        for boot_now in (NOW+61_000_000,NOW+5_000_000,NOW-7_000_000):
            with self.assertRaises(ValueError):
                k.from_row(row(qualification=Q),P,BOOT,NOW,boot_now)
    def test_changed_service_and_metadata(self):
        for change in (dict(User="unprivileged-fixture"),dict(DropInPaths="/tmp/override"),
                       dict(DeviceAllow=("/dev/kmsg rw","char-rtc r")),dict(DeviceAllow=("/dev/kmsg r","/dev/sda r","char-rtc r")),dict(ExecStart="other"),
                       dict(NRestarts="1"),dict(CapabilityBoundingSet="cap_sys_admin")):
            with self.assertRaises(ValueError):k.from_row(row(qualification=Q),P|change,BOOT,NOW,NOW)
        for key in ("_UID","_BOOT_ID","_SYSTEMD_INVOCATION_ID","_PID"):
            with self.assertRaises(ValueError):k.from_row(row(qualification=Q)|{key:"other"},P,BOOT,NOW,NOW)
    def test_multiline_device_allow_and_duplicate_property(self):
        lines=[key+"="+value for key,value in P.items() if key!="DeviceAllow"]
        lines += ["DeviceAllow=char-rtc r","DeviceAllow=/dev/kmsg r"]
        with patch.object(k.view,"command",return_value="\n".join(lines)):
            self.assertEqual(k.service(),P)
            self.assertTrue(k.expected_service(k.service()))
        with patch.object(k.view,"command",return_value="\n".join(lines+["User=root"])):
            with self.assertRaises(ValueError):k.service()

    def test_bad_file_pin_never_reads_service(self):
        with patch.object(k,"pinned_file",return_value=False),patch.object(k,"service") as service:
            self.assertIsNone(k.read());service.assert_not_called()
    def test_service_race_denies(self):
        import json
        with patch.object(k,"pinned_file",return_value=True),patch.object(k,"service",side_effect=[P,P|{"InvocationID":"c"*32}]),patch.object(k.Path,"read_text",return_value=BOOT),patch.object(k.view,"command",return_value=json.dumps(row(qualification=Q))):
            self.assertIsNone(k.read())
