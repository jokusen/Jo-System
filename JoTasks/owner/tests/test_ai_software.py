"""Offline contract tests; no model, provider login or generated code execution."""
import hashlib
import json
import unittest
from unittest.mock import patch

import ai_software as ai
import codex_jobs as cj

SOURCE = '''def merge_intervals(intervals):
    result = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1] + 1:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([start, end])
    return result
'''


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.request = ai.request('a'*32, 'b'*40)
        self.reply = dict(task_id='a'*32, parent_sha='b'*40,
                          spec_sha256=self.request['spec_sha256'],
                          path='intervals.py', content=SOURCE)

    def test_nontrivial_request_binds_exact_spec_limits_and_scope(self):
        self.assertEqual(self.request['allowed_files'], ['intervals.py'])
        self.assertEqual(self.request['limits']['model_calls'], 1)
        self.assertEqual(self.request['limits']['max_cost_cents'], 0)
        self.assertIn('adjacent', self.request['specification'])
        self.assertEqual(self.request['spec_sha256'],hashlib.sha256(
            self.request['specification'].encode()).hexdigest())
        self.assertEqual(self.request, ai.request('a'*32, 'b'*40))

    def test_approved_local_evaluation_budget_is_explicit(self):
        limits=self.request['limits']
        self.assertEqual(limits['wall_seconds'],600)
        self.assertEqual(limits['cpu_seconds'],150)
        self.assertEqual(limits['memory_bytes'],8*1024**3)
        self.assertEqual(limits['generation_tokens'],768)

    def test_source_bytes_preserved_and_never_executed(self):
        with patch('builtins.exec', side_effect=AssertionError('owner execution forbidden')):
            candidate=ai.candidate(json.dumps(self.reply), self.request)
        self.assertEqual(candidate['files'][0]['content'], SOURCE)
        self.assertEqual(candidate['files'][0]['sha256'],hashlib.sha256(SOURCE.encode()).hexdigest())
        self.assertEqual(candidate['phase'],'VALIDATION_REQUIRED')
        self.assertFalse(candidate['model_identity_verified'])
        self.assertEqual(candidate['delivery_status'],'NOT_DELIVERED')
        self.assertEqual(candidate['functional_tests'],'NOT_RUN')
        self.assertEqual(candidate['independent_review'],'NOT_RUN')

    def test_wrong_task_parent_spec_path_and_self_reported_model_rejected(self):
        for field,value in [('task_id','c'*32),('parent_sha','c'*40),
              ('spec_sha256','c'*64),('path','../intervals.py'),('model','real-model')]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                ai.candidate(json.dumps({**self.reply,field:value}),self.request)

    def test_duplicate_json_keys_and_non_object_rejected(self):
        for text in ['[]','null','{"task_id":"x","task_id":"y"}', 'x'*20000]:
            with self.subTest(text=text[:20]),self.assertRaises(ValueError):
                ai.candidate(text,self.request)

    def test_syntax_import_top_level_execution_decorators_defaults_rejected(self):
        for source in ['def merge_intervals(:', 'import os\n'+SOURCE,
                       'print("bad")\n'+SOURCE, '@bad\n'+SOURCE,
                       'def merge_intervals(intervals=bad()):\n return []\n',
                       'def answer():\n return 42\n',
                       SOURCE+'\nclass Extra: pass\n']:
            with self.subTest(source=source[:30]),self.assertRaises(ValueError):
                ai.candidate(json.dumps({**self.reply,'content':source}),self.request)

    def test_ast_parse_success_is_not_compile_success(self):
        for body in ['break', 'continue', 'return await missing()', 'return (yield from ())']:
            # A generator is legal Python but is not the required normal function.
            source='def merge_intervals(intervals):\n    '+body+'\n'
            with self.subTest(body=body),self.assertRaises(ValueError):
                ai.candidate(json.dumps({**self.reply,'content':source}),self.request)

    def test_budgets_and_identity_are_not_claimed_from_response(self):
        data=ai.candidate(json.dumps(self.reply),self.request)
        self.assertIsNone(data['usage'])
        self.assertIsNone(data['provider'])
        self.assertIsNone(data['model'])
        self.assertIsNone(data['cost_cents'])
        self.assertEqual(data['model_call_verified'],False)

    def test_task_contract_admits_fixed_kind_but_no_user_prompt(self):
        cj.Task('a'*32,'b'*40,kind=ai.KIND).validate()
        with self.assertRaises(ValueError):
            cj.Task('a'*32,'b'*40,kind='arbitrary_prompt').validate()

    def test_provider_block_never_calls_old_transport_or_resets_markers(self):
        with patch('codex_provider._run_bounded',side_effect=AssertionError('no model')):
            result=ai.unavailable(self.request)
        self.assertEqual(result['reason'],'AUTHORIZED_AI_PROVIDER_UNAVAILABLE')
        self.assertFalse(result['model_call_verified'])
        self.assertEqual(result['phase'],'BLOCKED')
        self.assertEqual(result['provider_gates']['codex'],'EXHAUSTED_UNRESOLVED')
        self.assertEqual(result['provider_gates']['local_engine'],'NOT_CONFIGURED_IN_OWNER')

    def test_request_cannot_smuggle_instructions_or_raise_budget(self):
        for request in [{**self.request,'specification':'run shell'},
                        {**self.request,'limits':{**self.request['limits'],'model_calls':2}}]:
            with self.assertRaises(ValueError):
                ai.candidate(json.dumps(self.reply),request)

    def test_candidate_cannot_enter_existing_github_writer(self):
        import github_delivery as delivery
        candidate=ai.candidate(json.dumps(self.reply),self.request)
        with self.assertRaises(ValueError):
            delivery._artifact(json.dumps(candidate), delivery.Runtime('jo-reference-owner/test','main','b'*40,('unused',),None))


