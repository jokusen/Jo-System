# SPDX-License-Identifier: EUPL-1.2

import math
import unittest
from xml.etree import ElementTree

from JoHome import heating_curve as curve


class HeatingCurveRegressionTests(unittest.TestCase):
    @staticmethod
    def reference(a, b):
        return {
            "status": "historical_menu_record_unverified",
            "recorded_on": "2000-01-01",
            "points": [{"outdoor_c": a, "flow_target_c": 50},
                       {"outdoor_c": b, "flow_target_c": 0}],
        }

    def test_decimal_minimum_span_is_inclusive(self):
        for a, b in ((10, 10.01), (-10.01, -10), (99.99, 100)):
            with self.subTest(a=a, b=b):
                report = curve.compare(self.reference(a, b), -2, [a, (a+b)/2, b])
                first, middle, last = report["points"]
                self.assertEqual(first["historical_c"], 50)
                self.assertAlmostEqual(middle["historical_c"], 25)
                self.assertAlmostEqual(middle["preview_c"], 23)
                self.assertEqual(last["historical_c"], 0)
                self.assertEqual(last["preview_c"], -2)

    def test_indistinguishable_or_reversed_points_are_rejected(self):
        for a, b in ((0, 0), (0, math.nextafter(0.01, 0)),
                     (10, 10.009999), (-5, -4.999), (1, -1)):
            with self.subTest(a=a, b=b):
                reference = self.reference(a, b)
                with self.assertRaises(ValueError):
                    curve.compare(reference, 0, [])
                with self.assertRaises(ValueError):
                    curve.render(reference)

    def test_nearest_values_outside_span_remain_missing(self):
        a, b = 10, 10.01
        samples = [math.nextafter(a, -math.inf), a, b, math.nextafter(b, math.inf)]
        for shift in (-10, 0, 10):
            with self.subTest(shift=shift):
                report = curve.compare(self.reference(a, b), shift, samples)
                self.assertEqual([p["outdoor_c"] for p in report["points"]], samples)
                self.assertEqual(
                    [(p["historical_c"], p["preview_c"]) for p in report["points"]],
                    [(None, None), (50, 50+shift), (0, shift), (None, None)],
                )
                self.assertIs(report["control_authorized"], False)
                self.assertIs(report["live_curve_verified"], False)

    def test_html_marks_both_missing_columns_and_preserves_zero(self):
        html = curve.render(self.reference(-10, 10), 2)
        for outdoor in (-12, 20):
            self.assertIn(f'<tr><th>{outdoor:.2f} °C</th><td>nicht dokumentiert</td>'
                          '<td>nicht dokumentiert</td></tr>', html)
        self.assertIn('<tr><th>10.00 °C</th><td>0.00 °C</td><td>2.00 °C</td></tr>', html)

    def test_minimum_span_has_three_distinct_axis_labels(self):
        report = curve.compare(self.reference(10, 10.01), 0, [])
        svg = ElementTree.fromstring(curve.plot(report))
        labels = [node.text for node in svg.findall('{http://www.w3.org/2000/svg}text')
                  if node.get('y') == '255']
        self.assertEqual(labels, ['10.000°', '10.005°', '10.010°'])
