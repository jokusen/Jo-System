"""Offline gates for the single-use Codex PR44 host acceptance command."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch
import codex_native as native
import host_acceptance_pr44 as host


class HostAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.triple,self.platform=native.platform_target()
        self.version=native.VERSION+'-'+self.platform.removeprefix('codex-')
        self.package=self.root/'node_modules/@openai/codex'
        self.wrapper=self.package/'bin/codex.js'
        self.wrapper.parent.mkdir(parents=True)
        wrapper=b'#!/usr/bin/env node\nprocess.exit(71);\n'
        self.wrapper.write_bytes(wrapper)
        self.wrapper.chmod(0o700)
        pin=patch.object(native,'NPM_WRAPPER_SHA256',hashlib.sha256(wrapper).hexdigest())
        pin.start()
        self.addCleanup(pin.stop)
        (self.package/'package.json').write_text(json.dumps({
            'name':'@openai/codex','version':native.VERSION,
            'optionalDependencies':{
                '@openai/'+self.platform:'npm:@openai/codex@'+self.version
            }
        }))
        self.platform_dir=self.root/'node_modules/@openai'/self.platform
        self.platform_dir.mkdir()
        self.meta=self.platform_dir/'package.json'
        self.meta.write_text(json.dumps({
            'name':'@openai/codex','version':self.version
        }))
        self.meta.chmod(0o664)
        binary=self.platform_dir/'vendor'/self.triple/'bin/codex'
        binary.parent.mkdir(parents=True)
        shutil.copyfile(shutil.which('true'),binary)
        binary.chmod(0o700)

    def test_valid_upstream_identity_hardens_only_manifest(self):
        real,target=host.verify_wrapper_and_harden_platform(self.wrapper)
        self.assertEqual(real,self.wrapper.resolve())
        self.assertEqual(target.name,'codex')
        self.assertEqual(stat.S_IMODE(self.meta.stat().st_mode),0o644)
        host.verify_wrapper_and_harden_platform(self.wrapper)
        self.assertEqual(stat.S_IMODE(self.meta.stat().st_mode),0o644)

    def test_group_writable_verified_native_elf_is_hardened(self):
        binary=self.platform_dir/'vendor'/self.triple/'bin/codex'
        binary.chmod(0o775)
        real,target=host.verify_wrapper_and_harden_platform(self.wrapper)
        self.assertEqual(target,binary.resolve())
        self.assertEqual(stat.S_IMODE(binary.stat().st_mode),0o755)
        self.assertEqual(stat.S_IMODE(self.meta.stat().st_mode),0o644)

    def test_world_writable_native_elf_fails_without_mutation(self):
        binary=self.platform_dir/'vendor'/self.triple/'bin/codex'
        binary.chmod(0o777)
        with self.assertRaisesRegex(host.Stop,'NATIVE_MODE_UNEXPECTED'):
            host.verify_wrapper_and_harden_platform(self.wrapper)
        self.assertEqual(stat.S_IMODE(binary.stat().st_mode),0o777)

    def test_non_elf_native_cannot_be_permission_repaired(self):
        binary=self.platform_dir/'vendor'/self.triple/'bin/codex'
        binary.write_bytes(b'NOT_AN_ELF_FILE')
        binary.chmod(0o775)
        with self.assertRaisesRegex(host.Stop,'NATIVE_ELF_INVALID'):
            host.verify_wrapper_and_harden_platform(self.wrapper)
        self.assertEqual(stat.S_IMODE(binary.stat().st_mode),0o775)

    def test_symlink_native_rejected_without_chmod(self):
        binary=self.platform_dir/'vendor'/self.triple/'bin/codex'
        actual=binary.with_name('codex-real')
        binary.rename(actual)
        actual.chmod(0o775)
        binary.symlink_to(actual)
        with self.assertRaises(OSError):
            host.verify_wrapper_and_harden_platform(self.wrapper)
        self.assertEqual(stat.S_IMODE(actual.stat().st_mode),0o775)

    def test_mismatched_published_name_does_not_chmod(self):
        self.meta.write_text(json.dumps({
            'name':'@openai/'+self.platform,'version':self.version
        }))
        with self.assertRaises(host.Stop):
            host.verify_wrapper_and_harden_platform(self.wrapper)
        self.assertEqual(stat.S_IMODE(self.meta.stat().st_mode),0o664)

    def test_wrong_root_alias_does_not_chmod(self):
        p=self.package/'package.json'
        data=json.loads(p.read_text())
        data['optionalDependencies']['@openai/'+self.platform]='npm:@openai/codex@0.159.0'
        p.write_text(json.dumps(data))
        with self.assertRaises(host.Stop):
            host.verify_wrapper_and_harden_platform(self.wrapper)
        self.assertEqual(stat.S_IMODE(self.meta.stat().st_mode),0o664)

    def test_world_writable_optional_manifest_stays_unmodified(self):
        self.meta.chmod(0o666)
        with self.assertRaises(host.Stop):
            host.verify_wrapper_and_harden_platform(self.wrapper)
        self.assertEqual(stat.S_IMODE(self.meta.stat().st_mode),0o666)

    def test_preflight_failure_cannot_reach_model(self):
        with patch.object(host,'verify_checkout'),patch.object(
            host,'verify_wrapper_and_harden_platform',
            return_value=(self.wrapper,self.wrapper)),patch.object(
            host,'check_native_version',side_effect=host.Stop('NATIVE_VERSION_MISMATCH')),patch.object(
            host,'mark_one_model_attempt') as mark,patch.object(
            host.provider,'run_readonly_probe') as run:
            with self.assertRaises(host.Stop):
                host.main(['script','0'*40,'--run-once'])
        mark.assert_not_called()
        run.assert_not_called()

    def test_run_once_marker_refuses_repeat(self):
        with patch.object(Path,'home',return_value=self.root):
            host.mark_one_model_attempt('0'*40)
            marker=self.root/'.local/state/jotasks-host-acceptance/pr44-model-attempt.started'
            self.assertTrue(marker.exists())
            with self.assertRaisesRegex(host.Stop,'MODEL_ALREADY_ATTEMPTED'):
                host.mark_one_model_attempt('1'*40)

    def test_legacy_marker_blocks_new_commit_model_attempt(self):
        with patch.object(Path,'home',return_value=self.root):
            state=self.root/'.local/state/jotasks-host-acceptance'
            state.mkdir(parents=True,mode=0o700)
            (state/('pr44-'+'0'*40+'.started')).write_text('already claimed')
            with self.assertRaisesRegex(host.Stop,'MODEL_ALREADY_ATTEMPTED'):
                host.mark_one_model_attempt('1'*40)
            self.assertFalse((state/'pr44-model-attempt.started').exists())


if __name__=='__main__':
    unittest.main()
