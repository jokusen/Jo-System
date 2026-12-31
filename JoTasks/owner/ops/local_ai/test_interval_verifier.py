import unittest
from ops.local_ai import interval_verifier as v
GOOD='''def merge_intervals(intervals):
    if not isinstance(intervals, list) or len(intervals) > 128:
        raise ValueError()
    for item in intervals:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError()
        if any(type(x) is not int for x in item):
            raise ValueError()
        if not -1000000 <= item[0] <= item[1] <= 1000000:
            raise ValueError()
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged
'''
class VerifierTests(unittest.TestCase):
 def test_complete_authored_fixture_not_model(self):
  result=v.verify(GOOD);self.assertTrue(result['functional_pass']);self.assertGreater(result['cases'],100)
 def test_safe_sort_key_lambda_is_accepted(self):
  result=v.verify(GOOD.replace('sorted(intervals)','sorted(intervals, key=lambda pair: pair[0])'))
  self.assertTrue(result['functional_pass'])
 def test_incomplete_code_is_not_functionally_verified(self):
  with self.assertRaises(AssertionError):v.verify('def merge_intervals(intervals):\n    return []\n')
 def test_mutating_or_nonadjacent_algorithm_rejected(self):
  for code in [GOOD.replace('sorted(intervals)','intervals').replace('    merged = []','    intervals.sort()\n    merged = []'),GOOD.replace(' + 1','')]:
   with self.subTest(code=code[:30]),self.assertRaises((AssertionError,ValueError)):v.verify(code)
 def test_new_output_and_full_valid_128_boundary(self):
  cheats=[GOOD.replace('len(intervals) > 128','len(intervals) > 127'),
          GOOD.replace('    if not isinstance', '    if isinstance(intervals, list) and len(intervals) == 0: return intervals\n    if not isinstance',1)]
  for code in cheats:
   with self.subTest(code=code[:30]),self.assertRaises((AssertionError,ValueError)):v.verify(code)
 def test_unsafe_ast_never_executes(self):
  for body in ['__import__("os")._exit(0)','print("PASS")','return intervals.__class__','return type("Fake", (), {})','sorted = type; return sorted("Fake", (), {})','return type(*["Fake", (), {}])','match intervals:\n        case list(__class__=cls): return []']:
   with self.subTest(body=body),self.assertRaises(ValueError):v.audit('def merge_intervals(intervals):\n    '+body+'\n')
