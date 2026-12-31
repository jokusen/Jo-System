"""Offline synthetic receipts and authored fixtures; no retained model execution."""
import json
import unittest
from ops.local_ai import validate, interval_verifier as verifier, response_contract
from ops.local_ai.test_interval_verifier import GOOD


class FunctionalQualityGateTests(unittest.TestCase):
 def setUp(self):
  self.claim=dict(task_id='a'*32,parent_sha='b'*40,verifier_sha256='c'*64)
  self.source_sha='d'*64
  self.value=dict(schema='jotasks-interval-functional-v1',functional_pass=True,cases=157,source_sha256=self.source_sha)
  self.capture=dict(reason='COMPLETED',returncode=0)

 def assess(self,raw=None,captured=None):
  return validate.functional_receipt(json.dumps(self.value).encode() if raw is None else raw,
   self.capture if captured is None else captured,self.claim,self.source_sha)

 def test_exact_original_success_receipt_is_preserved(self):
  result=self.assess()
  self.assertIs(result['functional_pass'],True)
  self.assertEqual(result['cases'],157)
  self.assertEqual(result['verifier_sha256'],self.claim['verifier_sha256'])

 def test_success_with_error_or_unknown_fields_is_rejected(self):
  for key,value in [('error_class','AssertionError'),('review','PASS'),('extra',None)]:
   with self.subTest(key=key):
    raw=json.dumps(dict(self.value,**{key:value})).encode()
    self.assertIs(self.assess(raw)['functional_pass'],False)

 def test_exit_code_requires_actual_integer_zero(self):
  for code in [False,True,0.0,'0',None,1,-9]:
   with self.subTest(code=repr(code)):
    self.assertIs(self.assess(captured=dict(reason='COMPLETED',returncode=code))['functional_pass'],False)

 def test_nonfinite_json_and_duplicate_keys_are_rejected(self):
  for token in ['NaN','Infinity','-Infinity']:
   raw=json.dumps(self.value)[:-1]+',"extra":'+token+'}'
   with self.subTest(token=token):self.assertFalse(self.assess(raw.encode())['functional_pass'])
  raw=json.dumps(self.value)[:-1]+',"cases":157}'
  self.assertFalse(self.assess(raw.encode())['functional_pass'])

 def test_malformed_capture_fails_closed(self):
  for captured in [[],None,'COMPLETED',0]:
   with self.subTest(captured=captured):
    result=validate.functional_receipt(json.dumps(self.value).encode(),captured,self.claim,self.source_sha)
    self.assertFalse(result['functional_pass'])

 def test_malformed_encoding_depth_and_size_fail_closed(self):
  for raw in [b'\xff',b'['*1100+b']'*1100,b'x'*8193,b'{}',b'[]',b'null',b'']:
   with self.subTest(raw=raw[:15]):self.assertFalse(self.assess(raw)['functional_pass'])

 def test_success_requires_exact_count_boolean_and_source_binding(self):
  for field,value in [('cases',156),('cases',158),('cases',157.0),('functional_pass',1),('source_sha256','e'*64)]:
   with self.subTest(field=field,value=value):
    self.assertFalse(self.assess(json.dumps(dict(self.value,**{field:value})).encode())['functional_pass'])

 def test_invalid_expected_binding_fails_closed(self):
  for source in ['', 'D'*64, 'z'*64, None]:
   self.source_sha=source
   self.value['source_sha256']=source
   with self.subTest(source=source):self.assertFalse(self.assess()['functional_pass'])

 def test_negative_receipt_only_retains_allowed_error_class(self):
  raw=b'{"schema":"jotasks-interval-functional-v1","functional_pass":false,"error_class":"AssertionError"}'
  result=self.assess(raw,captured=dict(reason='COMPLETED',returncode=1))
  self.assertFalse(result['functional_pass']);self.assertEqual(result['error_class'],'AssertionError')
  self.assertNotIn('cases',result)
  for changed in [dict(schema='wrong',functional_pass=False,error_class='AssertionError'),
    dict(schema='jotasks-interval-functional-v1',functional_pass=True,error_class='AssertionError'),
    dict(schema='jotasks-interval-functional-v1',functional_pass=False,error_class='SecretPayload')]:
   self.assertNotIn('error_class',self.assess(json.dumps(changed).encode()))


class AuthoredDefectRegressionTests(unittest.TestCase):
 def rejected(self,source,reason):
  # This is the pre-existing authored GOOD fixture, never the sealed candidate.
  with self.assertRaisesRegex(AssertionError,reason):verifier.verify(source)

 def test_authored_missing_adjacency_is_rejected(self):
  self.rejected(GOOD.replace(' + 1',''),'RESULT')

 def test_authored_boolean_acceptance_is_rejected(self):
  self.rejected(GOOD.replace('type(x) is not int','not isinstance(x, int)'),'INVALID_INPUT_NOT_REJECTED')

 def test_authored_missing_order_validation_is_rejected(self):
  self.rejected(GOOD.replace('item[0] <= item[1]','item[0] <= 1000000 and -1000000 <= item[1]'),'INVALID_INPUT_NOT_REJECTED')

 def test_authored_missing_coordinate_bounds_is_rejected(self):
  self.rejected(GOOD.replace('-1000000 <= item[0] <= item[1] <= 1000000','item[0] <= item[1]'),'INVALID_INPUT_NOT_REJECTED')

 def test_authored_inner_alias_and_mutation_are_rejected(self):
  for source in [GOOD.replace('merged.append([start, end])','merged.append(intervals[0])'),
    GOOD.replace('    merged = []','    intervals.sort()\n    merged = []')]:
   with self.subTest(source=source):self.rejected(source,'INPUT_MUTATION|INNER_OUTPUT_ALIAS')

 def test_structurally_valid_bad_fixture_stays_unverified(self):
  source=GOOD.replace(' + 1','')
  candidate=response_contract.parse(response_contract.response_prefix()+json.dumps(source)+'}')
  self.assertEqual(candidate['phase'],'VALIDATION_REQUIRED')
  self.assertEqual(candidate['functional_tests'],'NOT_RUN')
  self.assertFalse(candidate['model_call_verified'])
  self.assertEqual(candidate['independent_review'],'NOT_RUN')
  self.assertEqual(candidate['delivery_status'],'NOT_DELIVERED')