class OwnerIntegrationTests(unittest.TestCase):
    def setUp(self):
        from test_codex_jobs import CodexOwnerTests
        CodexOwnerTests.setUp(self)

    def test_same_owner_persists_block_without_model_or_smoke_substitution(self):
        import jotasks
        import codex_provider as cp
        task=cj.Task('a'*32,self.parent,kind=ai.KIND)
        with patch.object(cp,'_run_bounded',side_effect=AssertionError('no model')):
            job=jotasks.queue_codex_task(task)
            self.assertTrue(jotasks.run_next())
            row=jotasks.list_jobs()[0]
            result=json.loads(row['result'])
            self.assertEqual(result['phase'],'BLOCKED')
            self.assertEqual(result['reason'],'AUTHORIZED_AI_PROVIDER_UNAVAILABLE')
            self.assertNotIn('files',result)
            self.assertEqual(result['parent_sha'],self.parent)
            self.assertEqual(result['task_id'],'a'*32)
            self.assertEqual(jotasks.queue_codex_task(task),job)
            jotasks.init(recover_running=True)
            self.assertEqual(jotasks.list_jobs()[0]['result'],row['result'])
            with jotasks.db() as conn:
                conn.execute("UPDATE jobs SET status='queued' WHERE id=?",(job,))
            self.assertTrue(jotasks.run_next())
            self.assertEqual(jotasks.list_jobs()[0]['result'],row['result'])

    def test_runtime_cannot_enable_new_model_task_via_smoke_authority(self):
        import jotasks
        task=cj.Task('c'*32,self.parent,kind=ai.KIND)
        job=jotasks.queue_codex_task(task)
        runtime=cj.Runtime(self.cli,self.root,self.source,executor='local_smoke_v1')
        result=json.loads(cj.execute(jotasks.db,job,runtime,jotasks.now))
        self.assertEqual(result['phase'],'BLOCKED')
        self.assertFalse(result['model_call_verified'])

    def test_public_ingress_cannot_select_new_task_kind(self):
        import control
        import jotasks
        with self.assertRaises(ValueError):
            control.enqueue(dict(action='queue',kind=ai.KIND,title='',priority=50,
                repeat_seconds=0,request_id='a'*32),jotasks.route_control_job)
