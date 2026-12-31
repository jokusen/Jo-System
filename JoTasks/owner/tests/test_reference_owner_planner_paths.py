"""Exercise the actual reference owner and read-only planner entrypoints."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ReferenceOwnerPlannerPaths(unittest.TestCase):
    def run_child(self, args, env):
        result = subprocess.run([sys.executable, '-B', *args], cwd=ROOT, env=env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_default_preview_selects_reference_not_legacy_queue(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, PYTHONDONTWRITEBYTECODE='1')
            env.pop('JOTASKS_DATA', None)
            self.run_child(['jotasks.py', 'init'], env)
            self.run_child(['jotasks.py', 'add', 'system'], env)
            root = Path(home)/'.local/share'
            legacy = root/'jotasks/jobs.sqlite3'
            legacy.parent.mkdir()
            shutil.copyfile(root/'jotasks-reference/jobs.sqlite3', legacy)
            with sqlite3.connect(legacy) as db:
                db.execute('UPDATE jobs SET id=999')
            before = legacy.read_bytes()
            report = json.loads(self.run_child(['planner_preview.py'], env))
            self.assertEqual([row['job_id'] for row in report['jobs']], [1])
            self.assertEqual(legacy.read_bytes(), before)

    def test_adapter_propagates_owner_selected_data_to_real_child(self):
        with tempfile.TemporaryDirectory() as home:
            data = Path(home)/'separate-owner-data'
            env = dict(os.environ, HOME=home, JOTASKS_DATA=str(data), PYTHONDONTWRITEBYTECODE='1')
            self.run_child(['jotasks.py', 'init'], env)
            self.run_child(['jotasks.py', 'add', 'system'], env)
            before = (data/'jobs.sqlite3').read_bytes()
            script = ('import json; from pathlib import Path; import jocontrol_planner as p; '
                      'print(json.dumps(p.planner_snapshot(Path("planner_preview.py"))))')
            report = json.loads(self.run_child(['-c', script], env))
            self.assertEqual([row['job_id'] for row in report['jobs']], [1])
            self.assertEqual((data/'jobs.sqlite3').read_bytes(), before)
