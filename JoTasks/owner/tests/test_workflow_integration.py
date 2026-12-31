"""Combined PR8/A1-A3 regressions: temporary SQLite and simulated commands only."""
from contextlib import ExitStack, closing
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import control
import jocontrol_workflow as wf
import jotasks
import planner_preview
from resource_policy import HostSnapshot


class WorkflowIntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        paths = patch.multiple(jotasks, DATA=root / 'data',
            DB=root / 'data/jobs.sqlite3', CFG=root / 'cfg',
            CONF=root / 'cfg/config.json', BOOT=root / 'cfg/pairing-code.txt')
        paths.start()
        self.addCleanup(paths.stop)
        jotasks.init()

    def job(self, jid):
        return next(j for j in jotasks.list_jobs() if j['id'] == jid)

    @staticmethod
    def simulated(argv, **kw):
        outputs = {'uptime': 'up 1 day\n', 'free': 'Mem: 8Gi 2Gi 6Gi\n',
            'uname': '6.8.0-test\n', 'systemctl': 'active\n',
            'ss': 'State Local Address:Port\n',
            'df': 'Filesystem Size Used Avail Use% Mounted on\nroot 10G 1G 9G 10% /\n'}
        return SimpleNamespace(returncode=0, stdout=outputs[argv[0]], stderr='')

    def test_required_proofs_at_or_above_limit_fail_before_truncation(self):
        prefix = '$ uptime -p\nExit 0\n'
        for length in (jotasks.MAX_RESULT, jotasks.MAX_RESULT + 1):
            with self.subTest(length=length):
                p = SimpleNamespace(returncode=0,
                    stdout='up ' + 'x' * (length - len(prefix) - 3), stderr='')
                with patch.object(jotasks.subprocess, 'run', return_value=p):
                    with self.assertRaisesRegex(RuntimeError,
                            'Command output truncated or too large'):
                        jotasks.cmd(['uptime', '-p'], required_success=True)

    def test_failed_cpu_summary_then_workflow_complete_on_same_writer(self):
        cpu = jotasks.add_job('jolight_cpu_smoke')
        workflow = jotasks.add_job(wf.SERVICE_KIND, origin='github', source_ref='github:99111')
        summary = '1 failed, 31 passed in 4.05s'
        def command(argv, **kw):
            if argv[0] == 'nice':
                return SimpleNamespace(returncode=1,
                    stdout='x' * (jotasks.MAX_RESULT + 100) + '\n' + summary + '\n', stderr='')
            return self.simulated(argv, **kw)
        with patch.object(jotasks.subprocess, 'run', side_effect=command) as calls, \
             patch.object(jotasks.run_history, 'provenance', return_value=('a' * 40, 'b' * 64)):
            self.assertTrue(jotasks.run_next())
            self.assertTrue(jotasks.run_next())
            self.assertFalse(jotasks.run_next())
        self.assertEqual(calls.call_count, 5)
        self.assertEqual(self.job(cpu)['status'], 'failed')
        self.assertTrue(self.job(cpu)['result'].endswith('\n' + summary + '\n'))
        self.assertLessEqual(len(self.job(cpu)['result']), jotasks.MAX_RESULT)
        self.assertEqual(self.job(workflow)['status'], 'done')
        with jotasks.db() as conn:
            history = conn.execute('SELECT * FROM job_runs WHERE job_id=?', (cpu,)).fetchone()
            self.assertEqual((history['failed'], history['passed'], history['duration_ms']), (1, 31, 4050))
            self.assertEqual(conn.execute('SELECT state FROM jocontrol_runs WHERE job_id=?',
                                         (workflow,)).fetchone()[0], 'done')
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 2)
            conn.execute("UPDATE jobs SET status='queued' WHERE id=?", (workflow,))
        with patch.object(jotasks.subprocess, 'run', side_effect=AssertionError('replay')) as calls:
            self.assertTrue(jotasks.run_next())
        calls.assert_not_called()
        self.assertEqual(self.job(workflow)['status'], 'failed')

    def test_real_workflow_rejects_oversized_exit_zero_and_stops(self):
        job = jotasks.add_job(wf.KIND)
        p = SimpleNamespace(returncode=0, stdout='up 1 day\n' + 'x' * 15000, stderr='')
        with patch.object(jotasks.subprocess, 'run', return_value=p) as calls:
            self.assertTrue(jotasks.run_next())
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(self.job(job)['status'], 'failed')
        with jotasks.db() as conn:
            self.assertEqual(conn.execute('SELECT reason_code FROM jocontrol_runs WHERE job_id=?',
                                         (job,)).fetchone()[0], 'EXECUTION_FAILED')
            self.assertEqual([r[0] for r in conn.execute(
                'SELECT state FROM jocontrol_steps WHERE job_id=? ORDER BY step_index', (job,))],
                ['failed', 'blocked', 'blocked'])

    def test_db_recovery_failure_prevents_next_cpu_dispatch(self):
        workflow = jotasks.add_job(wf.SERVICE_KIND)
        cpu = jotasks.add_job('jolight_cpu_smoke')
        recovery = wf.recover_abandoned
        recover_calls = []
        def recover(conn, at):
            recover_calls.append(at)
            if len(recover_calls) == 1:
                raise sqlite3.OperationalError('simulated recovery storage failure')
            return recovery(conn, at)
        def cpu_command(argv, **kw):
            self.assertEqual(self.job(workflow)['status'], 'failed')
            return SimpleNamespace(returncode=0, stdout='32 passed in 1.00s\n', stderr='')
        class StopAfter:
            count = 0
            def wait(self, delay):
                self.count += 1
                return self.count >= 5
        with patch.object(wf, '_transition', side_effect=sqlite3.OperationalError('simulated audit failure')), \
             patch.object(wf, 'recover_abandoned', side_effect=recover), \
             patch.object(jotasks.subprocess, 'run', side_effect=cpu_command) as calls, \
             patch.object(jotasks.run_history, 'provenance', return_value=('a' * 40, 'b' * 64)), \
             patch.object(jotasks, 'poll_github'), patch.object(jotasks, 'sync_github'):
            jotasks.worker(StopAfter())
        self.assertEqual(len(recover_calls), 2)
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(self.job(cpu)['status'], 'done')
        self.assertEqual(self.job(workflow)['status'], 'failed')

    def test_serve_retains_exactly_one_owner_process_ingress(self):
        ingress, server, tls = Mock(), Mock(), Mock()
        with ExitStack() as stack:
            stack.enter_context(patch.object(jotasks, 'init'))
            stack.enter_context(patch.object(jotasks, 'tls_setup'))
            stack.enter_context(patch.object(jotasks, 'read_conf', return_value={'github_enabled': False}))
            opened = stack.enter_context(patch.object(control, 'open_server', return_value=ingress))
            closed = stack.enter_context(patch.object(control, 'close_server'))
            threads = stack.enter_context(patch.object(jotasks.threading, 'Thread'))
            stack.enter_context(patch.object(jotasks.http.server, 'ThreadingHTTPServer', return_value=server))
            stack.enter_context(patch.object(jotasks.ssl, 'SSLContext', return_value=tls))
            jotasks.serve('127.0.0.1')
        opened.assert_called_once_with(worker=True, submit=jotasks.route_control_job)
        self.assertEqual(threads.call_count, 2)
        self.assertEqual([c.kwargs['target'] for c in threads.call_args_list],
                         [ingress.serve_forever, jotasks.worker])
        closed.assert_called_once_with(ingress)
        # The previously denied fixed workflows are now explicitly admitted
        # through the private ingress, but only once and only via the one writer.
        for kind in wf.WORKFLOW_KINDS:
            payload = dict(action='queue', kind=kind, title='test', priority=50,
                           repeat_seconds=0, request_id='a' * 32)
            with self.subTest(kind=kind):
                writer = Mock(return_value=42)
                self.assertEqual(control.enqueue(payload, add=writer), 42)
                writer.assert_called_once_with(
                    kind, 'test', 50, 0, origin='jocontrol',
                    source_ref='jocontrol:' + 'a' * 32)
                with self.assertRaises(ValueError):
                    control.enqueue({**payload, 'repeat_seconds': 86400}, add=writer)
                self.assertEqual(writer.call_count, 1)

    def test_batch_preview_remains_readonly_and_rescue_gated(self):
        jotasks.add_job('jolight_cpu_smoke')
        jotasks.add_job('system')
        for host in (HostSnapshot(8, 8192, 0.1), HostSnapshot(8, 8192, 0.1, True, 'unknown')):
            # The preview uses its own read-only connection with tuple rows,
            # exactly like its CLI, never the writer's sqlite3.Row connection.
            with self.subTest(host=host), closing(sqlite3.connect(
                    jotasks.DB.as_uri() + '?mode=ro', uri=True)) as conn:
                conn.execute('PRAGMA query_only=ON')
                changes = conn.total_changes
                rows = planner_preview.preview_jobs(conn, host, now_seconds=100)
                self.assertEqual(conn.total_changes, changes)
                cpu = next(r for r in rows if r['kind'] == 'jolight_cpu_smoke')
                self.assertEqual(cpu['recommendation'], 'defer')
                if not host.stable:
                    self.assertTrue(all(r['recommendation'] == 'defer' for r in rows))
        self.assertTrue(all(j['status'] == 'queued' for j in jotasks.list_jobs()))

    def test_cpu_provenance_exception_still_finalizes_failed(self):
        job = jotasks.add_job('jolight_cpu_smoke')
        with patch.object(jotasks.run_history, 'provenance',
                          side_effect=sqlite3.OperationalError('unexpected provenance error')), \
             patch.object(jotasks.subprocess, 'run', side_effect=AssertionError('must not execute')) as calls:
            self.assertTrue(jotasks.run_next())
        calls.assert_not_called()
        self.assertEqual(self.job(job)['status'], 'failed')
        self.assertEqual(self.job(job)['last_outcome'], 'failed')
        with jotasks.db() as conn:
            self.assertEqual(conn.execute('SELECT status FROM job_runs WHERE job_id=?',
                                         (job,)).fetchone()[0], 'failed')


if __name__ == '__main__':
    unittest.main()
