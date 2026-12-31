"""Offline external-provider wiring; real scratch owner/Git, never a cloud call."""
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
import acceptance_workflow as workflow
import codex_jobs as jobs
import codex_provider as provider
import control
import github_delivery as delivery
import jotasks
import software_acceptance_config as config
import test_codex_jobs as owner_fixture
import test_software_acceptance_config as config_fixture


class ExternalConfigTests(unittest.TestCase):
    setUp = config_fixture.ConfigTests.setUp

    def baseline(self):
        config_fixture.ConfigTests.test_complete_private_pinned_configuration_loads_without_model(self)
        self.path.unlink()
        self.data_value = dict(schema='jotasks-software-acceptance-v1',approved=True,
            repository='jo-reference-owner/acceptance',parent_sha=jobs._git(self.data/'software-acceptance/source','rev-parse','HEAD'),
            executor='codex',grant_id='a'*32,cost_policy='existing_chatgpt_subscription_only')

    def load(self):
        self.path.write_text(json.dumps(self.data_value)); self.path.chmod(0o600)
        return config.load(self.cfg,self.data)

    def test_exact_external_grant_loads_without_model_or_auth_copy(self):
        self.baseline()
        with patch.object(config.codex_provider.codex_native,'select',return_value=(Path('/verified/codex'),'NPM_NATIVE')) as native:
            runtime,remote = self.load()
        self.assertEqual(runtime.executor,'codex')
        self.assertEqual(runtime.grant_id,'a'*32)
        self.assertEqual(runtime.cli_path,Path.home()/'.local/bin/codex')
        native.assert_called_once_with(runtime.cli_path)
        self.assertEqual(remote.parent_sha,self.data_value['parent_sha'])

    def test_external_grant_rejects_missing_unknown_and_billable_authority(self):
        self.baseline()
        good=self.data_value.copy()
        variants=[good|{k:v} for k,v in [('executor','gemini'),('executor','local_smoke_v1'),
            ('grant_id',True),('grant_id',''),('grant_id','D'*32),
            ('cost_policy','api_key'),('cost_policy',True),('extra','secret')]]
        variants += [{k:v for k,v in good.items() if k!=missing} for missing in ('grant_id','cost_policy','executor')]
        for value in variants:
            with self.subTest(value=value):
                self.data_value=value
                with patch.object(config.github_delivery,'GitHubCLI',side_effect=AssertionError('no transport')):
                    with self.assertRaises(ValueError): self.load()

    def test_unknown_native_entrypoint_is_not_external_authority(self):
        self.baseline()
        with patch.object(config.codex_provider.codex_native,'select',return_value=(Path('/shim'),'OTHER_ENTRYPOINT')):
            with self.assertRaises(ValueError): self.load()

    def test_duplicate_config_keys_fail_closed(self):
        self.baseline()
        self.path.write_text('{"approved":false,"approved":true}');self.path.chmod(0o600)
        with self.assertRaisesRegex(ValueError,'DUPLICATE'):
            config.load(self.cfg,self.data)


