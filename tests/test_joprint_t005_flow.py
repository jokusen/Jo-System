# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoPrint.t005_flow import transform

BASE='''G21
G90
M83
G28
;TYPE:Custom
G1 X5 Y1 Z.3 F300
G1 X105 E12.5
;LAYER_CHANGE
; printing object boss
;TYPE:Outer wall
G1 X106 E.2
;LAYER_CHANGE
;TYPE:Skirt
G1 X107 E.2
;TYPE:Outer wall
G1 E-5.2
G1 X108 E-.8
G1 E6
G1 X109 E.2
; stop printing object boss
;TYPE:Custom
G1 X110 E.2
'''
class FlowTests(unittest.TestCase):
 def test_only_second_layer_object_deposition_scaled(self):
  out,audit=transform(BASE)
  self.assertEqual(out,BASE.replace('G1 X109 E.2','G1 X109 E0.206000'))
  self.assertEqual(audit['changed_lines'],[19])
 def test_modes_fail_closed(self):
  for bad in ['M82','G91','G90']:
   with self.subTest(bad=bad), self.assertRaises(ValueError):
    transform(BASE.replace('G1 X109 E.2',bad+'\nG1 X109 E.2'))
 def test_mixed_recovery_not_scaled(self):
  with self.assertRaises(ValueError): transform(BASE.replace('G1 E6\n',''))
 def test_missing_object_no_change_refused(self):
  with self.assertRaises(ValueError): transform(BASE.replace('; printing object boss','; absent'))
if __name__=='__main__': unittest.main()
