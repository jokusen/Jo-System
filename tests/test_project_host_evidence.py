# SPDX-License-Identifier: EUPL-1.2
"""Private fixture paths; never publish an actual root host receipt."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from JoTasks import project_host_evidence as e

BOOT="01234567-0123-4567-89ab-0123456789ab"
NOW=1000000

@unittest.skipUnless(os.name=="posix", "POSIX custody fixtures")
class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.parent=self.root/e.DIRECTORY
        self.parent.mkdir(mode=0o700)
        self.path=self.parent/e.FILENAME
        self.record=dict(schema=e.SCHEMA,scope=e.SCOPE,boot_id=BOOT,
                         checked_at=NOW-1,expires_at=NOW+299,
                         host_verified_stable=True,rescue_state="inactive")

    def write(self,**changes):
        self.path.write_text(json.dumps(self.record|changes))
        self.path.chmod(0o644)

    def read(self,now=NOW,boot=BOOT,uid=None):
        return e._read_from(self.root,os.getuid() if uid is None else uid,now,boot)

    def test_exact_record(self):
        self.write()
        self.assertEqual(self.read(),(True,"inactive",NOW-1))

    def test_wrong_boot_scope_or_verdict(self):
        for v in (dict(boot_id="f"*36),dict(scope="other"),dict(schema="other"),
                  dict(host_verified_stable=1),dict(rescue_state="unknown"),
                  dict(rescue_state="active"),dict(extra="no")):
            self.write(**v)
            with self.assertRaises(ValueError):self.read()

    def test_freshness_exclusive_expiry_and_future(self):
        for v in (dict(expires_at=NOW),dict(checked_at=NOW+1),
                  dict(expires_at=NOW+300),dict(checked_at=True),
                  dict(expires_at=float("nan"))):
            self.write(**v)
            with self.assertRaises(ValueError):self.read()
        self.write(checked_at=NOW,expires_at=NOW+300)
        self.assertEqual(self.read(NOW+299),(True,"inactive",NOW))
        with self.assertRaises(ValueError):self.read(NOW+300)

    def test_duplicate_keys_size_and_invalid_json(self):
        for raw in (b'{"schema":"a","schema":"b"}',b'{}',b'x'*2049,b'\xff'):
            self.path.write_bytes(raw)
            self.path.chmod(0o644)
            with self.assertRaises(ValueError):self.read()

    def test_symlinks_hardlinks_and_unsafe_mode(self):
        self.write()
        target=self.parent/"target"
        self.path.rename(target)
        self.path.symlink_to(target)
        with self.assertRaises(OSError):self.read()
        self.path.unlink()
        os.link(target,self.path)
        with self.assertRaises(ValueError):self.read()
        target.unlink()
        self.path.chmod(0o666)
        with self.assertRaises(ValueError):self.read()

    def test_untrusted_directory_or_owner(self):
        self.write()
        self.parent.chmod(0o777)
        with self.assertRaises(ValueError):self.read()
        self.parent.chmod(0o700)
        with self.assertRaises(ValueError):self.read(uid=os.getuid()+1)
        self.parent.rename(self.root/"elsewhere")
        self.parent.symlink_to(self.root/"elsewhere")
        with self.assertRaises(OSError):self.read()

    def test_special_file_no_block(self):
        os.mkfifo(self.path,0o644)
        with self.assertRaises(ValueError):self.read()

    def test_missing_and_read_error_fail_closed(self):
        for exc in (FileNotFoundError(),PermissionError(),ValueError(),RecursionError()):
            with patch.object(e,"_read_from",side_effect=exc):
                self.assertIsNone(e.read())

    def test_public_reader_fixed_root_and_uid(self):
        with patch.object(e,"_read_from",return_value=None) as read,patch.object(e,"boot_id",return_value=BOOT),patch.object(e.time,"time",return_value=NOW):
            self.assertIsNone(e.read())
        read.assert_called_once_with("/run",0,NOW,BOOT)

    def test_unsupported_custody_is_not_a_weaker_open(self):
        with patch.object(e,"CUSTODY_SUPPORTED",False),patch.object(e.os,"open") as op:
            with self.assertRaises(ValueError):e._read_from(self.root,os.getuid(),NOW,BOOT)
            op.assert_not_called()