class ExternalOwnerTests(unittest.TestCase):
    setUp=owner_fixture.CodexOwnerTests.setUp
    shim=owner_fixture.CodexOwnerTests.shim

    def wiring(self):
        runtime=replace(self.runtime,grant_id='a'*32)
        remote=delivery.Runtime('jo-reference-owner/acceptance','main',self.parent,(workflow.NAME,),Mock())
        context=patch.multiple(jotasks,CODEX_RUNTIME=runtime,LOCAL_SMOKE_RUNTIME=None,DELIVERY_RUNTIME=remote,RUNNER_OWNER=None)
        context.start();self.addCleanup(context.stop)
        return runtime

    def submit(self,request_id=None):
        return control.enqueue(dict(action='queue',kind=control.SOFTWARE_KIND,title='',priority=50,
            repeat_seconds=0,request_id=request_id or self.task.request_id),jotasks.route_control_job)

    def test_jocontrol_ingress_external_executor_tests_then_existing_delivery(self):
        self.wiring();self.shim()
        job=self.submit();self.assertEqual(self.submit(),job)
        self.assertTrue(jotasks.run_next())
        row=jotasks.list_jobs()[0]; receipt=json.loads(row['result'])
        self.assertEqual(receipt['executor'],'codex')
        self.assertEqual(receipt['tests'],{'answer_returns_42':True})
        self.assertEqual(receipt['phase'],'DELIVERY_READY')
        self.assertEqual(receipt['task_id'],self.task.request_id)
        jotasks.init(recover_running=True)
        with patch.object(provider,'run_software_smoke',side_effect=AssertionError('no replay')):
            self.assertEqual(self.submit(),job)
            with jotasks.db() as db: db.execute("UPDATE jobs SET status='queued' WHERE id=?",(job,))
            jotasks.run_next()
        self.assertEqual(json.loads(jotasks.list_jobs()[0]['result']),receipt)
        from test_github_delivery import Remote
        class BoundRemote(Remote):
            def write(this,operation,runtime,artifact,*,allow_write):
                super().write(operation,runtime,artifact,allow_write=allow_write)
                if operation=='branch': this.head=runtime.parent_sha
        remote=BoundRemote();remote.base=self.parent;remote.ci=True
        runtime=replace(jotasks.DELIVERY_RUNTIME,transport=remote)
        delivery.tick(jotasks.db,runtime,jotasks.now)
        result=json.loads(jotasks.list_jobs()[0]['result'])
        self.assertEqual(jotasks.list_jobs()[0]['status'],'done')
        self.assertEqual(result['commit_sha'],'c'*40)
        self.assertEqual(result['pr_number'],7)

    def test_foreign_or_ungranted_request_never_creates_job(self):
        runtime=self.wiring()
        for grant in (None,'bad'):
            with patch.object(jotasks,'CODEX_RUNTIME',replace(runtime,grant_id=grant)):
                with self.assertRaises(ValueError):self.submit()
        self.assertEqual(jotasks.list_jobs(),[])
        self.submit()
        with self.assertRaises(ValueError):self.submit('e'*32)
        self.assertEqual(len(jotasks.list_jobs()),1)

    def test_conflicting_local_or_runner_authority_never_queues(self):
        self.wiring()
        for overrides in (dict(LOCAL_SMOKE_RUNTIME=replace(self.runtime,executor='local_smoke_v1')),
                          dict(RUNNER_OWNER=Mock())):
            with patch.multiple(jotasks,**overrides):
                with self.assertRaises(ValueError):self.submit()
        self.assertEqual(jotasks.list_jobs(),[])

    def test_provider_failure_is_bound_visible_and_never_falls_back(self):
        self.wiring();self.submit()
        blocked=provider.ProbeReceipt('BLOCKED','CODEX_ERROR_ITEM',child_exit_class='GUARD_STOP',
            launch_kind='NPM_NATIVE',stdout_bytes=401,jsonl_events=2,forbidden_item_class='ERROR_ITEM')
        with patch.object(provider,'run_software_smoke',return_value=blocked) as call:
            jotasks.run_next()
        call.assert_called_once()
        row=jotasks.list_jobs()[0];receipt=json.loads(row['result'])
        self.assertEqual(row['status'],'failed')
        self.assertEqual(receipt['executor'],'codex')
        self.assertEqual(receipt['task_id'],self.task.request_id)
        self.assertEqual(receipt['parent_sha'],self.parent)
        self.assertEqual(receipt['provider_receipt']['forbidden_item_class'],'ERROR_ITEM')
        self.assertEqual(receipt['provider_receipt']['stdout_bytes'],401)
        self.assertIs(receipt['usage_verified'],False)
        self.assertNotIn('files',receipt)
        jotasks.init(recover_running=True)
        with patch.object(provider,'run_software_smoke',side_effect=AssertionError('no retry')):
            self.assertEqual(self.submit(),row['id']);self.assertFalse(jotasks.run_next())

    def test_runtime_grant_is_checked_again_before_provider_launch(self):
        runtime=self.wiring();self.submit()
        with patch.object(jotasks,'CODEX_RUNTIME',replace(runtime,grant_id='e'*32)), \
             patch.object(provider,'run_software_smoke',side_effect=AssertionError('no model')):
            jotasks.run_next()
        self.assertEqual(json.loads(jotasks.list_jobs()[0]['result'])['reason'],'EXTERNAL_REQUEST_NOT_AUTHORIZED')

    def test_cancel_before_launch_consumes_no_provider_call(self):
        self.wiring();job=self.submit();jotasks.cancel_codex_task(job)
        with patch.object(provider,'run_software_smoke',side_effect=AssertionError('no model')):
            jotasks.run_next()
        self.assertEqual(jotasks.list_jobs()[0]['status'],'cancelled')


