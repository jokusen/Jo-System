"""The candidate Vibe runtime pin covers bytes, paths and executable bits."""
import os
from pathlib import Path
import tempfile
import unittest

import mistral_runtime as r


class MistralRuntimeTests(unittest.TestCase):
    def stage(self,root):
        (root/"bin").mkdir(mode=0o755)
        (root/"lib").mkdir(mode=0o755)
        (root/"bin"/"vibe").write_bytes(b"synthetic launcher")
        (root/"bin"/"vibe").chmod(0o755)
        (root/"bin"/"python3").symlink_to("/usr/bin/python3")
        (root/"bin"/"python").symlink_to("python3")
        (root/"lib64").symlink_to("lib")

    def test_provider_paths_reuse_qualified_dedicated_homes(self):
        from ops.runner import native_systemd as profile
        self.assertEqual(profile.COPILOT_AUTH, Path("/home/jo-operator/.jotasks-providers/copilot/config.json"))
        self.assertEqual(profile.MISTRAL_STATE, Path("/home/jo-operator/.jotasks-providers/mistral"))
        self.assertNotEqual(profile.MISTRAL_STATE, profile.COPILOT_AUTH.parent)

    def test_installed_flat_runner_has_no_owner_import_dependency(self):
        import shutil
        import subprocess
        import sys
        source=Path(__file__).resolve().parents[1]/"ops"/"runner"
        with tempfile.TemporaryDirectory() as d:
            flat=Path(d)/"installed"
            flat.mkdir()
            for name in ("native_runner.py","native_systemd.py","isolation.py"):
                shutil.copyfile(source/name,flat/name)
            code="""import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import native_runner as runner
runner.profile.MISTRAL_RUNTIME=Path(sys.argv[1])/"missing-runtime"
try:
    runner.mistral_identity()
except FileNotFoundError:
    pass
else:
    raise AssertionError("missing runtime accepted")
"""
            result=subprocess.run([sys.executable,"-I","-B","-c",code,str(flat)],
                                  cwd=d, capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_digest_changes_if_any_runtime_file_changes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.stage(root)
            a=r.tree_digest(root,owner=os.getuid())
            self.assertEqual(len(a),64)
            self.assertEqual(r.tree_digest(root,owner=os.getuid()),a)
            (root/"bin"/"vibe").write_bytes(b"different launcher")
            self.assertNotEqual(r.tree_digest(root,owner=os.getuid()),a)
            (root/"bin"/"vibe").write_bytes(b"synthetic launcher")
            (root/"bin"/"vibe").chmod(0o644)
            self.assertNotEqual(r.tree_digest(root,owner=os.getuid()),a)

    def test_rejects_unqualified_symlinks_and_group_writes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.stage(root)
            (root/"evil").symlink_to("/etc/passwd")
            with self.assertRaises(ValueError):r.tree_digest(root,owner=os.getuid())
            (root/"evil").unlink()
            (root/"bin"/"vibe").chmod(0o775)
            with self.assertRaises(ValueError):r.tree_digest(root,owner=os.getuid())

    def test_only_dedicated_oidc_state_is_admitted(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            token=root/"oidc_tokens.json";token.write_bytes(b"synthetic-not-an-authentication-token");token.chmod(0o600)
            mechanism=root/"auth_mechanism.json"
            mechanism.write_text(json.dumps({"version":1,"ignore_shell_api_key":True,"mechanism":"oidc","source":"synthetic"}))
            mechanism.chmod(0o600)
            self.assertEqual(r.state_identity(root,owner=os.getuid()),(root.stat().st_dev,root.stat().st_ino))
            config=root/"config.toml";config.write_text('theme = "auto"\n');config.chmod(0o600)
            self.assertEqual(r.state_identity(root,owner=os.getuid()),(root.stat().st_dev,root.stat().st_ino))
            config.write_text('active_model = "arbitrary"\n')
            with self.assertRaises(ValueError):r.state_identity(root,owner=os.getuid())
            config.unlink()
            mechanism.write_text(json.dumps({"version":1,"ignore_shell_api_key":True,"mechanism":"api_key","source":"synthetic"}))
            with self.assertRaises(ValueError):r.state_identity(root,owner=os.getuid())

    def test_mutable_metadata_fifo_race_is_nonblocking_and_rejected(self):
        import json
        from unittest.mock import patch
        from ops.runner import native_systemd as profile
        original=os.open
        for name in ("auth_mechanism.json","config.toml"):
            with self.subTest(name=name),tempfile.TemporaryDirectory() as d:
                root=Path(d)
                token=root/"oidc_tokens.json";token.write_bytes(b"synthetic-token");token.chmod(0o600)
                mechanism=root/"auth_mechanism.json"
                mechanism.write_text(json.dumps({"version":1,"ignore_shell_api_key":True,"mechanism":"oidc","source":"synthetic"}))
                mechanism.chmod(0o600)
                config=root/"config.toml";config.write_text('theme = "auto"\n');config.chmod(0o600)
                target=root/name;opened=[]
                def race(path,flags,*args,**kwargs):
                    if Path(path)==target and not opened:
                        self.assertTrue(flags&os.O_NONBLOCK,"mutable metadata must open nonblocking")
                        opened.append(path);target.unlink();os.mkfifo(target,0o600)
                    return original(path,flags,*args,**kwargs)
                with patch.object(profile.os,"open",side_effect=race):
                    with self.assertRaises(ValueError):profile.mistral_state_identity(root,owner=os.getuid())
                self.assertEqual(opened,[target])
