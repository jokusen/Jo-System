"""The public source release has no implicit production identity or listener."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import jotasks
import control
from ops.runner import native_systemd


class PublicReferenceProfileTests(unittest.TestCase):
    def test_exact_local_origins_and_example_repository(self):
        self.assertEqual(jotasks.IP, '127.0.0.1')
        self.assertEqual(jotasks.TRUSTED_POST_HOSTS, {'127.0.0.1:8782', 'localhost:8782'})
        self.assertEqual(jotasks.REPO, 'jo-reference-owner/JoTasks')
        self.assertTrue(all(v['repository'].startswith('jo-reference-owner/') for v in native_systemd.PROJECTS.values()))
        self.assertIsNone(jotasks.DELIVERY_RUNTIME)
        self.assertIsNone(jotasks.CODEX_RUNTIME)

    def test_reference_default_state_is_separate(self):
        # Existing historical test fixtures deliberately rebind module state.
        # Check genuine import-time defaults in a fresh, disposable process.
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home)
            env.pop('JOTASKS_DATA', None)
            subprocess.run([sys.executable, '-B', '-c',
                "from pathlib import Path; import jotasks, control; "
                "assert jotasks.CFG == Path.home()/'.config/jotasks-reference'; "
                "assert jotasks.DATA == Path.home()/'.local/share/jotasks-reference'; "
                "assert jotasks.DATA == control.DATA"],
                cwd=Path(__file__).resolve().parents[1], env=env, check=True, timeout=10)

    def test_nonloopback_denied_before_state_or_network(self):
        with patch.object(jotasks, 'init', side_effect=AssertionError('unexpected state')) as init:
            for bind in ('0.0.0.0', '::', '192.0.2.1', 'localhost'):
                with self.subTest(bind=bind), self.assertRaisesRegex(ValueError, 'REFERENCE_LOOPBACK_ONLY'):
                    jotasks.serve(bind)
            init.assert_not_called()
