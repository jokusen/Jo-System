import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoLight.runtime_diagnostics import analyze_runtime_text
try:
    from JoLight.runtime_capture import capture_runtime_stderr
except ImportError:
    capture_runtime_stderr = None


class RuntimeCaptureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root / "stderr.log"

    def capture(self, code, **options):
        self.assertIsNotNone(capture_runtime_stderr,"capture implementation missing")
        return capture_runtime_stderr([sys.executable,"-c",code], self.log, **options)

    def test_native_descriptor_bytes_tee_and_analyze(self):
        sink = io.BytesIO()
        data = b"Corrupt JPEG data: 17 extraneous bytes\n"
        r = self.capture("import os; os.write(2,"+repr(data)+")", console=sink)
        self.assertEqual(self.log.read_bytes(),data)
        self.assertEqual(sink.getvalue(),data)
        self.assertEqual(r.returncode,0)
        self.assertEqual(r.captured_bytes,len(data))
        self.assertEqual(analyze_runtime_text(self.log.read_text())["native_jpeg_warnings"],1)

    def test_cap_does_not_drop_console_bytes_or_hang(self):
        sink = io.BytesIO()
        r = self.capture("import sys; sys.stderr.buffer.write(b'x'*100000)",console=sink,max_bytes=19)
        self.assertEqual(self.log.read_bytes(),b"x"*19)
        self.assertEqual(sink.getvalue(),b"x"*100000)
        self.assertEqual(r.observed_bytes,100000)
        self.assertTrue(r.truncated)

    def test_existing_log_refused_before_process_launch(self):
        self.log.write_bytes(b"old")
        marker=self.root/"marker"
        with self.assertRaises(FileExistsError):
            self.capture("from pathlib import Path; Path("+repr(str(marker))+").touch()",console=io.BytesIO())
        self.assertFalse(marker.exists())
        self.assertEqual(self.log.read_bytes(),b"old")

    def test_nonzero_child_exit_preserved(self):
        result = self.capture("import sys; sys.stderr.write('error'); sys.exit(7)",console=io.BytesIO())
        self.assertEqual(result.returncode,7)
        self.assertEqual(self.log.read_bytes(),b"error")

    def test_console_partial_writes_are_completed(self):
        class Partial(io.BytesIO):
            def write(self, data):
                return super().write(data[:2])
        sink=Partial()
        r=self.capture("import os; os.write(2,b'abcdef')",console=sink)
        self.assertEqual(sink.getvalue(),b"abcdef")
        self.assertFalse(r.console_write_failed)

    def test_console_failure_still_drains_child(self):
        class Broken(io.BytesIO):
            def write(self,data):
                raise BrokenPipeError()
        r=self.capture("import sys; sys.stderr.buffer.write(b'x'*100000)",console=Broken(),max_bytes=100)
        self.assertEqual(r.returncode,0)
        self.assertTrue(r.console_write_failed)
        self.assertEqual(self.log.read_bytes(),b"x"*100)

    def test_invalid_budget_refused_before_file(self):
        for budget in (True,0,2*1024*1024+1):
            with self.assertRaises(ValueError):
                self.capture("pass",console=io.BytesIO(),max_bytes=budget)
        self.assertFalse(self.log.exists())

    def test_silent_command_writes_empty_log(self):
        r=self.capture("pass",console=io.BytesIO())
        self.assertEqual(r.observed_bytes,0)
        self.assertEqual(r.captured_bytes,0)
        self.assertFalse(r.truncated)

    def test_failed_spawn_keeps_log_private_and_empty(self):
        self.assertIsNotNone(capture_runtime_stderr)
        with self.assertRaises(FileNotFoundError):
            capture_runtime_stderr([str(self.root/"missing-command")],self.log,console=io.BytesIO())
        self.assertEqual(self.log.read_bytes(),b"")
        if os.name!="nt":
            self.assertEqual(self.log.stat().st_mode & 0o777,0o600)

    def test_cli_closed_stderr_retains_child_status(self):
        for status,expected in ((0,2),(7,7)):
            with self.subTest(status=status):
                log=self.root/f"closed-{status}.log"
                with subprocess.Popen([sys.executable,"-B","-m","JoLight.runtime_capture",
                        str(log),"--",sys.executable,"-c",
                        f"import os,sys; os.write(2,b'error'); sys.exit({status})"],
                        stderr=subprocess.PIPE,stdout=subprocess.DEVNULL) as proc:
                    proc.stderr.close()
                    self.assertEqual(proc.wait(timeout=10),expected)
                self.assertEqual(log.read_bytes(),b"error")

    def test_cli_child_exit_and_original_analyzer(self):
        p=subprocess.run([sys.executable,"-B","-m","JoLight.runtime_capture",str(self.log),"--",
                          sys.executable,"-c","import sys; sys.stderr.write('Corrupt JPEG data: 2 extraneous bytes\\n'); sys.exit(3)"],
                         capture_output=True,timeout=10)
        self.assertEqual(p.returncode,3)
        self.assertIn(b"Corrupt JPEG",p.stderr)
        self.assertEqual(analyze_runtime_text(self.log.read_text())["native_jpeg_extraneous_bytes_total"],2)

if __name__=="__main__":
    unittest.main()
