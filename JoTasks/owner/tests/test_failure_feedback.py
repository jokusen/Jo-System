"""Synthetic offline evidence only; never execute a retained model candidate."""
import copy
import hashlib
import json
import unittest
from unittest.mock import patch
import ai_software as ai
from ops.local_ai import validate, feedback
from ops.local_ai.test_interval_verifier import GOOD


def wire(value):
 return json.dumps(value,sort_keys=True).encode()


def sha(raw):
 return hashlib.sha256(raw).hexdigest()


class FailureFeedbackTests(unittest.TestCase):
 def setUp(self):
  self.binding=dict(task_id='a'*32,parent_sha='b'*40,execution_release='c'*40,
   transaction_id='synthetic-offline-fixture',spec_sha256=sha(ai.SPECIFICATION.encode()),
   source_sha256=sha(GOOD.encode()),verifier_sha256='d'*64,
   engine_sha256='e'*64,model_sha256='f'*64)
  b=self.binding
  self.head='1'*40
  self.request=ai.request(b['task_id'],b['parent_sha'],evaluation_profile='local-qwen7b-v1')
  self.claim=dict(b,schema='jotasks-bound-response-live-claim-v1',model_calls=1,launch_attempts=1,retry=False)
  self.result=dict(b,schema='jotasks-bound-response-result-v1',actual_model_invocation_verified=True,
   model_response_complete=True,capture=dict(reason='COMPLETED',returncode=0),
   model_calls_started=1,launch_attempts=1,production_installed=False,ai_e2e_verified=False,
   functional_test='PENDING_BOUND_SANDBOX_ONCE')
  self.capture=dict(reason='COMPLETED',returncode=1)
  self.raw=dict(schema='jotasks-interval-functional-v1',functional_pass=False,error_class='AssertionError')
  self.functional=validate.functional_receipt(wire(self.raw),self.capture,self.claim,b['source_sha256'])
  self.acceptance=dict(b,schema='jotasks-bound-response-acceptance-v1',decision='REJECT',
   actual_model_calls=1,actual_model_invocation_verified=True,complete_bound_response=True,
   model_exit_code=0,functional_attempts=1,functional_pass=False,functional_error_class='AssertionError',
   all_157_cases_passed=False,static_review='REJECT',ai_e2e_verified=False,model_task_success=False,
   production_installed=False,retries=0)
  self.review=dict(schema='jotasks-independent-bound-response-result-review-v1',
   execution_release=b['execution_release'],review_mode='STATIC_ONLY_NO_GENERATED_SOURCE_EXECUTION',
   model_calls_by_reviewer=0,generated_source_executions_by_reviewer=0,source_repaired=False,
   judgment='REJECT_FUNCTIONAL_ASSERTION_ERROR',functional_result=self.functional,
   receipt_sha256={'intervals.py':b['source_sha256'],'functional-result.json':sha(wire(self.functional))},
   model_result=dict(one_actual_call_verified=True,exit=0,response_complete_and_bound=True,source_sha256=b['source_sha256']),
   static_findings=[dict(defect=d,evidence='UNTRUSTED $(touch /tmp/NO) SECRET; def injected(): pass') for d in [
    'adjacent_closed_integer_intervals_not_merged','booleans_accepted',
    'reversed_endpoints_not_rejected','out_of_range_endpoints_not_rejected']],
   ai_e2e_verified=False,retry_authorized=False)
  self.evidence={'evaluation/claim.json':wire(self.claim),'evaluation/request.json':wire(self.request),
   'evaluation/result.json':wire(self.result),'evaluation/intervals.py':GOOD.encode(),
   'evaluation/functional-capture.json':wire(self.capture),'evaluation/functional-stdout.txt':wire(self.raw),
   'evaluation/functional-result.json':wire(self.functional),'evaluation/acceptance.json':wire(self.acceptance),
   'independent-result-review.json':wire(self.review)}
  self.pins={k:sha(v) for k,v in self.evidence.items()}

 def build(self):
  from ops.local_ai.feedback import build_failure_feedback
  return build_failure_feedback(self.evidence,trusted_hashes=self.pins,binding=self.binding,
   current_head=self.head,expected_head=self.head)

 def change(self,path,value):
  self.evidence[path]=wire(value);self.pins[path]=sha(self.evidence[path])

 def test_valid_feedback_separates_measurement_from_static_review(self):
  f=self.build()
  self.assertEqual(f['status'],'FEEDBACK_READY_REJECTED_CANDIDATE')
  self.assertEqual(f['binding'],self.binding)
  self.assertEqual(f['producer_head'],self.head)
  self.assertEqual(f['evidence_sha256'],self.pins)
  self.assertEqual(f['observations'][0],dict(phase='FUNCTIONAL',status='FAILED',
   error_class='AssertionError',basis='ORIGINAL_VERIFIER_RECEIPT',exit_code=1,
   case_id=None,runtime_cause='UNDETERMINED',cases_passed=None))
  self.assertEqual(len(f['observations']),5)
  self.assertTrue(all(o['basis']=='INDEPENDENT_STATIC_REVIEW' for o in f['observations'][1:]))
  self.assertFalse(f['retry_authorized']);self.assertFalse(f['execution_authorized'])
  self.assertFalse(f['ai_e2e_verified']);self.assertEqual(f['slot_status'],'CONSUMED_UNCHANGED')
  self.assertEqual(f['required_cases'],157)

 def test_no_raw_review_text_candidate_code_or_commands_leave_boundary(self):
  with patch('builtins.exec',side_effect=AssertionError('NO_EXEC')),patch('subprocess.Popen',side_effect=AssertionError('NO_PROCESS')):
   f=self.build()
  serialized=json.dumps(f)
  for forbidden in ['SECRET','touch /tmp','def injected','def merge_intervals','mutation','alias']:
   self.assertNotIn(forbidden,serialized)
  self.assertLess(len(serialized.encode()),8192)

 def test_stale_producer_head_is_not_historical_execution_release(self):
  self.head='2'*40
  from ops.local_ai.feedback import build_failure_feedback
  with self.assertRaisesRegex(ValueError,'FEEDBACK_EVIDENCE_REJECTED'):
   build_failure_feedback(self.evidence,trusted_hashes=self.pins,binding=self.binding,
    current_head=self.head,expected_head='1'*40)

 def test_missing_changed_and_extra_evidence_are_rejected(self):
  for mode in ['missing','changed','extra','missing_pin','bad_pin']:
   with self.subTest(mode=mode):
    saved=copy.deepcopy((self.evidence,self.pins))
    if mode=='missing':self.evidence.pop('evaluation/result.json')
    if mode=='changed':self.evidence['evaluation/result.json']+=b' '
    if mode=='extra':self.evidence['untrusted.py']=b'code'
    if mode=='missing_pin':self.pins.pop('evaluation/result.json')
    if mode=='bad_pin':self.pins['evaluation/result.json']='0'*64
    with self.assertRaises(ValueError):self.build()
    self.evidence,self.pins=saved

 def test_other_task_parent_spec_model_engine_execution_and_transaction_rejected(self):
  for key in self.binding:
   with self.subTest(key=key):
    changed=dict(self.claim);changed[key]='0'*len(self.binding[key])
    self.change('evaluation/claim.json',changed)
    with self.assertRaises(ValueError):self.build()
  self.change('evaluation/claim.json',self.claim)

 def test_malformed_bounded_json_even_when_hash_matches(self):
  path='evaluation/result.json'
  for raw in [b'\xff',b'null',b'[]',b'{"a":1,"a":1}',b'{"a":NaN}',b'{"a":Infinity}',b'['*1100+b']'*1100,b'x'*65537,b'']:
   with self.subTest(raw=raw[:25]):
    self.evidence[path]=raw;self.pins[path]=sha(raw)
    with self.assertRaises(ValueError):self.build()

 def test_unverified_incomplete_transport_and_pending_only_rejected(self):
  for key,value in [('actual_model_invocation_verified',False),('model_response_complete',False),
   ('capture',dict(reason='COMPLETED',returncode=False)),('capture',dict(reason='TIMEOUT',returncode=1)),
   ('model_calls_started',True),('launch_attempts',2),('ai_e2e_verified',True)]:
   with self.subTest(key=key,value=value):
    self.change('evaluation/result.json',dict(self.result,**{key:value}))
    with self.assertRaises(ValueError):self.build()
  self.change('evaluation/result.json',self.result)
  self.evidence.pop('evaluation/functional-result.json')
  with self.assertRaises(ValueError):self.build()

 def test_functional_receipt_must_match_raw_capture_and_binding(self):
  for path,value in [('evaluation/functional-capture.json',dict(reason='COMPLETED',returncode=-9)),
   ('evaluation/functional-capture.json',dict(reason='COMPLETED',returncode=2)),
   ('evaluation/functional-capture.json',dict(reason='COMPLETED',returncode=0)),
   ('evaluation/functional-capture.json',dict(reason='COMPLETED',returncode=True)),
   ('evaluation/functional-stdout.txt',dict(self.raw,error_class='SecretPayload')),
   ('evaluation/functional-result.json',dict(self.functional,case_id=2)),
   ('evaluation/functional-result.json',dict(self.functional,source_sha256='0'*64))]:
   with self.subTest(path=path,value=value):
    saved=copy.deepcopy((self.evidence,self.pins));self.change(path,value)
    with self.assertRaises(ValueError):self.build()
    self.evidence,self.pins=saved

 def test_contradictory_acceptance_review_or_reviewer_provenance_rejected(self):
  for path,value in [('evaluation/acceptance.json',dict(self.acceptance,decision='PASS')),
   ('evaluation/acceptance.json',dict(self.acceptance,functional_pass=True)),
   ('evaluation/acceptance.json',dict(self.acceptance,all_157_cases_passed=True)),
   ('independent-result-review.json',dict(self.review,retry_authorized=True)),
   ('independent-result-review.json',dict(self.review,functional_result=dict(self.functional,functional_pass=0))),
   ('independent-result-review.json',dict(self.review,generated_source_executions_by_reviewer=1)),
   ('independent-result-review.json',dict(self.review,functional_result=dict(self.functional,error_class='TypeError'))),
   ('independent-result-review.json',dict(self.review,receipt_sha256=dict(self.review['receipt_sha256'],**{'result.json':'0'*64}))),
   ('independent-result-review.json',dict(self.review,receipt_sha256={'intervals.py':'0'*64}))]:
   with self.subTest(path=path,value=value):
    saved=copy.deepcopy((self.evidence,self.pins));self.change(path,value)
    with self.assertRaises(ValueError):self.build()
    self.evidence,self.pins=saved

 def test_unknown_duplicate_historical_or_empty_review_findings_rejected(self):
  for findings in [[],[dict(defect='mutation')],[dict(defect='booleans_accepted')]*2,[dict(defect='$(rm)')]]:
   with self.subTest(findings=findings):
    self.change('independent-result-review.json',dict(self.review,static_findings=findings))
    with self.assertRaises(ValueError):self.build()

 def test_untrusted_request_spec_and_source_are_rejected(self):
  self.change('evaluation/request.json',dict(self.request,specification='weakened'))
  with self.assertRaises(ValueError):self.build()
  self.change('evaluation/request.json',self.request)
  self.evidence['evaluation/intervals.py']=b'not source';self.pins['evaluation/intervals.py']=sha(b'not source')
  with self.assertRaises(ValueError):self.build()

 def test_invalid_containers_and_missing_owner_binding_fail_closed(self):
  from ops.local_ai.feedback import build_failure_feedback
  for evidence,pins,binding in [(None,self.pins,self.binding),(self.evidence,{},self.binding),
   (self.evidence,self.pins,{}),(self.evidence,self.pins,dict(self.binding,task_id=[]))]:
   with self.subTest(binding=binding),self.assertRaisesRegex(ValueError,'FEEDBACK_EVIDENCE_REJECTED'):
    build_failure_feedback(evidence,trusted_hashes=pins,binding=binding,current_head=self.head,expected_head=self.head)

 def test_existing_validation_path_exposes_read_only_feedback(self):
  self.assertTrue(callable(getattr(validate,'feedback_receipt',None)))

