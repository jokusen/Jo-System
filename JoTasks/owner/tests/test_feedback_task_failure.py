"""Synthetic receipt regressions; GOOD is data, never executed here."""
import copy
import json
import unittest
from unittest.mock import patch
import test_failure_feedback as fixtures
from test_failure_feedback import wire, sha
from ops.local_ai import feedback, validate


class FeedbackTaskFailureTests(unittest.TestCase):
 def setUp(self):
  fixtures.FailureFeedbackTests.setUp(self)
  self.binding.update({k:'2'*64 for k in ['contract_sha256','feedback_sha256','input_sha256','grammar_sha256']})
  b=self.binding; nested={k:v for k,v in b.items() if k not in ('transaction_id','verifier_sha256')}
  self.claim.update(b,schema='jotasks-feedback-task-live-claim-v1')
  self.result.update(b,schema='jotasks-feedback-task-result-v1')
  self.result['raw_stdout_sha256']=sha(b'native')
  self.functional.update({k:v for k,v in b.items() if k not in ('transaction_id',)})
  self.findings=[dict(basis='STATIC_REASONING_ONLY',line=2,**{'class':c},evidence='SECRET $(touch /tmp/NEVER)') for c in ['ADJACENCY_NOT_MERGED','BOOLEAN_ENDPOINT_ACCEPTED','OUTER_TYPE_AND_EXCEPTION_CONTRACT']]
  self.review=dict(schema='independent-feedback-live-result-review-v1',status='REJECT',binding=nested,
   findings=self.findings,observed=dict(model_calls_started=1,native_exit=0,functional_attempts=1,functional_exit=1,functional_pass=False,functional_error_class='AssertionError',native_raw_stdout_sha256=sha(b'native'),functional_stdout_sha256=sha(wire(self.raw))),
   checks=dict(all_receipt_bindings_and_raw_hashes_match=True,source_exactly_matches_decoded_model_response=True,original_46_evidence_hashes_unchanged=True,execution_manifest_unchanged=True,single_claim_and_launch_evidence_consistent=True),artifact_sha256={})
  self.acceptance=dict(schema='jotasks-feedback-task-acceptance-v1',status='REJECT',binding=nested,
   native=dict(exit_code=0,complete=True,model_calls=1),functional=dict(attempts=1,case_id=None,error_class='AssertionError',exit_code=1,functional_pass=False,passed_case_count=None,runtime_cause='UNDETERMINED'),static_findings=self.findings,
   slot_permanently_consumed=True,retry_allowed=False,reset_allowed=False,production_installed=False,ai_e2e_verified=False,source_sha256=b['source_sha256'])
  self.evidence.update({'evaluation/claim.json':wire(self.claim),'evaluation/result.json':wire(self.result),'evaluation/functional-result.json':wire(self.functional),
   'evaluation/functional-claim.json':wire(dict(b,attempts=1)),
   'evaluation/functional-limits.json':wire(dict(MemoryMax='268435456',MemorySwapMax='0',TasksMax='16',NoNewPrivileges='yes'))})
  self.reseal()

 def reseal(self):
  self.review['artifact_sha256'].update({'prompt.txt':self.binding['input_sha256'],
   'contract.json':self.binding['contract_sha256'],'feedback.json':self.binding['feedback_sha256'],
   'response.gbnf':self.binding['grammar_sha256'],'stdout.txt':sha(b'native')})
  for p in self.evidence:
   if p not in ['evaluation/acceptance.json','independent-result-review.json']:
    self.review['artifact_sha256'][p.removeprefix('evaluation/')]=sha(self.evidence[p])
  self.evidence['independent-result-review.json']=wire(self.review)
  self.acceptance.update(review_sha256=sha(self.evidence['independent-result-review.json']),result_sha256=sha(self.evidence['evaluation/result.json']),functional_receipt_sha256=sha(self.evidence['evaluation/functional-result.json']))
  self.evidence['evaluation/acceptance.json']=wire(self.acceptance)
  self.pins={p:sha(raw) for p,raw in self.evidence.items()}

 def build(self):
  builder=getattr(feedback,'build_feedback_task_failure',None)
  self.assertTrue(callable(builder),'new receipt profile must be supported')
  return builder(self.evidence,trusted_hashes=self.pins,binding=self.binding,current_head=self.head,expected_head=self.head)

 def test_three_precise_static_classes_no_raw_payload_or_authority(self):
  with patch('subprocess.Popen',side_effect=AssertionError('must stay offline')):
   out=self.build()
  self.assertEqual([o['error_class'] for o in out['observations']],['AssertionError','ADJACENCY','BOOLEAN_ENDPOINT','OUTER_INPUT'])
  self.assertIsNone(out['observations'][0]['case_id']);self.assertIsNone(out['observations'][0]['cases_passed'])
  self.assertEqual(out['binding'],self.binding)
  self.assertFalse(out['execution_authorized']);self.assertFalse(out['retry_authorized'])
  self.assertNotIn('SECRET',json.dumps(out));self.assertNotIn('$(touch',json.dumps(out))

 def test_each_foreign_identity_even_rehashed_is_rejected(self):
  for field in self.binding:
   with self.subTest(field=field):
    saved=copy.deepcopy(self.evidence)
    value=json.loads(self.evidence['evaluation/claim.json']);value[field]='0'*len(self.binding[field])
    self.evidence['evaluation/claim.json']=wire(value);self.reseal()
    with self.assertRaises(ValueError):self.build()
    self.evidence=saved;self.reseal()

 def test_nested_review_and_acceptance_identity_rejected(self):
  for obj in [self.review,self.acceptance]:
   saved=copy.deepcopy(obj['binding']);obj['binding']['task_id']='0'*32;self.reseal()
   with self.assertRaises(ValueError):self.build()
   obj['binding']=saved;self.reseal()

 def test_invented_case_or_retry_or_incomplete_native_rejected(self):
  for key,value in [('case_id','case-1'),('passed_case_count',156),('runtime_cause','ADJACENCY')]:
   saved=copy.deepcopy(self.acceptance['functional']);self.acceptance['functional'][key]=value;self.reseal()
   with self.assertRaises(ValueError):self.build()
   self.acceptance['functional']=saved;self.reseal()
  self.acceptance['retry_allowed']=True;self.reseal()
  with self.assertRaises(ValueError):self.build()

 def test_unknown_duplicate_historical_static_findings_rejected(self):
  for findings in [[],self.findings[:1]*2,[dict(basis='STATIC_REASONING_ONLY',**{'class':'ENDPOINT_ORDER'})]]:
   self.review['findings']=findings;self.acceptance['static_findings']=findings;self.reseal()
   with self.assertRaises(ValueError):self.build()

 def test_hash_missing_stale_and_bool_attempt_rejected(self):
  self.pins['evaluation/result.json']='0'*64
  with self.assertRaises(ValueError):self.build()
  self.reseal();self.evidence.pop('evaluation/functional-result.json')
  with self.assertRaises(ValueError):self.build()

 def test_existing_transport_has_explicit_new_profile(self):
  import inspect
  self.assertIn('evidence_profile',inspect.signature(validate.feedback_receipt).parameters)

 def test_native_review_hash_and_unproven_observed_case_rejected(self):
  self.review['observed']['native_raw_stdout_sha256']='0'*64;self.reseal()
  with self.assertRaises(ValueError):self.build()
  self.review['observed']['native_raw_stdout_sha256']=sha(b'native')
  self.review['observed']['case_id']='invented-case';self.reseal()
  with self.assertRaises(ValueError):self.build()

 def test_incomplete_bool_attempts_and_old_profile_cannot_pass(self):
  for path,key,value in [('evaluation/result.json','model_response_complete',False),
   ('evaluation/result.json','model_calls_started',True),('evaluation/claim.json','model_calls',True),
   ('evaluation/claim.json','schema','jotasks-bound-response-live-claim-v1'),
   ('evaluation/functional-claim.json','attempts',True)]:
   saved=copy.deepcopy(self.evidence)
   obj=json.loads(self.evidence[path]);obj[key]=value;self.evidence[path]=wire(obj);self.reseal()
   with self.subTest(path=path,key=key),self.assertRaises(ValueError):self.build()
   self.evidence=saved;self.reseal()

 def test_rehashed_changed_review_artifact_is_still_rejected(self):
  self.review['artifact_sha256']['result.json']='0'*64
  self.evidence['independent-result-review.json']=wire(self.review)
  self.acceptance['review_sha256']=sha(wire(self.review))
  self.evidence['evaluation/acceptance.json']=wire(self.acceptance)
  self.pins={p:sha(raw) for p,raw in self.evidence.items()}
  with self.assertRaises(ValueError):self.build()

 def test_archive_verifies_complete_seal_and_external_files(self):
  import tempfile
  from pathlib import Path
  from ops.local_ai import feedback_task as task
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory)/'runtime';root.mkdir();review=Path(directory)/'review';review.mkdir()
   files={}
   for path,raw in self.evidence.items():
    if path=='independent-result-review.json':continue
    p=root/path;p.parent.mkdir(exist_ok=True);p.write_bytes(raw);files[path]=sha(raw)
   for i in range(26-len(files)):
    path='sealed-extra-%d'%i;(root/path).write_bytes(b'protected');files[path]=sha(b'protected')
   ext={}
   for name in ['execution.log','host-after.json','host-before.json','independent-readiness.json','independent-result-review.json']:
    raw=self.evidence[name] if name in self.evidence else b'original';(review/name).write_bytes(raw);ext[str(review/name)]=sha(raw)
   seal=wire(dict(schema='jotasks-feedback-task-evidence-seal-v1',status='REJECT',files=files,external_files=ext))
   (root/'evidence-seal.json').write_bytes(seal)
   with patch.object(task,'SEAL_SHA256',sha(seal)),patch.object(task,'REVIEW_DIRECTORY',str(review)),patch.object(task,'retained_binding',return_value=self.binding),patch.object(validate,'_feedback_head',return_value=self.head):
    out=validate.feedback_receipt(root,expected_head=self.head,evidence_profile='feedback-task-v1')
    self.assertEqual(out['binding'],self.binding)
    (root/'sealed-extra-0').write_bytes(b'changed')
    with self.assertRaisesRegex(ValueError,'FEEDBACK_EVIDENCE_REJECTED'):validate.feedback_receipt(root,expected_head=self.head,evidence_profile='feedback-task-v1')

 def test_acceptance_cannot_add_execution_or_retry_authority(self):
  for document in [self.acceptance,self.acceptance['native'],self.acceptance['functional']]:
   for field in ['execution_authorized','retry_authorized']:
    for value in [True,1,0]:
     document[field]=value;self.reseal()
     with self.subTest(field=field,value=value),self.assertRaises(ValueError):self.build()
    document.pop(field);self.reseal()

 def test_review_prompt_packet_grammar_and_native_hashes_bound(self):
  for name in ['prompt.txt','contract.json','feedback.json','response.gbnf','stdout.txt']:
   self.reseal();self.review['artifact_sha256'][name]='0'*64
   self.evidence['independent-result-review.json']=wire(self.review)
   self.acceptance['review_sha256']=sha(wire(self.review));self.evidence['evaluation/acceptance.json']=wire(self.acceptance)
   self.pins={p:sha(raw) for p,raw in self.evidence.items()}
   with self.subTest(name=name),self.assertRaises(ValueError):self.build()