class StartupTests(unittest.TestCase):
    def test_external_startup_wires_existing_owner_and_resets_after_conflict(self):
        runtime=jobs.Runtime(Path('/cli'),Path('/scratch'),Path('/source'),grant_id='d'*32)
        remote=Mock()
        with patch.multiple(jotasks,CODEX_RUNTIME=None,LOCAL_SMOKE_RUNTIME=None,DELIVERY_RUNTIME=None,RUNNER_OWNER=None), \
             patch.object(config,'load',return_value=(runtime,remote)), \
             patch('runner_owner.load',return_value=(None,None)) as automatic:
            self.assertIs(jotasks.load_acceptance_runtime(),runtime)
            self.assertIs(jotasks.CODEX_RUNTIME,runtime)
            self.assertIs(jotasks.DELIVERY_RUNTIME,remote)
            self.assertIsNone(jotasks.LOCAL_SMOKE_RUNTIME)
            automatic.return_value=(Mock(),Mock())
            self.assertIsNone(jotasks.load_acceptance_runtime())
            self.assertEqual((jotasks.CODEX_RUNTIME,jotasks.LOCAL_SMOKE_RUNTIME,
                jotasks.DELIVERY_RUNTIME,jotasks.RUNNER_OWNER),(None,None,None,None))


class GrantTests(unittest.TestCase):
    setUp=owner_fixture.CodexOwnerTests.setUp

    def test_grant_claim_and_job_share_owner_transaction_and_survive_restart(self):
        first=replace(self.task,external_grant_id='a'*32)
        second=replace(first,request_id='e'*32)
        job=jotasks.queue_codex_task(first)
        self.assertEqual(jotasks.queue_codex_task(first),job)
        with self.assertRaises(ValueError): jotasks.queue_codex_task(second)
        jotasks.cancel_codex_task(job)
        jotasks.init(recover_running=True)
        with self.assertRaises(ValueError): jotasks.queue_codex_task(second)
        self.assertEqual(len(jotasks.list_jobs()),1)
        with jotasks.db() as db:
            self.assertEqual(tuple(db.execute('SELECT grant_id,request_id FROM codex_external_grants').fetchone()),('a'*32,first.request_id))

    def test_grant_failure_rolls_back_job_and_never_changes_original_claim(self):
        first=replace(self.task,external_grant_id='a'*32)
        jotasks.queue_codex_task(first)
        with self.assertRaises(ValueError): jotasks.queue_codex_task(replace(first,request_id='e'*32))
        with jotasks.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM codex_tasks').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM codex_external_grants').fetchone()[0],1)


class LegacyContractTests(unittest.TestCase):
    setUp=owner_fixture.CodexOwnerTests.setUp

    def test_preexisting_contract_replay_is_byte_compatible(self):
        from dataclasses import asdict
        value=asdict(self.task);value.pop('external_grant_id')
        encoded=json.dumps(value,sort_keys=True,separators=(',',':'))
        job=jotasks.queue_codex_task(self.task)
        with jotasks.db() as db: db.execute('UPDATE codex_tasks SET contract=? WHERE job_id=?',(encoded,job))
        self.assertEqual(jotasks.queue_codex_task(self.task),job)

    def test_codex_cannot_enter_through_local_runtime_slot(self):
        import github_delivery
        remote=github_delivery.Runtime('jo-reference-owner/acceptance','main',self.parent,(workflow.NAME,),Mock())
        with patch.multiple(jotasks,CODEX_RUNTIME=None,LOCAL_SMOKE_RUNTIME=self.runtime,DELIVERY_RUNTIME=remote):
            with self.assertRaises(ValueError):
                control.enqueue(dict(action='queue',kind=control.SOFTWARE_KIND,title='',priority=50,
                    repeat_seconds=0,request_id=self.task.request_id),jotasks.route_control_job)
        self.assertEqual(jotasks.list_jobs(),[])
