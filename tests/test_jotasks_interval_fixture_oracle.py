# SPDX-License-Identifier: EUPL-1.2
"""Original oracle witnessed only with explicitly authored trusted callables."""
import json
import subprocess
import sys
import unittest
import unittest.mock
from JoTasks import interval_fixture_oracle as v

def merge_intervals(intervals):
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

GOOD='def merge_intervals(intervals):\n    if not isinstance(intervals, list) or len(intervals) > 128:\n        raise ValueError()\n    for item in intervals:\n        if not isinstance(item, list) or len(item) != 2:\n            raise ValueError()\n        if any(type(x) is not int for x in item):\n            raise ValueError()\n        if not -1000000 <= item[0] <= item[1] <= 1000000:\n            raise ValueError()\n    merged = []\n    for start, end in sorted(intervals):\n        if merged and start <= merged[-1][1] + 1:\n            merged[-1][1] = max(merged[-1][1], end)\n        else:\n            merged.append([start, end])\n    return merged\n'

class VerifierTests(unittest.TestCase):
    def test_complete_authored_fixture(self):
        result=v.verify_fixture(merge_intervals)
        self.assertTrue(result['functional_pass'])
        self.assertEqual(result['cases'],157)
        self.assertFalse(result['execution_authorized'])
        self.assertEqual(result['mode'],'AUTHORED_FIXTURE_ONLY')
        self.assertNotIn('source_sha256',result)
    def test_original_safe_sort_key_lambda_compiles_only(self):
        with unittest.mock.patch('builtins.exec',side_effect=AssertionError('no execution')):
            v.audit(GOOD.replace('sorted(intervals)','sorted(intervals, key=lambda pair: pair[0])'))
    def test_incomplete_authored_callable_rejected(self):
        def bad(intervals): return []
        with self.assertRaises(AssertionError): v.verify_fixture(bad)
    def test_new_output_and_128_boundary(self):
        def alias(intervals):
            if intervals==[]: return intervals
            return merge_intervals(intervals)
        def boundary(intervals):
            if type(intervals) is list and len(intervals)==128: raise ValueError()
            return merge_intervals(intervals)
        for fn in (alias,boundary):
            with self.subTest(fn=fn.__name__),self.assertRaises((AssertionError,ValueError)):
                v.verify_fixture(fn)
    def test_mutation_and_missing_adjacent_merge_rejected(self):
        def mutate(intervals):
            result=merge_intervals(intervals)
            intervals.reverse()
            return result
        def not_adjacent(intervals):
            result=merge_intervals(intervals)
            if intervals==[[3,4],[1,2]]: return [[1,2],[3,4]]
            return result
        for fn in (mutate,not_adjacent):
            with self.subTest(fn=fn.__name__),self.assertRaises((AssertionError,ValueError)):
                v.verify_fixture(fn)
    def test_optimized_python_still_rejects_wrong_authored_callable(self):
        script=("import sys; sys.path.insert(0,'tests'); "
                "from test_jotasks_interval_fixture_oracle import merge_intervals; "
                "from JoTasks.interval_fixture_oracle import verify_fixture; "
                "verify_fixture(lambda value:(merge_intervals(value),[])[1])")
        result=subprocess.run([sys.executable,'-O','-B','-c',script],capture_output=True,timeout=10)
        self.assertNotEqual(result.returncode,0)
        self.assertIn(b'RESULT',result.stderr)

    def test_unsafe_ast_never_executes(self):
     for body in ['__import__("os")._exit(0)','print("PASS")','return intervals.__class__','return type("Fake", (), {})','sorted = type; return sorted("Fake", (), {})','return type(*["Fake", (), {}])','match intervals:\n        case list(__class__=cls): return []']:
      with self.subTest(body=body),self.assertRaises(ValueError):v.audit('def merge_intervals(intervals):\n    '+body+'\n')
