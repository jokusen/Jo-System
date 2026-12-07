# SPDX-License-Identifier: MIT
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest

from JoMeasure.summary import summarize


class JoMeasureTest(unittest.TestCase):
    def csv(self, body):
        return io.StringIO("second,channel,value,unit\n" + body)

    def test_summary_separates_units_and_channels(self):
        results = summarize(self.csv("0,A,1,V\n0,B,20,degC\n2,A,5,V\n"))
        self.assertEqual(results["A"], {
            "unit": "V", "count": 2, "min": 1.0, "max": 5.0,
            "mean": 3.0, "start_second": 0.0, "end_second": 2.0,
        })
        self.assertEqual(results["B"]["mean"], 20.0)

    def test_bad_rows_are_rejected(self):
        for body in ("0,A,nan,V\n", "inf,A,1,V\n", "0,A,1,V\n0,A,2,V\n",
                     "0,A,1,V\n1,A,2,mV\n", "0,A,1\n", "0,,3,V\n"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                summarize(self.csv(body))

    def test_header_and_content_are_required(self):
        with self.assertRaises(ValueError):
            summarize(io.StringIO("t,v\n0,1\n"))
        with self.assertRaises(ValueError):
            summarize(self.csv(""))

    def test_public_demo_from_command_line(self):
        root = Path(__file__).resolve().parents[1]
        run = subprocess.run([sys.executable, "-B", "-m", "JoMeasure.summary"],
                             cwd=root, capture_output=True, text=True, timeout=5, check=True)
        self.assertEqual(json.loads(run.stdout)["demo_b"]["mean"], 19.0)
