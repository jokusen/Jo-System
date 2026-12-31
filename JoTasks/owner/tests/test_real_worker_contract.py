"""Additional contract checks against the REAL JoTasks run_next in an isolated checkout.

This file is intended to be copied into the PR and executed only in a
clean sandbox with JoTasks source. No hardware, network or real services.
When source isn't available here, skip the entire class explicitly.
"""
import importlib.util
import json
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HAS_JOTASKS = (ROOT / 'jotasks.py').exists() and (ROOT / 'run_history.py').exists()


@unittest.skipUnless(HAS_JOTASKS, 'requires exact JoTasks checkout; not an isolated-package pass')
class ActualWorkerContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Import of jotasks.py is safe here, with no subprocesses or service starts.
        sys.path.insert(0, str(ROOT))
        import jotasks
        self.j = jotasks
        base = Path(self.tmp.name)
        self.patches = patch.multiple(jotasks,
            DATA=base / 'data', DB=base / 'data/jobs.sqlite3',
            CFG=base / 'config', CONF=base / 'config/config.json',
            BOOT=base / 'config/pairing-code.txt')
        self.patches.start()
        self.addCleanup(self.patches.stop)
        self.j.init()

    @staticmethod
    def okay(args, **kwargs):
        return '$ ' + ' '.join(args) + '\nExit 0\nactive\n'

    def test_kind_added_to_actual_allowlist(self):
        self.assertIn('autopilot_preflight', self.j.KINDS)
        with self.assertRaises(ValueError):
            self.j.add_job('arbitrary_shell')

    def test_real_worker_stores_verified_run(self):
        job = self.j.add_job('autopilot_preflight', 'isolated worker success')
        with patch.object(self.j, 'cmd', side_effect=self.okay) as command:
            self.assertTrue(self.j.run_next())
        row = next(x for x in self.j.list_jobs() if x['id'] == job)
        self.assertEqual(row['status'], 'done')
        self.assertEqual(row['last_outcome'], 'done')
        self.assertEqual(row['attempts'], 1)
        self.assertEqual(json.loads(row['result'])['summary'], {'verified': 7, 'total': 7})
        self.assertEqual(command.call_count, 7)

    def test_real_worker_failure_is_fail_closed(self):
        job = self.j.add_job('autopilot_preflight', 'isolated worker fail')
        calls = 0
        def err(args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 4:
                raise RuntimeError('SENSITIVE_TOKEN_NOT_TO_LOG')
            return self.okay(args, **kwargs)
        with patch.object(self.j, 'cmd', side_effect=err):
            self.assertTrue(self.j.run_next())
        row = next(x for x in self.j.list_jobs() if x['id'] == job)
        self.assertEqual(row['status'], 'failed')
        self.assertEqual(row['last_outcome'], 'failed')
        self.assertEqual(row['attempts'], 1)
        self.assertNotIn('SENSITIVE_TOKEN_NOT_TO_LOG', row['result'])
        self.assertFalse(self.j.run_next())
        self.assertEqual(calls, 4)

    def test_preflight_repetition_is_rejected(self):
        with self.assertRaises(ValueError):
            self.j.add_job('autopilot_preflight', repeat_seconds=3600)

    def test_interrupted_preflight_is_failed_without_replay(self):
        job = self.j.add_job('autopilot_preflight')
        old = self.j.add_job('system')
        with self.j.db() as conn:
            conn.execute("UPDATE jobs SET status='running', attempts=1, started='2026-10-17T00:00:00Z'")
        self.j.init(recover_running=True)
        rows = {x['id']: x for x in self.j.list_jobs()}
        self.assertEqual(rows[job]['status'], 'failed')
        self.assertEqual(rows[job]['last_outcome'], 'failed')
        self.assertEqual(rows[job]['attempts'], 1)
        self.assertIn('interrupted', rows[job]['result'])
        self.assertEqual(rows[old]['status'], 'queued')
        with self.j.db() as conn:
            conn.execute("UPDATE jobs SET status='paused' WHERE id=?", (old,))
        self.assertFalse(self.j.run_next())

    def test_preflight_failure_never_reschedules_legacy_repeat_row(self):
        job = self.j.add_job('autopilot_preflight')
        with self.j.db() as conn:
            conn.execute('UPDATE jobs SET repeat_seconds=3600 WHERE id=?', (job,))
        with patch.object(self.j, 'cmd', side_effect=RuntimeError('failed')):
            self.assertTrue(self.j.run_next())
        row = next(x for x in self.j.list_jobs() if x['id'] == job)
        self.assertEqual(row['status'], 'failed')
        self.assertFalse(self.j.run_next())

    def test_existing_system_job_unchanged(self):
        job = self.j.add_job('system', 'existing kind compatibility')
        with patch.object(self.j, 'cmd', side_effect=self.okay) as command:
            self.assertTrue(self.j.run_next())
        row = next(x for x in self.j.list_jobs() if x['id'] == job)
        self.assertEqual(row['status'], 'done')
        self.assertIn('uptime', row['result'])
        self.assertEqual(command.call_count, 3)


if __name__ == '__main__':
    unittest.main()
