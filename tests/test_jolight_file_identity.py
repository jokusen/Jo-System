# SPDX-License-Identifier: EUPL-1.2
"""Windows path/descriptor timestamp semantics without weakening file binding."""
from pathlib import Path
from types import SimpleNamespace
import os
import tempfile
import unittest
from unittest.mock import patch

from JoLight import file_identity as f

class FileIdentityTests(unittest.TestCase):
    def info(self, source, **changes):
        keys=('st_mode','st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns')
        values={k:getattr(source,k) for k in keys}
        values.update(changes)
        return SimpleNamespace(**values)

    def test_windows_path_and_open_handle_ctime_are_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'synthetic.txt';path.write_text('fixture')
            before=path.lstat()
            with path.open('rb') as stream, patch.object(f,'_IS_WINDOWS',True):
                real=os.fstat(stream.fileno())
                # Approximate Python/Windows path vs descriptor timestamp semantics.
                descriptor=self.info(real,st_ctime_ns=before.st_ctime_ns+100)
                with patch.object(f.os,'fstat',return_value=descriptor):
                    opened=f.bind_regular_file(path,before,stream)
                    self.assertTrue(f.unchanged_regular_file(path,before,stream,opened))
                # A changed descriptor, path, size, or actual identity is still rejected.
                with patch.object(f.os,'fstat',return_value=self.info(descriptor,st_ctime_ns=descriptor.st_ctime_ns+100)):
                    self.assertFalse(f.unchanged_regular_file(path,before,stream,opened))
                for field in ('st_ino','st_dev','st_size','st_mtime_ns'):
                    with self.subTest(field=field),patch.object(f.os,'fstat',return_value=self.info(descriptor,**{field:getattr(descriptor,field)+1})):
                        with self.assertRaises(ValueError): f.bind_regular_file(path,before,stream)
                with patch.object(f.os,'fstat',return_value=descriptor):
                    with patch.object(Path,'lstat',return_value=self.info(before,st_ctime_ns=before.st_ctime_ns+1)):
                        self.assertFalse(f.unchanged_regular_file(path,before,stream,opened))

    def test_posix_still_requires_cross_api_ctime(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'synthetic.txt';path.write_text('fixture');before=path.lstat()
            with path.open('rb') as stream, patch.object(f,'_IS_WINDOWS',False):
                real=os.fstat(stream.fileno())
                with patch.object(f.os,'fstat',return_value=self.info(real,st_ctime_ns=before.st_ctime_ns+1)):
                    with self.assertRaises(ValueError): f.bind_regular_file(path,before,stream)
