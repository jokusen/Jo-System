import json
import subprocess
import sys
import unittest


class JoDataDemoTest(unittest.TestCase):
    def test_public_demo_from_command_line(self):
        result = subprocess.run(
            [sys.executable, "-m", "JoData.demo"],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(result.stdout), {
            "matching": ["beispiel-identisch"],
            "mismatched": ["beispiel-geaendert"],
            "missing": ["beispiel-fehlt"],
            "extra": ["beispiel-zusaetzlich"],
        })


if __name__ == "__main__":
    unittest.main()
