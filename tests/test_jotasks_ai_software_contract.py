# SPDX-License-Identifier: EUPL-1.2
"""Offline contract tests; no model, provider login or generated code execution."""
import hashlib
import json
import unittest
from unittest.mock import patch

from JoTasks import ai_software_contract as ai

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

    def test_original_valid_prompt_exact_digest(self):
        self.assertEqual(hashlib.sha256(ai.prompt(self.request).encode()).hexdigest(),
                         "761a7ed3766b1daaf8a1a7152b8368cac91b498e9987d6fc1e54bd5e08ba1e1e")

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

    def test_request_cannot_smuggle_instructions_or_raise_budget(self):
        for request in [{**self.request,'specification':'run shell'},
                        {**self.request,'limits':{**self.request['limits'],'model_calls':2}}]:
            with self.assertRaises(ValueError):
                ai.candidate(json.dumps(self.reply),request)


    def test_boolean_and_float_equalities_cannot_change_exact_request(self):
        for value in (True,1.0):
            changed=self.request|{"limits":self.request["limits"]|{"model_calls":value}}
            with self.subTest(value=value),self.assertRaises(ValueError):
                ai.candidate(json.dumps(self.reply),changed)

    def test_incomplete_request_rejected_without_key_error(self):
        for malformed in ({},self.request|{"allowed_files":tuple(self.request["allowed_files"])}):
            with self.assertRaises(ValueError):
                ai.candidate(json.dumps(self.reply),malformed)

    def test_offline_unavailable_does_not_claim_current_provider_quota(self):
        result=ai.unavailable(self.request)
        self.assertEqual(result["phase"],"BLOCKED")
        self.assertEqual(result["reason"],"PROVIDER_NOT_OBSERVED")
        self.assertFalse(result["model_call_verified"])
        self.assertTrue(all(x=="NOT_OBSERVED" for x in result["provider_gates"].values()))

class ManualCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.req=ai.request("a"*32,"b"*40)
        self.broken="def merge_intervals(intervals): return []"
        original=ai.candidate(json.dumps(dict(task_id=self.req["task_id"],
            parent_sha=self.req["parent_sha"],spec_sha256=self.req["spec_sha256"],
            path=ai.PATH,content=self.broken)),self.req)
        self.proof=original|{"schema":"jotasks-codex-v1","phase":"VALIDATION_REQUIRED",
            "reason":"APPSERVER_RESULT_REQUIRES_VALIDATION","functional_tests":"FAILED",
            "functional_reason":"FUNCTIONAL_TEST_REJECTED",
            "functional_receipt":{"schema":"jotasks-functional-gate-v1",
                "task_id":self.req["task_id"],"parent_sha":self.req["parent_sha"],
                "verifier_sha256":ai.VERIFIER_SHA256,
                "source_sha256":original["files"][0]["sha256"],"functional_pass":False,
                "error_class":"AssertionError"}}
        self.contract={"request_id":self.req["task_id"],"parent_sha":self.req["parent_sha"],
                       "kind":ai.KIND}

    def draft(self,**changes):
        return ai.correction_draft(job_id=1,status="paused",phase="VALIDATION_REQUIRED",
            request_id=self.req["task_id"],source_ref="codex-owner-v1:"+self.req["task_id"],
            cancelled=0,contract=self.contract,proof=self.proof|changes)

    def test_manual_correction_binds_original_failure_without_source_or_authority(self):
        draft=self.draft()
        self.assertIsNotNone(draft)
        self.assertNotIn(self.broken,json.dumps(draft))
        self.assertFalse(draft["execution_authorized"])
        self.assertFalse(draft["retry_authorized"])
        self.assertEqual(draft["source_sha256"],self.proof["files"][0]["sha256"])
        plan=ai.correction_plan(draft)
        self.assertNotEqual(plan["candidate_request_id"],self.req["task_id"])
        self.assertEqual(plan["execution_attempts_authorized"],0)

    def test_mismatched_functional_failure_or_source_rejected(self):
        self.assertIsNone(self.draft(functional_receipt=self.proof["functional_receipt"]|
                         {"functional_pass":True}))
        self.assertIsNone(self.draft(files=[self.proof["files"][0]|{"sha256":"0"*64}]))

    def test_draft_self_hash_does_not_make_invalid_shape_valid(self):
        for changes in ({"decision":"RUN"},{"failure":"UNKNOWN"},
                        {"repair_iterations_authorized":False},{"extra":"private"}):
            draft=self.draft()|changes
            draft["draft_sha256"]=hashlib.sha256(ai._json({k:v for k,v in draft.items()
                                   if k!="draft_sha256"}).encode()).hexdigest()
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                ai.correction_plan(draft)

    def test_manual_candidate_must_change_source_and_stays_unexecuted(self):
        draft=self.draft()
        plan=ai.correction_plan(draft)
        raw={"plan_sha256":plan["plan_sha256"],"task_id":plan["candidate_request_id"],
             "parent_sha":plan["parent_sha"],"spec_sha256":plan["spec_sha256"],
             "path":ai.PATH,"content":self.broken}
        with self.assertRaises(ValueError):
            ai.correction_candidate(json.dumps(raw),draft)
        raw["content"]=SOURCE
        with patch("builtins.exec",side_effect=AssertionError("no execution")):
            result=ai.correction_candidate(json.dumps(raw),draft)
        self.assertEqual(result["decision"],"STORED_PENDING_SEPARATE_VALIDATION")
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(result["candidate"]["functional_tests"],"NOT_RUN")
