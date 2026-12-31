"""Real scratch SQLite/Git/subprocesses; Codex is an offline protocol shim."""
from pathlib import Path
import hashlib
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import jotasks
import codex_provider as cp
import codex_jobs as cj


class CodexOwnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root/'source'
        self.source.mkdir()
        def git(*args):
            return subprocess.check_output(['git','-C',str(self.source),*args], text=True).strip()
        git('init','-q')
        git('config','user.name','Test')
        git('config','user.email','test@example.invalid')
        (self.source/'README.md').write_text('Harmless isolated acceptance repository\n')
        git('add','README.md'); git('commit','-qm','baseline')
        self.parent = git('rev-parse','HEAD')
        self.task = cj.Task('d'*32, self.parent)
        self.cli = self.root/'codex-shim'
        paths = patch.multiple(jotasks, DATA=self.root/'data', DB=self.root/'data/jobs.sqlite3',
                     CFG=self.root/'cfg', CONF=self.root/'cfg/config.json',
                     BOOT=self.root/'cfg/pairing-code.txt')
        paths.start(); self.addCleanup(paths.stop)
        jotasks.init()
        self.runtime = cj.Runtime(self.cli,self.root,self.source)

    def shim(self, *, fail=False, content='def answer():\n    return 42\n', path='smoke.py'):
        answer = json.dumps(dict(task_id=self.task.request_id, parent_sha=self.parent,
                                 path=path, content=content))
        events = [{'type':'thread.started'}, {'type':'turn.started'},
                  {'type':'item.completed','item':{'type':'agent_message','text':answer}},
                  {'type':'turn.completed','usage':dict(input_tokens=10,cached_input_tokens=0,output_tokens=10)}]
        if fail: events=[{'type':'error','code':'rate_limit_exceeded'}]
        self.cli.write_text('#!/usr/bin/env python3\nimport json\nfor e in '+repr(events)+': print(json.dumps(e),flush=True)\n')
        self.cli.chmod(0o700)

    def test_owner_to_real_process_artifact_tests_and_delivery_receipt(self):
        self.shim()
        job = jotasks.queue_codex_task(self.task)
        with patch.object(jotasks,'CODEX_RUNTIME',self.runtime):
            self.assertTrue(jotasks.run_next())
        row = jotasks.list_jobs()[0]
        self.assertEqual((row['id'],row['status']), (job,'paused'))
        self.assertEqual(row['last_outcome'],'delivery_pending')
        result = json.loads(row['result'])
        self.assertEqual(result['phase'],'DELIVERY_READY')
        self.assertEqual(result['delivery_status'],'NOT_DELIVERED')
        self.assertEqual(result['parent_sha'],self.parent)
        self.assertEqual(result['tests'],{'answer_returns_42':True})
        self.assertEqual(result['files'][0]['sha256'],hashlib.sha256(b'def answer():\n    return 42\n').hexdigest())
        self.assertFalse((self.source/'smoke.py').exists())
        self.assertEqual(jotasks.queue_codex_task(self.task),job)

    def test_private_local_software_executor_runs_without_any_model_call(self):
        import control
        import github_delivery
        from unittest.mock import Mock
        runtime = cj.Runtime(self.cli,self.root,self.source,executor='local_smoke_v1')
        import acceptance_workflow
        remote = github_delivery.Runtime('jo-reference-owner/acceptance','main',self.parent,
                                         (acceptance_workflow.NAME,),Mock())
        message = dict(action='queue',kind='software_acceptance_v1',title='',
            priority=50,repeat_seconds=0,request_id='e'*32)
        with patch.object(jotasks,'LOCAL_SMOKE_RUNTIME',runtime,create=True), \
             patch.object(jotasks,'DELIVERY_RUNTIME',remote), \
             patch.object(cp,'run_software_smoke',side_effect=AssertionError('no model')):
            job = control.enqueue(message, jotasks.route_control_job)
            self.assertEqual(control.enqueue(message,jotasks.route_control_job),job)
            self.assertTrue(jotasks.run_next())
        row = jotasks.list_jobs()[0]
        result = json.loads(row['result'])
        self.assertEqual(row['last_outcome'],'delivery_pending')
        self.assertEqual(result['executor'],'local_smoke_v1')
        self.assertEqual(result['tests'],{'answer_returns_42':True})
        self.assertEqual(result['task_id'],'e'*32)
        self.assertFalse((self.source/'smoke.py').exists())

    def test_exact_workflow_baseline_is_materialized_but_untrusted_workflow_rejected(self):
        import acceptance_workflow
        workflow=self.source/acceptance_workflow.PATH
        workflow.parent.mkdir(parents=True)
        workflow.write_text(acceptance_workflow.CONTENT)
        cj._git(self.source,'add',acceptance_workflow.PATH)
        cj._git(self.source,'-c','user.name=Test','-c','user.email=test@example.invalid',
                'commit','-qm','acceptance workflow')
        parent=cj._git(self.source,'rev-parse','HEAD')
        snapshot=cj._snapshot(self.source,parent)
        workspace=self.root/'workspace'; workspace.mkdir()
        cj._materialize(workspace,parent,snapshot)
        self.assertEqual((workspace/acceptance_workflow.PATH).read_text(),acceptance_workflow.CONTENT)
        self.assertEqual(cj._git(workspace,'rev-parse','HEAD'),parent)
        workflow.write_text('name: untrusted\n')
        cj._git(self.source,'add',acceptance_workflow.PATH)
        cj._git(self.source,'-c','user.name=Test','-c','user.email=test@example.invalid',
                'commit','-qm','unsafe workflow')
        with self.assertRaises(ValueError):
            cj._snapshot(self.source,cj._git(self.source,'rev-parse','HEAD'))

    def test_pending_delivery_survives_restart_and_cannot_replay_model(self):
        self.shim()
        job=jotasks.queue_codex_task(self.task)
        with patch.object(jotasks,'CODEX_RUNTIME',self.runtime):
            self.assertTrue(jotasks.run_next())
        original=jotasks.list_jobs()[0]
        self.assertEqual((original['status'],original['last_outcome']),
                         ('paused','delivery_pending'))
        jotasks.init(recover_running=True)
        self.assertEqual(jotasks.list_jobs()[0]['status'],'paused')
        self.assertEqual(jotasks.list_jobs()[0]['result'],original['result'])
        # Even manual requeue of a pending job never invokes a second model.
        with jotasks.db() as db:
            db.execute("UPDATE jobs SET status='queued' WHERE id=?",(job,))
        with patch.object(cp,'run_software_smoke',
                          side_effect=AssertionError('duplicate model invocation')):
            self.assertTrue(jotasks.run_next())
        after=jotasks.list_jobs()[0]
        self.assertEqual((after['status'],after['last_outcome']),
                         ('paused','delivery_pending'))
        self.assertEqual(after['result'],original['result'])
        self.assertEqual(after['attempts'],2)
        self.assertFalse(jotasks.run_next())

    def test_verified_probe_remains_done_without_delivery_requirement(self):
        self.shim()
        task=cj.Task('a'*32,self.parent,kind='probe')
        job=jotasks.queue_codex_task(task)
        with patch.object(cp,'run_readonly_probe',return_value=cp.ProbeReceipt(
                'SUCCEEDED','VERIFIED_READONLY')),             patch.object(jotasks,'CODEX_RUNTIME',self.runtime):
            self.assertTrue(jotasks.run_next())
        row=jotasks.list_jobs()[0]
        self.assertEqual(row['status'],'done')
        self.assertEqual(row['last_outcome'],'done')
        self.assertEqual(json.loads(row['result'])['phase'],'PROBE_VERIFIED')

    def test_scope_mismatch_or_executable_artifact_fails_closed(self):
        for path, content in [('other.py','def answer():\n    return 42\n'),
                              ('smoke.py','import os\nos.system("bad")')]:
            self.shim(path=path,content=content)
            # One run per task, with separate databases for independent cases.
            with self.subTest(path=path):
                job=jotasks.queue_codex_task(self.task)
                with patch.object(jotasks,'CODEX_RUNTIME',self.runtime): jotasks.run_next()
                self.assertEqual(jotasks.list_jobs()[0]['status'],'failed')
                self.assertNotIn('files',json.loads(jotasks.list_jobs()[0]['result']))
                with jotasks.db() as db:
                    db.execute('DELETE FROM codex_tasks');db.execute('DELETE FROM jobs')

    def test_runtime_missing_persists_blocked_without_launch(self):
        job=jotasks.queue_codex_task(self.task)
        jotasks.run_next()
        self.assertEqual(jotasks.list_jobs()[0]['status'],'failed')
        self.assertEqual(json.loads(jotasks.list_jobs()[0]['result'])['phase'],'BLOCKED')

    def test_restart_marks_uncertain_and_never_replays_running_agent(self):
        job=jotasks.queue_codex_task(self.task)
        with jotasks.db() as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?",(job,))
            db.execute("UPDATE codex_tasks SET phase='RUNNING' WHERE job_id=?",(job,))
        jotasks.init(recover_running=True)
        self.assertEqual(jotasks.list_jobs()[0]['status'],'failed')
        self.assertEqual(json.loads(jotasks.list_jobs()[0]['result'])['phase'],'UNCERTAIN')
        self.assertFalse(jotasks.run_next())

    def test_stale_parent_and_rate_limit_never_auto_retry(self):
        self.shim(fail=True)
        job=jotasks.queue_codex_task(self.task)
        with patch.object(jotasks,'CODEX_RUNTIME',self.runtime): jotasks.run_next()
        self.assertEqual(jotasks.list_jobs()[0]['status'],'paused')
        self.assertEqual(jotasks.list_jobs()[0]['last_outcome'],'provider_rate_limited')
        # Even the legacy retry endpoint must not relaunch this immutable task.
        with jotasks.db() as db: db.execute("UPDATE jobs SET status='queued' WHERE id=?",(job,))
        with patch.object(cp,'run_software_smoke',side_effect=AssertionError('replay')):
            jotasks.run_next()
        self.assertEqual(jotasks.list_jobs()[0]['status'],'paused')
        self.assertEqual(jotasks.list_jobs()[0]['last_outcome'],'provider_rate_limited')

    def test_probe_type_and_conflicting_payload_and_public_ingress(self):
        task=cj.Task('a'*32,self.parent,kind='probe')
        job=jotasks.queue_codex_task(task)
        self.assertEqual(jotasks.queue_codex_task(task),job)
        with self.assertRaises(ValueError):
            jotasks.queue_codex_task(cj.Task('a'*32,'b'*40,kind='probe'))
        with self.assertRaises(ValueError): jotasks.add_job(cj.KIND)
        with self.assertRaises(ValueError): cj.Task('bad',self.parent).validate()

    def test_cancel_before_start_is_durable(self):
        job=jotasks.queue_codex_task(self.task)
        self.assertTrue(jotasks.cancel_codex_task(job))
        self.assertFalse(jotasks.run_next())
        self.assertEqual(jotasks.list_jobs()[0]['status'],'cancelled')

    def test_cancellation_between_claim_and_execute_stays_cancelled(self):
        job=jotasks.queue_codex_task(self.task)
        with jotasks.db() as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?",(job,))
        self.assertTrue(jotasks.cancel_codex_task(job))
        cj.execute(jotasks.db,job,self.runtime,jotasks.now)
        self.assertEqual(jotasks.list_jobs()[0]['status'],'cancelled')

    def test_wrong_parent_does_not_start_provider(self):
        job=jotasks.queue_codex_task(cj.Task('b'*32,'f'*40))
        with patch.object(jotasks,'CODEX_RUNTIME',self.runtime), \
             patch.object(cp,'run_software_smoke',side_effect=AssertionError('must not launch')):
            jotasks.run_next()
        self.assertEqual(jotasks.list_jobs()[0]['status'],'failed')

    def test_source_git_fsmonitor_never_runs(self):
        marker=self.root/'forbidden-hook'
        subprocess.check_call(['git','-C',str(self.source),'config','core.fsmonitor',
                               'touch '+str(marker)])
        self.shim()
        jotasks.queue_codex_task(self.task)
        with patch.object(jotasks,'CODEX_RUNTIME',self.runtime): jotasks.run_next()
        self.assertFalse(marker.exists())

    def test_large_or_extra_source_tree_stops_before_provider(self):
        (self.source/'large.txt').write_text('x'*5000)
        subprocess.check_call(['git','-C',str(self.source),'add','large.txt'])
        subprocess.check_call(['git','-C',str(self.source),'commit','-qm','extra'])
        parent=subprocess.check_output(['git','-C',str(self.source),'rev-parse','HEAD'],text=True).strip()
        jotasks.queue_codex_task(cj.Task('b'*32,parent))
        with patch.object(jotasks,'CODEX_RUNTIME',self.runtime), \
             patch.object(cp,'run_software_smoke',side_effect=AssertionError('must not launch')):
            jotasks.run_next()
        self.assertEqual(jotasks.list_jobs()[0]['status'],'failed')

    def test_running_cancel_records_terminal_state_and_stops_child(self):
        import threading
        import time
        self.cli.write_text('#!/usr/bin/env python3\nimport time\nprint(\'{"type":"thread.started"}\',flush=True)\n'
                            'print(\'{"type":"turn.started"}\',flush=True)\ntime.sleep(10)\n')
        self.cli.chmod(0o700)
        job=jotasks.queue_codex_task(self.task)
        with patch.object(jotasks,'CODEX_RUNTIME',self.runtime):
            thread=threading.Thread(target=jotasks.run_next)
            thread.start()
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                with jotasks.db() as db:
                    phase=db.execute('SELECT phase FROM codex_tasks WHERE job_id=?',(job,)).fetchone()[0]
                if phase=='RUNNING': break
                threading.Event().wait(.01)
            self.assertEqual(phase,'RUNNING')
            self.assertEqual(json.loads(jotasks.list_jobs()[0]['result'])['phase'],'RUNNING')
            self.assertTrue(jotasks.cancel_codex_task(job))
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(jotasks.list_jobs()[0]['status'],'cancelled')
        jotasks.init(recover_running=True)
        self.assertEqual(jotasks.list_jobs()[0]['status'],'cancelled')

    def test_probe_success_persisted_and_source_ast_whitelist(self):
        events=[{'type':'thread.started'},{'type':'turn.started'},
                {'type':'item.completed','item':{'type':'agent_message','text':'CODEX_OK'}},
                {'type':'turn.completed','usage':dict(input_tokens=1,cached_input_tokens=0,output_tokens=1)}]
        self.cli.write_text('#!/usr/bin/env python3\nimport json\nfor e in '+repr(events)+': print(json.dumps(e),flush=True)\n')
        self.cli.chmod(0o700)
        jotasks.queue_codex_task(cj.Task('a'*32,self.parent,kind='probe'))
        with patch.object(jotasks,'CODEX_RUNTIME',self.runtime): jotasks.run_next()
        self.assertEqual(json.loads(jotasks.list_jobs()[0]['result'])['phase'],'PROBE_VERIFIED')
        for code in ('@print("bad")\ndef answer():\n return 42',
                     'def answer(x=print("bad")):\n return 42',
                     'def answer():\n return 42\nanswer()',
                     'def answer():\n while True: pass'):
            with self.subTest(code=code),self.assertRaises(ValueError): cp.validate_smoke_source(code)

    def test_snapshot_preserves_original_git_object_bytes(self):
        for content in (b'no final newline',b'\r\n  README  \r\n\r\n'):
            with self.subTest(content=content):
                (self.source/'README.md').write_bytes(content)
                subprocess.check_call(['git','-C',str(self.source),'add','README.md'])
                subprocess.check_call(['git','-C',str(self.source),'commit','-qm','bytes'])
                parent=subprocess.check_output(['git','-C',str(self.source),'rev-parse','HEAD'],text=True).strip()
                snapshot=cj._snapshot(self.source,parent)
                with tempfile.TemporaryDirectory(dir=self.root) as directory:
                    cj._materialize(Path(directory),parent,snapshot)
                    self.assertEqual((Path(directory)/'README.md').read_bytes(),content)
