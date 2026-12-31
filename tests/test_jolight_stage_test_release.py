# SPDX-License-Identifier: EUPL-1.2
"""Synthetic Git staging tests; actual stage acceptance runs separately in CI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'JoLight/scripts/linux/stage_test_release.sh'

# Deliberately minimal synthetic acceptance contract. Integration CI runs the
# real committed JoLight suite; this fixture tests staging, not JoLight itself.
ACCEPT = '''import argparse,json,os,pathlib
p=argparse.ArgumentParser();p.add_argument('--output-dir',type=pathlib.Path,required=True)
a=p.parse_args();a.output_dir.mkdir()
assert not os.environ.get('PYTHONPATH') and not os.environ.get('PYTHONOPTIMIZE')
r={'overall':'PASS','source_sha':os.environ['JOLIGHT_SOURCE_SHA'],'hardware_guard_verified':True,'physical_acceptance':False,'full_repository_ci':False,'quick':False,'steps':[{'status':'PASS'}]*19}
(a.output_dir/'selftest.json').write_text(json.dumps(r))
'''

@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux staging only')
class StageTests(unittest.TestCase):
    def git(self, repo, *args):
        return subprocess.check_output(['git','-C',str(repo),*args],text=True,stderr=subprocess.STDOUT).strip()

    def repository(self, root, *, symlink=False, export_ignore=False, acceptance=ACCEPT):
        repo=root/'source';repo.mkdir()
        self.git(repo,'init','-q'); self.git(repo,'config','user.name','Synthetic')
        self.git(repo,'config','user.email','synthetic@example.invalid')
        (repo/'JoLight').mkdir();(repo/'JoLight/software_acceptance.py').write_text(acceptance)
        (repo/'fixture.txt').write_text('committed bytes\n')
        tool=repo/'executable.sh'; tool.write_text('#!/bin/sh\nexit 0\n');tool.chmod(0o755)
        if symlink: (repo/'link').symlink_to('fixture.txt')
        if export_ignore: (repo/'.gitattributes').write_text('fixture.txt export-ignore\n')
        self.git(repo,'add','.');self.git(repo,'commit','-qm','synthetic')
        return repo,self.git(repo,'rev-parse','HEAD')

    def stage(self, repo, sha, dest, env=None):
        return subprocess.run(['bash',str(SCRIPT),str(repo),sha,str(dest),sys.executable],
                              capture_output=True,text=True,env=env,timeout=45)

    def test_bad_sha_rejected_before_destination_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp);repo,sha=self.repository(r);out=r/'out'
            p=self.stage(repo,'not-a-commit',out)
            self.assertNotEqual(p.returncode,0);self.assertFalse(out.exists())

    def test_exact_fresh_immutable_source_and_isolated_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp);repo,sha=self.repository(r);out=r/'out'
            (repo/'fixture.txt').write_text('dirty working copy\n')
            (repo/'untracked.txt').write_text('private untracked')
            hostile=r/'hostile';hostile.mkdir();marker=r/'hook-ran'
            (hostile/'sitecustomize.py').write_text(f'from pathlib import Path; Path({str(marker)!r}).touch()')
            p=self.stage(repo,sha,out,dict(os.environ,PYTHONPATH=str(hostile),PYTHONOPTIMIZE='1',TAR_OPTIONS='--invalid-option',GIT_DIR='/nonexistent'))
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)
            self.assertFalse(marker.exists());release=out/'releases'/sha
            self.assertEqual((release/'fixture.txt').read_text(),'committed bytes\n')
            self.assertFalse((release/'untracked.txt').exists());self.assertFalse((release/'.git').exists())
            self.assertEqual((release/'fixture.txt').stat().st_mode & 0o222,0)
            self.assertTrue((release/'executable.sh').stat().st_mode & 0o100)
            receipt=json.loads((out/'stage.json').read_text());self.assertEqual(receipt['source_sha'],sha)
            self.assertEqual(receipt['status'],'PASS');self.assertFalse(receipt['started'])
            self.assertFalse((out/'current').exists())
            # Never touch an already existing stage, even after a successful run.
            (release/'fixture.txt').chmod(0o644);(release/'fixture.txt').write_text('changed')
            p=self.stage(repo,sha,out);self.assertNotEqual(p.returncode,0)
            self.assertEqual((release/'fixture.txt').read_text(),'changed')
            # Restore test fixture permissions for TemporaryDirectory cleanup.
            for d,_,files in os.walk(release):
                os.chmod(d,0o700)
                for name in files: os.chmod(Path(d)/name,0o600)

    def test_symlink_in_source_or_destination_ancestor_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp);repo,sha=self.repository(r,symlink=True);out=r/'out'
            p=self.stage(repo,sha,out);self.assertNotEqual(p.returncode,0);self.assertFalse((out/'stage.json').exists())
            target=r/'outside';target.mkdir();(r/'alias').symlink_to(target,target_is_directory=True)
            p=self.stage(repo,sha,r/'alias'/'new');self.assertNotEqual(p.returncode,0)
            self.assertFalse((target/'new').exists())

    def test_failed_or_wrong_source_acceptance_never_seals_stage(self):
        for source in (ACCEPT.replace("'overall':'PASS'","'overall':'FAIL'"), ACCEPT.replace("os.environ['JOLIGHT_SOURCE_SHA']","'0'*40")):
            with self.subTest(source=source[-80:]),tempfile.TemporaryDirectory() as tmp:
                r=Path(tmp);repo,sha=self.repository(r,acceptance=source);out=r/'out'
                p=self.stage(repo,sha,out);self.assertNotEqual(p.returncode,0)
                self.assertFalse((out/'stage.json').exists());self.assertFalse((out/'releases'/sha).exists())

    def test_export_ignore_does_not_silently_drop_committed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp);repo,sha=self.repository(r,export_ignore=True);out=r/'out'
            p=self.stage(repo,sha,out);self.assertEqual(p.returncode,0,p.stdout+p.stderr)
            release=out/'releases'/sha;self.assertTrue((release/'fixture.txt').is_file())
            for d,_,files in os.walk(release):
                os.chmod(d,0o700)
                for name in files: os.chmod(Path(d)/name,0o600)
