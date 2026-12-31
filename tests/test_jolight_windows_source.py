# SPDX-License-Identifier: EUPL-1.2
"""Portable boundary tests; the Windows workflow executes the actual launchers."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
LAUNCHER=ROOT/'JoLight/scripts/windows/source_launcher.py'

def load_launcher():
    if not LAUNCHER.is_file():
        raise AssertionError('original Windows source launcher not present')
    spec=importlib.util.spec_from_file_location('windows_source_launcher',LAUNCHER)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

class WindowsSourceTests(unittest.TestCase):
    def test_external_fresh_venv_is_reserved_once(self):
        a=load_launcher()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);dest=root/'source venv'
            self.assertEqual(a.reserve_venv(dest),dest.resolve());self.assertTrue(dest.is_dir())
            marker=dest/'existing';marker.write_text('leave me')
            with self.assertRaises(ValueError): a.reserve_venv(dest)
            self.assertEqual(marker.read_text(),'leave me')
            with self.assertRaises(ValueError): a.reserve_venv(ROOT/'new-env')

    def test_existing_private_root_is_external_no_links(self):
        a=load_launcher()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);directory=root/'private state';directory.mkdir()
            self.assertEqual(a.external_directory(directory,existing=True),directory.resolve())
            for path in (ROOT,ROOT/'JoLight',Path('relative'),root/'not-created'):
                with self.subTest(path=path),self.assertRaises(ValueError): a.external_directory(path,existing=True)
            link=root/'alias'
            try: link.symlink_to(directory,target_is_directory=True)
            except OSError: return  # Windows accounts may lack symlink permission.
            with self.assertRaises(ValueError): a.external_directory(link,existing=True)

    def test_start_builds_only_virtual_public_source_command(self):
        a=load_launcher()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'PYTHONPATH':'foreign','OPENAI_API_KEY':'example','GITHUB_TOKEN':'example'}), \
             patch.object(a.subprocess,'run',return_value=subprocess.CompletedProcess([],0)) as run:
            private=Path(tmp)/'private state';private.mkdir()
            self.assertEqual(a.launch('start',private_root=private),0)
            args=run.call_args.args[0];kwargs=run.call_args.kwargs
            self.assertEqual(args,[sys.executable,'-s','-B','-m','JoLight.app_ui','--private-root',str(private.resolve())])
            self.assertEqual(kwargs['cwd'],ROOT)
            for name in ('PYTHONPATH','OPENAI_API_KEY','GITHUB_TOKEN'):
                self.assertNotIn(name,kwargs['env'])
            self.assertNotIn('--artnet-target',args)

    def test_private_state_cannot_overlap_runtime_venv(self):
        a=load_launcher()
        with tempfile.TemporaryDirectory() as tmp:
            venv=Path(tmp)/'venv';venv.mkdir();state=venv/'state';state.mkdir()
            with patch.object(a.sys,'prefix',str(venv)), patch.object(a.subprocess,'run') as run:
                with self.assertRaises(ValueError): a.launch('start',private_root=state)
                run.assert_not_called()

    def test_diagnostics_use_existing_doctor_and_propagate_exit(self):
        a=load_launcher()
        with patch.object(a.subprocess,'run',return_value=subprocess.CompletedProcess([],7)) as run:
            self.assertEqual(a.launch('doctor'),7)
            self.assertEqual(run.call_args.args[0],[sys.executable,'-s','-B','-m','JoLight.doctor','--strict'])

    def test_zero_discovered_tests_cannot_pass(self):
        a=load_launcher()
        with patch.object(a.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'Ran 0 tests in 0s\nOK')):
            self.assertNotEqual(a.launch('test'),0)

    def test_no_arbitrary_module_or_hardware_action(self):
        a=load_launcher()
        with patch.object(a.subprocess,'run') as run:
            with self.assertRaises(ValueError): a.launch('network')
            with self.assertRaises(ValueError): a.launch('start')
            run.assert_not_called()
