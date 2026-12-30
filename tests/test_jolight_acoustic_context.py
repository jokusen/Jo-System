import unittest
import numpy as np
from JoLight.music_research.acoustic_context.motif_context import MotifContext
from JoLight.music_research.acoustic_context.musical_context import AcousticContext
class Tests(unittest.TestCase):
 def test_invalid_input_resets(self):
  c=AcousticContext(16000)
  for i in range(30):c.update(np.ones(320)*.1,(i+1)*.02)
  self.assertTrue(c.prototypes)
  self.assertEqual(c.update(np.array([float("nan")]),.61),[])
  self.assertFalse(c.prototypes)
 def test_timing_gap_resets(self):
  c=MotifContext(16000)
  for i in range(30):c.update(np.ones(320)*.1,(i+1)*.02)
  c.update(np.ones(320)*.1,2.)
  self.assertEqual(c.count,320);self.assertFalse(c.history)
 def test_absolute_motif_clock_after_restart(self):
  sr=16000;t=np.arange(sr*24)/sr
  y=np.sin(2*np.pi*np.repeat([261.626,329.628,391.995,440.]*6,sr)*t)*.1
  c=MotifContext(sr);ev=[]
  for i in range(0,len(y),320):ev.extend(c.update(y[i:i+320],50+(i+320)/sr))
  self.assertTrue(ev)
  self.assertTrue(all(50<=e.reference_start<e.time<=74 and e.time-e.reference_start>=8 for e in ev))
 def test_no_future_dependence(self):
  sr=16000;t=np.arange(sr*24)/sr
  y=np.sin(2*np.pi*np.repeat([261.626,329.628,391.995,440.]*6,sr)*t)*.1
  def run(x):
   c=MotifContext(sr);return [e for i in range(0,len(x),320) for e in c.update(x[i:i+320],(i+320)/sr)]
  self.assertEqual(run(y[:sr*16]),[e for e in run(y) if e.time<=16])
if __name__=="__main__":unittest.main(verbosity=2)
