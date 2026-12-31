"""Private tiny fixture executables. No native binary execution or installation."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import project_pinned_launcher as p

class PinTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.parent=self.root/"bin"
        self.parent.mkdir(mode=0o700)
        self.path=self.parent/"codex"
        self.raw=b"fixture"
        self.path.write_bytes(self.raw)
        self.path.chmod(0o555)
        self.digest=hashlib.sha256(self.raw).hexdigest()
        p._verified_digest.cache_clear()
        self.addCleanup(p._verified_digest.cache_clear)
    def verify(self,uid=None):
        return p._verify(self.path,os.getuid() if uid is None else uid,len(self.raw),self.digest,anchor=self.root)
    def test_exact_pin_and_cache(self):
        self.assertEqual(self.verify(),self.path)
        self.assertEqual(self.verify(),self.path)
        self.assertEqual(p._verified_digest.cache_info().hits,1)
    def test_changed_same_size_content_denies(self):
        self.verify()
        self.path.chmod(0o755)
        self.path.write_bytes(b"changed")
        self.path.chmod(0o555)
        with self.assertRaises(ValueError):self.verify()
    def test_bad_mode_owner_and_extra_runtime_file(self):
        with self.assertRaises(ValueError):self.verify(uid=os.getuid()+1)
        self.path.chmod(0o755)
        with self.assertRaises(ValueError):self.verify()
        self.path.chmod(0o555)
        (self.parent/"extra").write_text("fixture")
        with self.assertRaises(ValueError):self.verify()
    def test_symlink_hardlink_and_writable_parent(self):
        self.parent.chmod(0o777)
        with self.assertRaises(ValueError):self.verify()
        self.parent.chmod(0o700)
        target=self.root/"target"
        self.path.rename(target)
        self.path.symlink_to(target)
        with self.assertRaises(ValueError):self.verify()
        self.path.unlink()
        os.link(target,self.path)
        with self.assertRaises(ValueError):self.verify()
    def test_no_fallback_and_fixed_binding(self):
        with patch.object(p,"_verify",side_effect=FileNotFoundError()) as read:
            self.assertFalse(p.available())
            read.assert_called_once_with(p.PATH,0,p.SIZE,p.SHA256)
        self.assertEqual(p.binding()[3],p.SHA256)
    def test_reserve_space(self):
        self.assertEqual(p.space_required(p.RESERVE),p.SIZE+16*1024**2)
        self.assertEqual(p.space_required(p.RESERVE+p.SIZE+16*1024**2),0)
        with self.assertRaises(ValueError):p.space_required(True)
