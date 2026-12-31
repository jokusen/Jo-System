"""The local test entrypoint keeps fixture file modes reproducible.

These checks do not run the full suite or touch services/network.
"""
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_local_regression.sh"


class RegressionEntrypointTests(unittest.TestCase):
    def test_wrong_parent_shell_umask_is_corrected_inside_child(self):
        # The user's interactive host shell is 0002; CI already requires 0022.
        child = subprocess.run(
            ["/bin/sh", "-c", 'umask 0002; exec /bin/sh "$1" --environment',
             "--", str(SCRIPT)],
            cwd="/tmp", text=True, capture_output=True, timeout=10)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertIn("umask=0022\n", child.stdout)
        self.assertIn("python=Python ", child.stdout)
        self.assertIn("uid=", child.stdout)

    def test_unknown_argument_fails_without_starting_tests(self):
        child = subprocess.run(
            ["/bin/sh", str(SCRIPT), "--anything-else"],
            text=True, capture_output=True, timeout=10)
        self.assertEqual(child.returncode, 2)
        self.assertIn("usage:", child.stderr)
        self.assertNotIn("Ran ", child.stdout + child.stderr)

    def test_environment_preflight_is_a_read_only_operation(self):
        p = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("umask 0022", p)
        self.assertIn("exec python3 -B -m unittest discover -s tests -v", p)
        self.assertNotIn("chmod -R", p)
        self.assertNotIn("sudo ", p)
        self.assertNotIn("git push", p)


if __name__ == "__main__":
    unittest.main()
