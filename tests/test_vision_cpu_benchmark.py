# SPDX-License-Identifier: EUPL-1.2
import unittest
from unittest.mock import patch
from JoLight import vision_cpu_benchmark as cpu

class CpuBenchmarkTests(unittest.TestCase):
    def test_p95_nearest_rank_for_small_samples(self):
        with patch.object(cpu.time,'perf_counter', side_effect=[0,.001,1,1.002,2,2.003]):
            r=cpu.benchmark(96,72,None,3)
        self.assertEqual(r['median_ms'],2.0)
        self.assertEqual(r['p95_ms'],3.0)
        self.assertEqual(r['samples'],3)
    def test_direct_call_rejects_bad_profile_before_allocating(self):
        for args in ((95,72,None,3),(96,72,True,3),(96,72,95,3),(96,72,None,0),(96,72,1921,3)):
            with self.subTest(args=args),self.assertRaises(ValueError):
                cpu.benchmark(*args)
    def test_real_benchmark_runs_both_profiles(self):
        for limit in (None,96):
            r=cpu.benchmark(128,96,limit,3)
            self.assertEqual(r['source'],[128,96]);self.assertEqual(r['max_width'],limit)
            self.assertGreaterEqual(r['p95_ms'],r['median_ms'])
            self.assertIn('excludes video decoding',r['note'])
