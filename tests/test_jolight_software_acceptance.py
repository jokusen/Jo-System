# SPDX-License-Identifier: EUPL-1.2
"""Original self-test acceptance boundaries adapted to the public checkout."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from JoLight import software_acceptance as a


@unittest.skipUnless(os.name == "posix", "guarded acceptance requires POSIX process groups")
class SoftwareAcceptanceTests(unittest.TestCase):
    def test_existing_report_and_checkout_are_never_deleted_or_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); old=root/'existing';old.mkdir();marker=old/'old.json';marker.write_text('old')
            link=root/'linked';link.symlink_to(old,target_is_directory=True)
            for path in (old,link,a.ROOT/'config',Path('relative'),root/'x'/'..'/'new'):
                with self.subTest(path=path),self.assertRaises(ValueError):
                    a._prepare_output_dir(path)
            self.assertEqual(marker.read_text(),'old')
            fresh=a._prepare_output_dir(root/'fresh');self.assertTrue(fresh.is_dir())

    def test_guarded_environment_separates_operator_settings_and_credentials(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{
                'HOME':'foreign-home','PYTHONPATH':'foreign','OPENAI_API_KEY':'example-secret',
                'GITHUB_TOKEN':'example-secret','JOLIGHT_RECIPE_OVERLAY':'foreign','PYTEST_PLUGINS':'foreign'}):
            env=a._guarded_env(Path(tmp))
        self.assertEqual(env['HOME'],tmp)
        self.assertEqual(env['PYTHONPATH'],str(a.GUARD_DIR))
        for forbidden in ('OPENAI_API_KEY','GITHUB_TOKEN','JOLIGHT_RECIPE_OVERLAY','PYTEST_PLUGINS'):
            self.assertNotIn(forbidden,env)
        self.assertEqual(env['JOLIGHT_SELFTEST_HARDWARE_GUARD'],'1')

    def test_original_low_level_guard_is_probed_in_actual_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc=subprocess.run(a._hardware_probe_command(sys.executable),cwd=a.ROOT,
                                env=a._guarded_env(Path(tmp)),capture_output=True,text=True,timeout=20)
        self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
        self.assertIn('[PASS] hardware-free network guard active',proc.stdout)

    def test_zero_discovered_tests_cannot_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);log=root/'logs';log.mkdir()
            out=a._run_step('fixture',[sys.executable,'-c',"print('Ran 0 tests in 0s')",'unittest'],log_dir=log,home=root,timeout=2)
            self.assertEqual(out.status,'FAIL');self.assertIn('no tests',out.note)

    @unittest.skipUnless(os.name == 'posix', 'POSIX process groups')
    def test_timed_out_step_stops_nested_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); log=root/'logs'; log.mkdir(); marker=root/'late-marker'
            child="import time,pathlib,sys; time.sleep(0.7); pathlib.Path(sys.argv[1]).write_text('late')"
            parent="import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); time.sleep(3)"
            result=a._run_step('nested', [sys.executable,'-c',parent,child,str(marker)],
                               log_dir=log,home=root,timeout=0.25)
            self.assertEqual(result.status,'FAIL'); self.assertIn('timeout',result.note)
            time.sleep(0.9)
            self.assertFalse(marker.exists(),'timed-out descendant kept running')

    def test_quick_is_incomplete_even_when_all_selected_steps_pass(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(a,'_git_head',return_value='a'*40), \
             patch.object(a,'_git_worktree_issue',return_value=None), patch.dict(os.environ,{'JOLIGHT_SOURCE_SHA':'a'*40}), \
             patch.object(a,'_run_step',side_effect=lambda name,command,**kw:a.StepResult(name,command,'PASS',0,0.,True)) as steps:
            out=Path(tmp)/'report';self.assertEqual(a.main(['--quick','--output-dir',str(out)]),1)
            report=json.loads((out/'selftest.json').read_text());self.assertEqual(report['overall'],'INCOMPLETE')
            self.assertFalse(report['physical_acceptance']);self.assertFalse(report['full_repository_ci'])
            self.assertEqual(steps.call_count,len(a.QUICK_SUITES)+2)

    def test_source_mismatch_stops_before_children(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(a,'_git_head',return_value='a'*40), \
             patch.dict(os.environ,{'JOLIGHT_SOURCE_SHA':'b'*40}),patch.object(a,'_run_step') as step:
            out=Path(tmp)/'report';self.assertEqual(a.main(['--output-dir',str(out)]),1)
            self.assertEqual(json.loads((out/'selftest.json').read_text())['overall'],'FAIL');step.assert_not_called()

    def test_failed_boundary_probe_writes_report_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(a,'_git_head',return_value='a'*40), \
             patch.object(a,'_git_worktree_issue',return_value=None),patch.dict(os.environ,{'JOLIGHT_SOURCE_SHA':'a'*40}), \
             patch.object(a,'_run_step',return_value=a.StepResult('guard',[],'FAIL',1,0.,True,'probe failed')) as step:
            out=Path(tmp)/'report';self.assertEqual(a.main(['--output-dir',str(out)]),1)
            report=json.loads((out/'selftest.json').read_text());self.assertFalse(report['hardware_guard_verified'])
            self.assertEqual(len(report['steps']),1);step.assert_called_once()

    def test_source_change_after_successful_steps_cannot_pass(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(a,'_git_head',side_effect=['a'*40,'b'*40]), \
             patch.object(a,'_git_worktree_issue',return_value=None),patch.dict(os.environ,{'JOLIGHT_SOURCE_SHA':'a'*40}), \
             patch.object(a,'_run_step',side_effect=lambda name,command,**kw:a.StepResult(name,command,'PASS',0,0.,True)):
            out=Path(tmp)/'report';self.assertEqual(a.main(['--output-dir',str(out)]),1)
            report=json.loads((out/'selftest.json').read_text());self.assertEqual(report['overall'],'FAIL')
            self.assertEqual(report['steps'][-1]['name'],'Source postflight')
