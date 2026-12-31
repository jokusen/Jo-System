"""Scratch-only layout observation; no root execution, installation or grants."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from test_runner_upgrade import upgrade as u

class LayoutReview(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)/'codex'
        self.version=self.root/'releases'/u.CODEX_LAYOUT_VERSION
        self.version.mkdir(parents=True,mode=0o700)
        for d in (self.root,self.root/"releases",self.version):d.chmod(0o700)
        self.bin=self.version/u.CODEX_LAYOUT_BINARY
        self.bin.write_bytes(b'fixture')
        self.bin.chmod(0o555)
        # Fixture custody only; production checks remain root-bound.
        def protected(p,uid):
            while p!=self.root.parent:
                s=p.lstat()
                if not p.is_dir() or p.is_symlink() or s.st_mode&0o022:
                    raise ValueError('UNTRUSTED_PARENT')
                p=p.parent
        for key,value in [('protected',protected),('CODEX_LAYOUT_SIZE',7),('CODEX_LAYOUT_GID',os.getgid()),
                          ('CODEX_LAYOUT_SHA',hashlib.sha256(b'fixture').hexdigest())]:
            a=patch.object(u,key,value);a.start();self.addCleanup(a.stop)
    def check(self):
        return u.review_codex_layout(self.root,os.getuid())
    def test_exact_runtime(self):
        self.check()
    def test_optional_absent(self):
        u.review_codex_layout(self.root.parent/'absent',os.getuid())
    def test_unknown_extra_rejected(self):
        for parent in (self.root,self.root/'releases',self.version):
            extra=parent/'unknown';extra.touch()
            with self.assertRaisesRegex(ValueError,'MANAGED_CODEX_LAYOUT_UNKNOWN'):
                u.review_codex_layout(self.root,os.getuid())
            extra.unlink()
    def test_writable_directory_rejected(self):
        self.version.chmod(0o777)
        with self.assertRaisesRegex(ValueError,'UNTRUSTED_PARENT'):
            u.review_codex_layout(self.root,os.getuid())
    def test_changed_binary_rejected(self):
        self.bin.chmod(0o755)
        self.bin.write_bytes(b'altered')
        self.bin.chmod(0o555)
        with self.assertRaisesRegex(ValueError,'MANAGED_CODEX_'):
            u.review_codex_layout(self.root,os.getuid())
    def test_writable_binary_rejected(self):
        self.bin.chmod(0o755)
        with self.assertRaisesRegex(ValueError,'MANAGED_CODEX_METADATA'):
            u.review_codex_layout(self.root,os.getuid())
    def test_symlink_rejected(self):
        self.bin.unlink();self.bin.symlink_to('/dev/null')
        with self.assertRaises(OSError):
            u.review_codex_layout(self.root,os.getuid())

    def test_hardlink_rejected(self):
        os.link(self.bin,self.root.parent/'other')
        with self.assertRaisesRegex(ValueError,'MANAGED_CODEX_METADATA'):
            self.check()

    def test_wrong_owner_rejected(self):
        with self.assertRaisesRegex(ValueError,'MANAGED_CODEX_METADATA'):
            u.review_codex_layout(self.root,os.getuid()+1)


class TransactionLayoutIntegration(unittest.TestCase):
    def setUp(self):
        from test_managed_upgrade import ManagedFlowTests
        f=ManagedFlowTests('test_rehearsal_rollback_and_final_switch_never_create_grants')
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f=f
        self.root=f.f.opt/'codex'
        self.bin=self.root/'releases'/u.CODEX_LAYOUT_VERSION/u.CODEX_LAYOUT_BINARY
        self.bin.parent.mkdir(parents=True,mode=0o700)
        for d in (self.root,self.root/"releases",self.bin.parent):d.chmod(0o700)
        self.bin.write_bytes(b'fixture')
        self.bin.chmod(0o555)
        for key,value in [('CODEX_LAYOUT_SIZE',7),('CODEX_LAYOUT_GID',os.getgid()),
                          ('CODEX_LAYOUT_SHA',hashlib.sha256(b'fixture').hexdigest())]:
            a=patch.object(u,key,value);a.start();self.addCleanup(a.stop)

    def test_known_runtime_preserved_during_scratch_install_and_rollback(self):
        before=self.bin.stat()
        self.f.tx.install()
        self.f.tx.restore_managed('operator')
        self.assertEqual(self.bin.read_bytes(),b'fixture')
        self.assertEqual((self.bin.stat().st_ino,self.bin.stat().st_mode),
                         (before.st_ino,before.st_mode))
        self.assertEqual(self.f.tx.alias.readlink(),self.f.oldowner)

    def test_unknown_top_level_still_denied(self):
        (self.f.f.opt/'unknown').mkdir()
        with self.assertRaisesRegex(ValueError,'MANAGED_LAYOUT_UNKNOWN'):
            self.f.tx.layout_managed()

    def test_unknown_runtime_content_still_denied(self):
        (self.bin.parent/'unknown').touch()
        with self.assertRaisesRegex(ValueError,'MANAGED_CODEX_LAYOUT_UNKNOWN'):
            self.f.tx.layout_managed()
