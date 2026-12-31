import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from ops.local_ai import response_contract as r

STUB='def merge_intervals(intervals):\n    raise ValueError("OFFLINE_FIXTURE_ONLY")\n'

class ResponseContractTests(unittest.TestCase):
 def wire(self,source=STUB):return r.response_prefix()+json.dumps(source,ensure_ascii=True)+'}'
 def test_prompt_shorter_without_spec_or_binding_loss(self):
  p=r.prompt()
  self.assertLessEqual(len(p.encode()),1500)
  self.assertLess(len(p.encode()),2854*0.6)
  self.assertIn(r.ai.SPECIFICATION,p)
  for value in [r.TASK,r.PARENT,r.binding()['spec_sha256'],'intervals.py']:
   self.assertIn(value,p)
  self.assertNotIn('def merge_intervals(',p)
  self.assertNotIn('previous source',p.lower())
 def test_header_before_content_and_exact_grammar_prefix(self):
  prefix=r.response_prefix()
  self.assertLess(prefix.index('task_id'),prefix.index('parent_sha'))
  self.assertLess(prefix.index('spec_sha256'),prefix.index('content'))
  self.assertIn(json.dumps(prefix),r.grammar())
  self.assertTrue(self.wire().startswith(prefix))
 def test_structure_pass_is_never_functional_or_model_success(self):
  with patch.object(r.verifier,'verify',side_effect=AssertionError('NO_SOURCE_EXECUTION')):
   value=r.parse(self.wire())
  self.assertEqual(value['phase'],'VALIDATION_REQUIRED')
  self.assertEqual(value['functional_tests'],'NOT_RUN')
  self.assertFalse(value['model_call_verified'])
  self.assertFalse(value['model_identity_verified'])
  self.assertEqual(value['files'][0]['content'],STUB)
 def test_each_binding_mutation_and_order_rejected(self):
  good=json.loads(self.wire())
  for key in ['task_id','parent_sha','spec_sha256','path']:
   bad=good.copy();bad[key]='CHANGED'
   with self.subTest(key=key),self.assertRaises(ValueError):r.parse(json.dumps(bad,separators=(',',':')))
  bad={'content':STUB,**{k:v for k,v in good.items() if k!='content'}}
  with self.assertRaises(ValueError):r.parse(json.dumps(bad,separators=(',',':')))
 def test_truncation_duplicate_extra_suffix_and_wrong_type(self):
  good=self.wire()
  cases=[None,b'{}',good[:-1],good[:-5],good+' trailing','```json\n'+good+'\n```',good+'\n',r.response_prefix()+'null}',r.response_prefix()+'""}',good[:-1]+',"content":"bad"}',good[:-1]+',"other":1}']
  for raw in cases:
   with self.subTest(raw=str(raw)[:80]),self.assertRaises(ValueError):r.parse(raw)
 def test_size_limits(self):
  for source in [STUB+' '*2048,STUB+'#'+'é'*1100]:
   with self.assertRaises(ValueError):r.parse(self.wire(source))
  with self.assertRaises(ValueError):r.parse(' '*8193)
 def test_prints_demos_imports_and_nested_code_rejected(self):
  cases=[STUB+'print(1)\n','def merge_intervals(intervals):\n    print(intervals)\n    return []\n','import os\n'+STUB,'def merge_intervals(intervals):\n    def helper():\n        pass\n    return []\n','def merge_intervals(intervals=[]):\n    return []\n']
  for source in cases:
   with self.subTest(source=source),self.assertRaises(ValueError):r.parse(self.wire(source))
 def test_bundle_is_closed_non_authorizing_and_resources_unchanged(self):
  b=r.bundle()
  self.assertFalse(b['live_enabled']);self.assertFalse(b['selected_by_launcher'])
  self.assertEqual(b['task_id'],r.TASK)
  self.assertEqual(b['native_intent_sha256'],r.NATIVE_INTENT_SHA)
  self.assertEqual(b['limits'],r.c.intent()['limits'])
  self.assertEqual(b['engine_sha256'],r.profiles.ENGINE_SHA)
  self.assertEqual(b['model_sha256'],r.profiles.SEVEN.model_sha)
  with self.assertRaises(ValueError):r.profiles.profile_for_cli(['--run-once-7b','--response-profile',r.PROFILE_ID])
 def test_request_spec_and_budget_tampering_rejected(self):
  b=r.binding()
  for key in ['task_id','parent_sha','specification','spec_sha256','limits']:
   bad=copy.deepcopy(b);bad[key]='CHANGED'
   with self.subTest(key=key),self.assertRaises(ValueError):r.validate_binding(bad)
 def test_actual_failure_pin_change_denied(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory)
   with self.assertRaises(ValueError):r.verify_failure_evidence(root)
 def test_response_profile_rejects_semantically_unproven_stub_only_at_later_gates(self):
  # A syntactically valid stub deliberately demonstrates the separation of gates.
  candidate=r.parse(self.wire('def merge_intervals(intervals):\n    return []\n'))
  self.assertEqual(candidate['functional_tests'],'NOT_RUN')
  self.assertEqual(candidate['independent_review'],'NOT_RUN')
  self.assertEqual(candidate['delivery_status'],'NOT_DELIVERED')
 def test_new_candidate_input_hash_refers_to_new_prompt(self):
  import hashlib
  value=r.parse(self.wire())
  self.assertEqual(value['input_sha256'],hashlib.sha256(r.prompt().encode()).hexdigest())
  self.assertIn('legacy_contract_prompt_sha256',value)
 def test_changed_specification_cannot_rebind_contract(self):
  with patch.object(r.ai,'SPECIFICATION',r.ai.SPECIFICATION+' CHANGED'):
   with self.assertRaises(ValueError):r.binding()
 def test_surrogates_and_nonfinite_content_fail_closed(self):
  for source_json in ['"\\ud800"','NaN','true','123']:
   with self.assertRaises(ValueError):r.parse(r.response_prefix()+source_json+'}')
 def test_offline_argv_changes_only_response_grammar(self):
  expected=list(r.c.intent()['engine_argv']);index=expected.index('-jf')
  expected[index:index+2]=['--grammar-file','/response.gbnf']
  self.assertEqual(r.bundle()['proposed_engine_argv'],expected)
  self.assertFalse(r.bundle()['selected_by_launcher'])
