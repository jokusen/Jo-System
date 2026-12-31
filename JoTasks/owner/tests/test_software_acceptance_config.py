import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import acceptance_workflow
import codex_jobs
import software_acceptance_config as config


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.cfg=self.root/'cfg'; self.cfg.mkdir(mode=0o700)
        self.data=self.root/'data'; self.data.mkdir()
        self.path=self.cfg/'software-acceptance.json'

    def test_absent_configuration_keeps_both_capabilities_disabled(self):
        self.assertEqual(config.load(self.cfg,self.data),(None,None))

    def test_unapproved_or_insecure_file_never_constructs_github_transport(self):
        with patch.object(config.github_delivery,'GitHubCLI',side_effect=AssertionError('no credentials')):
            for mode in (0o644,0o600):
                self.path.write_text('{}'); self.path.chmod(mode)
                with self.assertRaises(ValueError): config.load(self.cfg,self.data)

    def test_complete_private_pinned_configuration_loads_without_model(self):
        root=self.data/'software-acceptance'; root.mkdir(mode=0o700)
        source=root/'source'; source.mkdir()
        codex_jobs._git(source,'init','-q')
        (source/'README.md').write_text('Disposable acceptance repository\n')
        wf=source/acceptance_workflow.PATH
        wf.parent.mkdir(parents=True); wf.write_text(acceptance_workflow.CONTENT)
        codex_jobs._git(source,'add','README.md',acceptance_workflow.PATH)
        codex_jobs._git(source,'-c','user.name=Test','-c','user.email=test@example.invalid',
                        'commit','-qm','baseline')
        parent=codex_jobs._git(source,'rev-parse','HEAD')
        self.path.write_text(json.dumps(dict(schema='jotasks-software-acceptance-v1',
            approved=True,repository='jo-reference-owner/acceptance',parent_sha=parent)))
        self.path.chmod(0o600)
        with patch.object(config.github_delivery,'GitHubCLI',return_value=Mock()):
            local,remote=config.load(self.cfg,self.data)
        self.assertEqual(local.executor,'local_smoke_v1')
        self.assertEqual(remote.parent_sha,parent)
        self.path.unlink(); self.path.symlink_to(self.root/'missing')
        with self.assertRaises(OSError): config.load(self.cfg,self.data)


    def test_broker_config_selects_socket_without_access_to_gh_or_owner_credentials(self):
        # Reuse the existing real pinned baseline setup, then change only transport.
        self.test_complete_private_pinned_configuration_loads_without_model()
        self.path.unlink()
        source=self.data/'software-acceptance/source'
        parent=codex_jobs._git(source,'rev-parse','HEAD')
        import socket
        ipc=self.root/'ipc'; ipc.mkdir(mode=0o700)
        sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        socket_path=ipc/'gh.sock'; sock.bind(str(socket_path)); socket_path.chmod(0o600)
        self.path.write_text(json.dumps(dict(schema='jotasks-software-acceptance-v1',
            approved=True,repository='jo-reference-owner/acceptance',parent_sha=parent,
            broker_socket=str(socket_path))))
        self.path.chmod(0o600)
        with patch.object(config.github_delivery,'GitHubCLI',side_effect=AssertionError('no gh in sandbox')):
            local,remote=config.load(self.cfg,self.data)
        self.assertEqual(type(remote.transport).__name__,'Client')
        self.assertEqual(local.executor,'local_smoke_v1')
