import select,subprocess,sys,time,unittest
from ops.local_ai.bounded_capture import capture
class CaptureTests(unittest.TestCase):
 def run_case(self,script,**limits):
  p=subprocess.Popen([sys.executable,'-I','-c',script],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  def stop():
   if p.poll() is None:p.kill()
  try:return capture(p,stop=stop,observe=lambda:None,**limits)
  finally:
   stop();p.wait(timeout=3)
 def test_success_retains_exact_streams(self):
  r=self.run_case('import sys;print("valid");sys.stderr.write("diagnostic")',wall_seconds=3)
  self.assertEqual(r['reason'],'COMPLETED');self.assertEqual(r['stdout'],b'valid\n');self.assertEqual(r['stderr'],b'diagnostic')
 def test_stdout_overflow_is_stopped_and_capped(self):
  r=self.run_case('import sys,time;sys.stdout.write("x"*30000);sys.stdout.flush();time.sleep(10)',wall_seconds=3,stdout_limit=8192)
  self.assertEqual(r['reason'],'OUTPUT_LIMIT');self.assertEqual(len(r['stdout']),8192)
 def test_stderr_overflow_is_stopped_and_capped(self):
  r=self.run_case('import sys,time;sys.stderr.write("x"*90000);sys.stderr.flush();time.sleep(10)',wall_seconds=3,stderr_limit=65536)
  self.assertEqual(r['reason'],'OUTPUT_LIMIT');self.assertEqual(len(r['stderr']),65536)
 def test_timeout_preserves_partial_evidence(self):
  # Separate interpreter startup from the deadline under the shared CPU cap.
  p=subprocess.Popen([sys.executable,'-I','-c','import sys,time;print("partial",flush=True);print("ready",file=sys.stderr,flush=True);time.sleep(10)'],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  try:
   self.assertTrue(select.select([p.stderr],[],[],5)[0],'fixture startup timed out')
   self.assertEqual(p.stderr.readline(),b'ready\n')
   r=capture(p,stop=p.kill,observe=lambda:None,wall_seconds=0.2)
   self.assertEqual(r['reason'],'TIMED_OUT');self.assertEqual(r['stdout'],b'partial\n')
  finally:
   if p.poll() is None:p.kill()
   p.wait(timeout=3)
 def test_observer_failure_stops_without_losing_result(self):
  p=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(10)'],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  def observe():raise RuntimeError('private text must not be retained')
  r=capture(p,stop=p.kill,observe=observe,wall_seconds=3)
  self.assertEqual(r['reason'],'OBSERVATION_FAILED');self.assertNotIn('private',str(r))
