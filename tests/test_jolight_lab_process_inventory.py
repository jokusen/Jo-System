from __future__ import annotations

import contextlib
from io import StringIO
import json
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from JoLight.lab_qlc_process_inventory import (
    ProcessObservation, ProcessInventoryDenied,
    _validate_by_id, summarize_process_candidates, inspect_linux_proc, main,
)

TARGET = "/dev/ttyUSB0"
CHARDEV = 4242
SERIAL_PATH = "/dev/serial/by-id/usb-FTDI_TEST-if00-port0"


def record(pid, name, *targets, complete=True, rdev=None):
    numbers = (CHARDEV,) if targets else ()
    if rdev is not None:
        numbers = (rdev,)
    return ProcessObservation(pid, name, tuple(targets), complete, numbers)


def check(*records, complete=True):
    return summarize_process_candidates(
        tuple(records), target_tty_path=TARGET,
        target_tty_rdev=CHARDEV, enumeration_complete=complete)


class ReadOnlyQLCProcessInventoryTests(unittest.TestCase):
    def test_normal_qlc_stopped_is_never_hardware_authorized(self):
        report = check(record(1, "init"), record(100, "jopower"))
        self.assertEqual(report["qlc_process_count"], 0)
        self.assertFalse(report["duplicate_qlc_processes"])
        self.assertFalse(report["tty_writer_conflict_observed"])
        self.assertTrue(report["process_observations_complete"])
        self.assertFalse(report["real_hardware_ready"])
        self.assertFalse(report["usb_bus_writers_absence_proven"])
        self.assertFalse(report["artnet_writer_exclusivity_proven"])
        self.assertFalse(report["independent_blackout_verified"])
        self.assertNotIn(TARGET, json.dumps(report))

    def test_qlc_running_is_observed_not_authorized(self):
        report = check(record(3, "qlcplus", TARGET))
        self.assertEqual(report["qlc_process_count"], 1)
        self.assertEqual(report["tty_process_count"], 1)
        self.assertFalse(report["tty_writer_conflict_observed"])
        self.assertFalse(report["real_hardware_ready"])

    def test_duplicate_qlc_detected(self):
        report = check(record(11, "qlcplus", TARGET), record(12, "qlcplus"))
        self.assertTrue(report["duplicate_qlc_processes"])
        self.assertEqual(report["qlc_process_count"], 2)

    def test_other_character_device_users_are_conflicts(self):
        for users in (
            (record(1, "python", TARGET),),
            (record(1, "qlcplus", TARGET), record(2, "dmxdesktop", TARGET)),
            (record(1, "olad", TARGET),),
        ):
            with self.subTest(users=users):
                report = check(*users)
                self.assertTrue(report["tty_writer_conflict_observed"])
                self.assertGreater(report["non_qlc_tty_process_count"],0)

    def test_device_identity_detects_alias_or_bind_mount(self):
        # /proc fd path is different, but character-device st_rdev matches.
        report = check(record(8, "other", "/dev/pts/not-ttyUSB0",
                              rdev=CHARDEV))
        self.assertEqual(report["tty_process_count"], 1)
        self.assertTrue(report["tty_writer_conflict_observed"])
        other = check(record(8, "other", TARGET, rdev=CHARDEV + 1))
        self.assertEqual(other["tty_process_count"], 0)

    def test_unreadable_or_racing_process_is_not_a_complete_scan(self):
        for recs, complete in (
            ((record(1,"qlcplus",complete=False),),True),
            ((record(1,"qlcplus"),),False),
        ):
            with self.subTest(recs=recs,complete=complete):
                report=check(*recs, complete=complete)
                self.assertEqual(report["state"], "inventory_incomplete")
                self.assertFalse(report["process_observations_complete"])
                self.assertFalse(report["real_hardware_ready"])

    def test_reject_invalid_target_or_table_types(self):
        for target in ("ttyUSB0", "", "/etc/passwd"):
            with self.subTest(target=target), self.assertRaises(ProcessInventoryDenied):
                summarize_process_candidates((), target_tty_path=target,
                                             target_tty_rdev=CHARDEV,
                                             enumeration_complete=True)
        for invalid in (None, [], ["qlcplus"], ("str",)):
            with self.subTest(invalid=invalid), self.assertRaises(ProcessInventoryDenied):
                summarize_process_candidates(invalid, target_tty_path=TARGET,
                                             target_tty_rdev=CHARDEV,
                                             enumeration_complete=True)
        with self.assertRaises(ProcessInventoryDenied):
            summarize_process_candidates((),target_tty_path=TARGET,
                                         target_tty_rdev=-1,
                                         enumeration_complete=True)

    @unittest.skipUnless(sys.platform == "linux", "Linux /proc only")
    def test_procfs_snapshot_always_flags_unknown_global_visibility(self):
        # A PID-namespace or hidepid procfs can silently omit processes.
        # A fake, fully readable local view is NOT a global certificate.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proc = root/"42"
            proc.mkdir()
            (proc/"comm").write_text("qlcplus\n",encoding="utf-8")
            (proc/"fd").mkdir()
            with patch("JoLight.lab_qlc_process_inventory._validate_by_id",
                       return_value=("/dev/ttyUSB0", CHARDEV)):
                from JoLight.lab_qlc_process_inventory import inspect_linux_proc
                status = inspect_linux_proc(
                    root, device_by_id=SERIAL_PATH)
            self.assertEqual(status["qlc_process_count"],1)
            self.assertEqual(status["state"],"inventory_incomplete")
            self.assertFalse(status["process_observations_complete"])
            self.assertFalse(status["procfs_global_visibility_verified"])
            self.assertFalse(status["real_hardware_ready"])

    @unittest.skipUnless(sys.platform == "linux", "Linux /proc only")
    def test_strict_by_id_symlink_disallows_traversal_alias_and_devices(self):
        for value in (
            "/dev/serial/by-id/../../zero",
            "/dev/serial/by-id/../by-id/not-symlink",
            "/dev/serial/by-id/./not-symlink",
            "/dev/serial/by-id//not-symlink",
            "/dev/ttyUSB0",
            "/dev/serial/by-id",
        ):
            with self.subTest(value=value), self.assertRaisesRegex(
                    ProcessInventoryDenied, "EXPECTED_BY_ID_PATH_REQUIRED"):
                _validate_by_id(value)
        with self.assertRaisesRegex(
                ProcessInventoryDenied, "EXPECTED_BY_ID_PATH_REQUIRED"):
            _validate_by_id("/dev/serial/by-id/unknown")

    @unittest.skipUnless(sys.platform == "linux", "Linux /proc only")
    def test_host_inventory_never_opens_serial_network_or_starts_process(self):
        with patch("socket.socket",side_effect=AssertionError("network forbidden")), \
             patch("serial.Serial",side_effect=AssertionError("DMX forbidden")), \
             patch("subprocess.Popen",side_effect=AssertionError("QLC forbidden")):
            with self.assertRaises(ProcessInventoryDenied):
                inspect_linux_proc(device_by_id="/dev/serial/by-id/missing")

    def test_cli_blocked_keeps_all_safety_nonproof_flags(self):
        out=StringIO()
        with contextlib.redirect_stdout(out):
            code=main(["--device-by-id",SERIAL_PATH])
        self.assertEqual(code,3)
        data=json.loads(out.getvalue())
        self.assertEqual(data["state"], "blocked")
        for field in (
            "real_hardware_ready", "usb_bus_writers_absence_proven",
            "artnet_writer_exclusivity_proven", "independent_blackout_verified",
            "process_observations_complete",
            "procfs_global_visibility_verified",
        ):
            self.assertIs(data[field], False)
        self.assertNotIn(SERIAL_PATH,out.getvalue())


if __name__ == "__main__":
    unittest.main()
