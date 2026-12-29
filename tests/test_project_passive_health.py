# SPDX-License-Identifier: EUPL-1.2
"""Passive cache/clock fixture tests. No real device queries or root writes."""
import datetime
import unittest
from unittest.mock import patch
from JoTasks import project_passive_health as p
from JoTasks import project_host_review as h
from JoTasks import host_resource_reader as resources

STAMP="2026-12-16 12:00:00"
NOW=int(datetime.datetime.fromisoformat(STAMP).timestamp())+10
NVME=(STAMP+";critical-warning;0;media-errors;0;available-spare;100;available-spare-threshold;10;\n").encode()
ATA=(STAMP+";5;100;0;197;100;0;198;100;0;199;100;0;\n").encode()
BOOT="01234567-0123-4567-89ab-0123456789ab"
MANIFEST=dict(schema=p.MANIFEST_SCHEMA,config_sha256="a"*64,
    roles=dict(system="attrlog.fixture1.nvme.csv",usb="attrlog.fixture2.nvme.csv",
               sata="attrlog.fixture3.ata.csv"))

class HealthTests(unittest.TestCase):
    def test_exact_three_roles(self):
        for role,raw in (("system",NVME),("usb",NVME),("sata",ATA)):
            self.assertEqual(p.parse_health(role,raw,NOW),h.Health(role,NOW-10,True))
    def test_warning_and_missing_indicators(self):
        for raw in (NVME.replace(b"media-errors;0",b"media-errors;1"),
                    NVME.replace(b"available-spare;100",b"available-spare;5"),
                    NVME.replace(b"available-spare-threshold;10;",b""),
                    NVME.replace(b"critical-warning;0;",b"")):
            self.assertFalse(p.parse_health("system",raw,NOW).unremarkable)
    def test_invalid_stale_duplicate_or_partial(self):
        for raw,clock in ((NVME,NOW+3701),(NVME,NOW-11),(NVME[:-1],NOW),
                          (NVME.replace(b"media-errors",b"critical-warning"),NOW),
                          (NVME.replace(b";0;available-spare",b";available-spare"),NOW)):
            with self.assertRaises(ValueError):p.parse_health("system",raw,clock)
        with self.assertRaises(ValueError):p.parse_health("excluded_rescue",NVME,NOW)
    def test_configuration_change_denies_before_cache_reads(self):
        with patch.object(p,"smart_service",return_value={"id":"a"}),patch.object(p,"read_protected",return_value=b"changed") as read:
            with self.assertRaises(ValueError):p.collect_smart(NOW,MANIFEST)
            read.assert_called_once_with(p.SMART_CONFIG)
    def test_manifest_strict_paths_roles_and_duplicates(self):
        import json
        self.assertEqual(p.validate_manifest(json.dumps(MANIFEST).encode()),MANIFEST)
        for change in (dict(system="../rescue"),dict(system="attrlog.fixture3.ata.csv"),
                       dict(system=MANIFEST["roles"]["usb"]),dict(extra="attrlog.extra.nvme.csv")):
            with self.assertRaises(ValueError):
                p.validate_manifest(json.dumps(MANIFEST|{"roles":MANIFEST["roles"]|change}).encode())
    def test_kernel_unknown_never_inferred_healthy(self):
        measured=resources.observation(ram=8192,free=40000,memory=0,io=0,swap=0,archive="archive_work_pending")
        with patch.object(p.os,"geteuid",return_value=1000),patch.object(p,"boot_id",return_value=BOOT),patch.object(p,"collect_smart",return_value=()),patch.object(p.kernel,"read",return_value=None),patch.object(p.resources,"read_observation",return_value=measured),patch.object(p,"read_linux_snapshot"):
            r=p._collect(MANIFEST)
        self.assertFalse(r.kernel_window_complete)
        self.assertFalse(r.raw_recovery_process_absent)
        self.assertIn("KERNEL_EVIDENCE_UNCLEAR",h.assess(r,None,r.checked_at,BOOT)["reasons"])
    def test_failed_smart_remains_unknown(self):
        measured=resources.observation(ram=8192,free=40000,memory=0,io=0,swap=0,archive="archive_work_pending")
        with patch.object(p.os,"geteuid",return_value=1000),patch.object(p,"boot_id",return_value=BOOT),patch.object(p,"collect_smart",side_effect=ValueError),patch.object(p.kernel,"read",return_value=None),patch.object(p.resources,"read_observation",return_value=measured),patch.object(p,"read_linux_snapshot"):
            r=p._collect(MANIFEST)
        self.assertFalse(r.smart_monitor_active)
        self.assertFalse(r.smart_allowlist_verified)
        self.assertEqual(r.smart,())

    def test_root_cannot_read_manifest(self):
        with patch.object(p.os,"geteuid",return_value=0,create=True),patch.object(p,"read_protected") as read:
            with self.assertRaises(ValueError):p.collect()
            read.assert_not_called()

    def test_cli_reports_aggregates_not_identifiers_or_authority(self):
        import io,json
        from contextlib import redirect_stdout
        measured=resources.observation(ram=8192,free=40000,memory=0,io=0,swap=0,archive="unknown")
        captured=h.Review(BOOT,NOW-1,4000,True,True,(h.Health("system",NOW-5,True),),
                          True,2,False,measured)
        out=io.StringIO()
        with patch.object(p,"collect",return_value=captured),patch.object(p,"boot_id",return_value=BOOT),patch.object(p.time,"time",return_value=NOW),redirect_stdout(out):
            self.assertEqual(p.main(["--local"]),0)
        data=json.loads(out.getvalue())
        self.assertFalse(data["authorizes_execution"])
        self.assertFalse(data["host_receipt_created"])
        self.assertEqual(data["kernel_error_count"],2)
        self.assertIn("KERNEL_EVIDENCE_UNCLEAR",data["reasons"])
        self.assertNotIn(BOOT,out.getvalue())
        self.assertNotIn("recorded",out.getvalue())

    def test_cli_unavailable_does_not_expose_exception_detail(self):
        import io,json
        from contextlib import redirect_stdout
        out=io.StringIO()
        with patch.object(p,"collect",side_effect=ValueError("private fixture")),redirect_stdout(out):
            self.assertEqual(p.main(["--local"]),2)
        data=json.loads(out.getvalue())
        self.assertEqual(data["state"],"unavailable")
        self.assertFalse(data["authorizes_execution"])
        self.assertNotIn("private fixture",out.getvalue())
