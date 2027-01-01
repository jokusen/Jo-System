# SPDX-License-Identifier: EUPL-1.2
import unittest

from JoLight.timed_structure_benchmark import CASES, metrics


class BenchmarkIntervalValidationTests(unittest.TestCase):
    def assert_invalid_in_either_collection(self, entries):
        for wanted, forbidden in ((entries, []), ([], entries)):
            with self.subTest(wanted=wanted, forbidden=forbidden):
                with self.assertRaises(ValueError):
                    metrics([0, 1], ['steady', 'drop'], wanted, forbidden)

    def test_invalid_collections_and_interval_shapes(self):
        for entries in (None, 42, '', {}, [None], ['abc'], [(0, 1)],
                        [(0, 1, 'drop', 2)], [(0, 1, 'drop'), ()]):
            self.assert_invalid_in_either_collection(entries)

    def test_invalid_bounds(self):
        for value in (None, '1', False, True, float('nan'), float('inf'),
                      float('-inf'), 10**400):
            self.assert_invalid_in_either_collection([(value, 2, 'drop')])
            self.assert_invalid_in_either_collection([(0, value, 'drop')])
        for start, end in ((-1, 1), (0, 0), (2, 1), (0, 1e9 + 1)):
            self.assert_invalid_in_either_collection([(start, end, 'break')])

    def test_invalid_targets(self):
        for target in (None, False, 1, [], {}, '', ' ', 'DROP', 'drop ', 'invalid'):
            self.assert_invalid_in_either_collection([(0, 2, target)])

    def test_same_target_conflicts_even_without_observations(self):
        for start, end in ((2, 5), (1, 3), (4, 6), (3, 4), (1, 6)):
            with self.subTest(start=start, end=end):
                wanted = [(0, 1, 'build'), (2, 5, 'drop')]
                forbidden = [(0, 1, 'break'), (start, end, 'drop')]
                with self.assertRaises(ValueError):
                    metrics([], [], wanted, forbidden)

    def test_touching_intervals_and_different_targets(self):
        result = metrics([0, 1, 1.5, 2], ['drop', 'steady', 'drop', 'drop'],
                         ((1, 2, 'drop'),),
                         [[0, 1, 'drop'], [2, 3, 'drop'], [1, 2, 'break']])
        self.assertEqual(result['targets'], [dict(target='drop', start=1, end=2,
                                                  delay=0.5, coverage=0.5)])
        self.assertEqual([item['count'] for item in result['forbidden']], [1, 1, 0])

    def test_valid_bounds_and_empty_observation_window(self):
        result = metrics([], [], [(0, 1e9, 'steady')], [(0, 1e9, 'unknown')])
        self.assertIsNone(result['targets'][0]['delay'])
        self.assertIsNone(result['targets'][0]['coverage'])
        self.assertEqual(result['forbidden'][0]['count'], 0)

    def test_existing_scenario_intervals_are_valid(self):
        for name, (_, wanted, forbidden) in CASES.items():
            with self.subTest(case=name):
                result = metrics([], [], wanted, forbidden)
                self.assertEqual(len(result['targets']), len(wanted))
                self.assertEqual(len(result['forbidden']), len(forbidden))
