"""Token-free npm/native selection and upstream signal-lifecycle regressions."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import codex_native as native
import codex_provider as provider


class NativeStartTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.package=self.root/'node_modules/@openai/codex'
        self.wrapper=self.package/'bin/codex.js'
        self.wrapper.parent.mkdir(parents=True)
        # Deliberately not a real package/model. A pinned local fixture lets
        # layout/trust tests proceed; unpatched hash rejection is tested too.
        source=b'#!/usr/bin/env node\nprocess.exit(77);\n'
        self.wrapper.write_bytes(source); self.wrapper.chmod(0o700)
        self.triple,self.platform_package=native.platform_target()
        self.platform_version='0.160.1-'+self.platform_package.removeprefix('codex-')
        self.platform_alias='@openai/'+self.platform_package
        (self.package/'package.json').write_text(json.dumps(dict(
            name='@openai/codex',version='0.160.1',
            optionalDependencies={
                self.platform_alias:'npm:@openai/codex@'+self.platform_version})))
        pin=patch.object(native,'NPM_WRAPPER_SHA256',hashlib.sha256(source).hexdigest())
        pin.start();self.addCleanup(pin.stop)
        self.pin=pin
        self.binary=self.package/'vendor'/self.triple/'bin/codex'
        self.binary.parent.mkdir(parents=True)
        shutil.copyfile(shutil.which('true'),self.binary)
        self.binary.chmod(0o700)

    def test_pinned_npm_fallback_selects_trusted_native_without_running_node(self):
        path,kind=native.select(self.wrapper)
        self.assertEqual((path,kind),(self.binary.resolve(),'NPM_NATIVE'))

    def test_native_entrypoint_is_not_replaced_or_retried(self):
        self.assertEqual(native.select(self.binary),(self.binary.resolve(),'NATIVE_ELF'))

    def test_changed_wrapper_fails_closed_before_start(self):
        self.wrapper.write_text('#!/usr/bin/env node\nprocess.exit(0);\n')
        with self.assertRaises(ValueError):native.select(self.wrapper)
        with patch.object(provider.subprocess,'Popen') as start:
            receipt=provider.run_readonly_probe(cli_path=self.wrapper,scratch_root=self.root)
        self.assertEqual(receipt.status,'BLOCKED')
        start.assert_not_called()

    def test_optional_platform_package_precedes_fallback_and_requires_same_version(self):
        optional=self.root/'node_modules/@openai'/self.platform_package
        optional.mkdir()
        (optional/'package.json').write_text(json.dumps(dict(name='@openai/codex',
                                                          version=self.platform_version)))
        target=optional/'vendor'/self.triple/'bin/codex'
        target.parent.mkdir(parents=True)
        shutil.copyfile(self.binary,target);target.chmod(0o700)
        self.assertEqual(native.select(self.wrapper)[0],target.resolve())
        (optional/'package.json').write_text(json.dumps(dict(name='@openai/codex',
                                                          version='0.159.0')))
        with self.assertRaises(ValueError):native.select(self.wrapper)

    def test_nearer_bin_package_mismatch_blocks_vendor_fallback(self):
        optional=self.package/'bin/node_modules/@openai'/self.platform_package
        optional.mkdir(parents=True)
        (optional/'package.json').write_text(json.dumps(dict(
            name='@openai/codex',version='0.159.0')))
        with self.assertRaises(ValueError):native.select(self.wrapper)

    def test_optional_alias_identity_mismatch_fails_closed(self):
        optional=self.root/'node_modules/@openai'/self.platform_package
        optional.mkdir()
        metadata=optional/'package.json'
        metadata.write_text(json.dumps(dict(
            name=self.platform_alias,version=self.platform_version)))
        with self.assertRaises(ValueError):native.select(self.wrapper)
        metadata.write_text(json.dumps(dict(
            name='@openai/codex',version='0.160.1')))
        with self.assertRaises(ValueError):native.select(self.wrapper)

    def test_root_dependency_alias_binding_mismatch_fails_closed(self):
        manifest=self.package/'package.json'
        data=json.loads(manifest.read_text())
        data['optionalDependencies'][self.platform_alias]='npm:@openai/codex@0.159.0-linux-x64'
        manifest.write_text(json.dumps(data))
        with self.assertRaises(ValueError):native.select(self.wrapper)

    def test_group_writable_optional_metadata_fails_closed(self):
        optional=self.root/'node_modules/@openai'/self.platform_package
        optional.mkdir()
        metadata=optional/'package.json'
        metadata.write_text(json.dumps(dict(
            name='@openai/codex',version=self.platform_version)))
        metadata.chmod(0o664)
        with self.assertRaises(ValueError):native.select(self.wrapper)

    def test_node_modules_node_modules_is_not_a_node_search_location(self):
        optional=self.root/'node_modules/node_modules/@openai'/self.platform_package
        optional.mkdir(parents=True)
        (optional/'package.json').write_text(json.dumps(dict(
            name='@openai/codex',version='0.159.0')))
        self.assertEqual(native.select(self.wrapper)[0],self.binary.resolve())

    def test_script_or_writable_native_or_oversize_metadata_rejected(self):
        self.binary.write_text('#!/bin/sh\nexit 0\n')
        with self.assertRaises(ValueError):native.select(self.wrapper)
        shutil.copyfile(shutil.which('true'),self.binary);self.binary.chmod(0o777)
        with self.assertRaises(ValueError):native.select(self.wrapper)
        self.binary.chmod(0o700)
        (self.package/'package.json').write_text(' '*10000)
        with self.assertRaises(ValueError):native.select(self.wrapper)

    def test_native_zero_without_json_still_not_a_success(self):
        result=provider.run_readonly_probe(cli_path=self.wrapper,scratch_root=self.root)
        self.assertEqual((result.status,result.reason,result.child_exit_class),
                         ('BLOCKED','INCOMPLETE_RECEIPT','ZERO'))
        self.assertEqual(result.launch_kind,'NPM_NATIVE')
        self.assertEqual((result.stdout_bytes,result.stderr_bytes,result.jsonl_events),(0,0,0))

    def test_official_signal_lifecycle_fragment_masks_native_sigterm(self):
        # This reproduces the signal-handling/await/final-reemit fragment of
        # official codex-cli/bin/codex.js at rust-v0.160.1, without Codex/auth.
        node=shutil.which('node')
        self.assertIsNotNone(node,'Node is required for the token-free wrapper regression')
        child=[sys.executable,'-c','import os,signal;os.kill(os.getpid(),signal.SIGTERM)']
        script=self.root/'signal.mjs'
        script.write_text('''import {spawn} from "node:child_process";
const child=spawn(CHILD[0],CHILD.slice(1),{stdio:"inherit"});
const forwardSignal=(signal)=>{if(child.killed)return;try{child.kill(signal)}catch{}};
["SIGINT","SIGTERM","SIGHUP"].forEach(sig=>process.on(sig,()=>forwardSignal(sig)));
const childResult=await new Promise(resolve=>child.on("exit",(code,signal)=>
 resolve(signal?{type:"signal",signal}:{type:"code",exitCode:code??1})));
if(childResult.type==="signal"){process.kill(process.pid,childResult.signal)}
else{process.exit(childResult.exitCode)}
'''.replace('CHILD',json.dumps(child)))
        wrapped=subprocess.run([node,str(script)],capture_output=True,timeout=5)
        direct=subprocess.run(child,capture_output=True,timeout=5)
        self.assertEqual((wrapped.returncode,wrapped.stdout,wrapped.stderr),(0,b'',b''))
        self.assertEqual((direct.returncode,direct.stdout,direct.stderr),(-15,b'',b''))
