"""Private fixture receipts only; no live root evidence or new grants."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import project_scoped_evidence as e
import project_host_evidence as legacy
import project_regression as reg
from project_schedule import ScopedObservation, Schedule, Observation, preview, preview_scoped

BOOT="01234567-0123-4567-89ab-0123456789ab"
NOW=1000000
MONO=7200
POLICY="a"*64

class ReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.parent=self.root/e.DIRECTORY
        self.parent.mkdir(mode=0o700)
        self.path=self.parent/e.FILENAME
        self.record=dict(schema=e.SCHEMA,scope=e.PROFILE,boot_id=BOOT,project="alpha",
                         generation=3,policy=POLICY,source_digest=reg.SOURCE_DIGEST,
                         checked_at=NOW-1,expires_at=NOW+59,checked_boot=MONO-1,
                         expires_boot=MONO+59,scoped_review_passed=True)
    def write(self,**changes):
        self.path.write_text(json.dumps(self.record|changes))
        self.path.chmod(0o644)
    def read(self,now=NOW,uid=None,mono=None):
        return e._read_from(self.root,os.getuid() if uid is None else uid,now,BOOT,"alpha",3,POLICY,MONO+(now-NOW) if mono is None else mono)
    def test_exact_record_exclusive_expiry(self):
        self.write()
        self.assertEqual(self.read(),NOW-1)
        self.assertEqual(self.read(NOW+58),NOW-1)
        with self.assertRaises(ValueError):self.read(NOW+59)
    def test_all_scope_bindings(self):
        for change in (dict(project="beta"),dict(generation=2),dict(generation=True),
                       dict(policy="b"*64),dict(source_digest="b"*64),dict(scope=legacy.SCOPE),
                       dict(schema=legacy.SCHEMA),dict(boot_id="other"),dict(scoped_review_passed=1),
                       dict(scoped_review_passed=False),dict(host_verified_stable=True),
                       dict(rescue_state="inactive"),dict(checked_at=NOW+1),
                       dict(expires_at=NOW+60),dict(checked_at=True),
                       dict(checked_boot=True),dict(expires_boot=MONO+60),dict(schema="jotasks-scoped-evidence-v1")):
            with self.subTest(change=change):
                self.write(**change)
                with self.assertRaises(ValueError):self.read()
    def test_monotonic_expiry_and_clock_rollback(self):
        self.write()
        with self.assertRaises(ValueError):self.read(NOW,mono=MONO+59)
        with self.assertRaises(ValueError):self.read(NOW,mono=MONO+10)
        with self.assertRaises(ValueError):self.read(NOW+1,mono=MONO-2)
    def test_legacy_record_not_accepted_and_no_legacy_claim(self):
        self.path.write_text(json.dumps(dict(schema=legacy.SCHEMA,scope=legacy.SCOPE,
            boot_id=BOOT,checked_at=NOW-1,expires_at=NOW+10,
            host_verified_stable=True,rescue_state="inactive")))
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):self.read()
        self.write()
        with self.assertRaises(ValueError):legacy.validate(self.path.read_bytes(),NOW,BOOT)
    def test_size_duplicate_and_invalid_json(self):
        for raw in (b'{"schema":"x","schema":"y"}',b'{}',b'x'*2049,b'\xff'):
            self.path.write_bytes(raw);self.path.chmod(0o644)
            with self.assertRaises(ValueError):self.read()
    def test_custody_and_nonblocking_special_file(self):
        self.write()
        self.parent.chmod(0o777)
        with self.assertRaises(ValueError):self.read()
        self.parent.chmod(0o700)
        with self.assertRaises(ValueError):self.read(uid=os.getuid()+1)
        self.path.chmod(0o666)
        with self.assertRaises(ValueError):self.read()
        self.path.chmod(0o644)
        target=self.parent/"target"
        self.path.rename(target);self.path.symlink_to(target)
        with self.assertRaises(OSError):self.read()
        self.path.unlink();os.link(target,self.path)
        with self.assertRaises(ValueError):self.read()
        self.path.unlink();os.mkfifo(self.path,0o644)
        with self.assertRaises(ValueError):self.read()
    def test_reader_fixed_root_and_fail_closed(self):
        with patch.object(e,"_read_from",return_value=None) as read,patch.object(e,"boot_id",return_value=BOOT),patch.object(e.time,"time",return_value=NOW),patch.object(e,"boot_seconds",return_value=MONO):
            self.assertIsNone(e.read("alpha",3,POLICY))
        read.assert_called_once_with("/run",0,NOW,BOOT,"alpha",3,POLICY,MONO)
        for exc in (OSError(),ValueError(),RecursionError()):
            with patch.object(e,"_read_from",side_effect=exc):
                self.assertIsNone(e.read("alpha",3,POLICY))

class PlanTests(unittest.TestCase):
    def test_distinct_observations_and_freshness(self):
        from dataclasses import replace
        s=Schedule("alpha",3,POLICY,NOW,7)
        o=ScopedObservation(s.digest(),3,True,POLICY,True,NOW,(),0,frozenset(),0,True)
        v=preview_scoped(s,o,NOW)
        self.assertEqual(v["reason"],"candidate")
        self.assertIs(v["authorizes_execution"],False)
        self.assertEqual(preview(s,o,NOW)["reason"],"invalid_observation")
        old=Observation(s.digest(),3,True,POLICY,True,"inactive",NOW,(),0,frozenset(),0,True)
        self.assertEqual(preview_scoped(s,old,NOW)["reason"],"invalid_observation")
        for changed in (replace(o,scope_verified=False),replace(o,checked_at=NOW-61)):
            self.assertEqual(preview_scoped(s,changed,NOW)["reason"],"scoped_evidence_missing_or_stale")
        self.assertEqual(preview_scoped(s,replace(o,resource_denials=("IO_PRESSURE",)),NOW)["reason"],"resource_wait")