class FeedbackArchiveTests(unittest.TestCase):
 def test_private_regular_file_read(self):
  import tempfile
  from pathlib import Path
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);(root/'receipt').write_bytes(b'original')
   self.assertEqual(validate._feedback_read(root,'receipt',64),b'original')

 def test_archive_rejects_symlinks_parent_escape_oversize_and_special_files(self):
  import os,tempfile
  from pathlib import Path
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);(root/'real').mkdir();(root/'real'/'receipt').write_bytes(b'12345')
   (root/'link').symlink_to(root/'real',target_is_directory=True)
   (root/'linked').symlink_to(root/'real'/'receipt')
   os.mkfifo(root/'fifo')
   for path,limit in [('link/receipt',64),('linked',64),('../escape',64),('/etc/passwd',64),('real/receipt',4),('real',64),('fifo',64)]:
    with self.subTest(path=path),self.assertRaises(ValueError):validate._feedback_read(root,path,limit)

 def test_adapter_rejects_untrusted_or_missing_seal(self):
  import tempfile
  from pathlib import Path
  with tempfile.TemporaryDirectory() as directory:
   for content in [None,b'{}',b'{"evaluation/intervals.py":"forged"}']:
    if content is not None:(Path(directory)/'evidence-seal.json').write_bytes(content)
    with self.assertRaisesRegex(ValueError,'FEEDBACK_EVIDENCE_REJECTED'):
     validate.feedback_receipt(directory,expected_head='1'*40)

 def test_feedback_cli_routes_before_execution_imports(self):
  import io
  with patch('sys.argv',['validate.py','--feedback-only','--expected-head','1'*40]),patch.object(validate,'feedback_receipt',return_value={'execution_authorized':False}) as read,patch('sys.stdout',new_callable=io.StringIO) as output:
   validate.main()
  self.assertFalse(json.loads(output.getvalue())['execution_authorized'])
  read.assert_called_once()


class FeedbackProducerTests(unittest.TestCase):
 def test_adapter_requires_clean_matching_source_head(self):
  import tempfile,subprocess
  from pathlib import Path
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory)
   def git(*args):return subprocess.check_output(['git','-C',directory,*args],stderr=subprocess.PIPE,text=True).strip()
   git('init');(root/'source').write_text('original')
   git('add','source');git('-c','user.name=Offline Fixture','-c','user.email=fixture@invalid','commit','-m','offline fixture')
   head=git('rev-parse','HEAD')
   with patch.object(validate,'REPO',root):
    self.assertEqual(validate._feedback_head(head),head)
    with self.assertRaises(ValueError):validate._feedback_head('0'*40)
    (root/'source').write_text('changed')
    with self.assertRaises(ValueError):validate._feedback_head(head)
    (root/'source').write_text('original');(root/'untracked').write_text('unreviewed')
    with self.assertRaises(ValueError):validate._feedback_head(head)
