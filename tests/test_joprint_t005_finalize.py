# SPDX-License-Identifier: EUPL-1.2
"""Synthetic portable adaptations of original T005 finalizer/firmware tests."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoPrint.check_t005_gcode import check_text
from JoPrint.finalize_t005 import compare_effective_pair, main, validate_effective
from JoPrint.t005_flow import transform
from test_joprint_t005_gate import VALID

# Historical numerical assumptions, not a reading from or profile of a printer.
def synthetic_snapshot():
    return {
        'evidence_type': 'manual_user_confirmed_snapshot',
        'commands': {'M203': {'X':500,'Y':500,'Z':6,'E':60},
                     'M201': {'X':3000,'Y':2000,'Z':60,'E':10000},
                     'M220': {'feedrate_percent':100},
                     'M221': {'flow_percent':100}, 'M200': {'S':0}},
        'policy': {'conservative_print_volume_mm': {'X':210,'Y':210,'Z':205}}
    }

def settings(variant='aligned'):
    data = {'layer_height':'0.2','initial_layer_print_height':'0.24',
            'nozzle_diameter':'0.4','nozzle_temperature':'235',
            'nozzle_temperature_initial_layer':'235','hot_plate_temp':'75',
            'hot_plate_temp_initial_layer':'80','retraction_length':'6',
            'filament_flow_ratio':'1','print_flow_ratio':'1','first_layer_flow_ratio':'1',
            'seam_position':'aligned','seam_slope_type':'none' if variant=='aligned' else 'external',
            'travel_speed_z':'6','emit_machine_limits_to_gcode':'0',
            'filament_max_volumetric_speed':'4.85','travel_speed':'6',
            'default_acceleration':'60','initial_layer_acceleration':'60','outer_wall_acceleration':'60',
            'printable_height':'205','printable_area':['0x0','210x0','210x210','0x210']}
    for prefix, vals in [('machine_max_speed_',{'x':500,'y':500,'z':6,'e':60}),
                         ('machine_max_acceleration_',{'x':3000,'y':2000,'z':60,'e':10000})]:
        for axis, val in vals.items():
            data[prefix+axis]=[str(val),str(val)]
    return data

def synthetic_program():
    t = VALID.replace(';LAYER_CHANGE\n; printing', ';LAYER_CHANGE\n;Z:0.24\n; printing')
    t = t.replace(';LAYER_CHANGE\nM140', ';LAYER_CHANGE\n;Z:0.44\nM140')
    more = []
    for i in range(2, 45):
        z=f'{.24+i*.2:.2f}'
        x=110 if i%2==0 else 100
        more.extend([';LAYER_CHANGE', f';Z:{z}', f'G1 Z{z} F360',
                     ';TYPE:Inner wall', f'G1 X{x} E.3 F1200'])
    return t.replace('; stop printing object', '\n'.join(more)+'\n; stop printing object').replace('G1 Z9.44 F360','G1 Z18.04 F360')

class FinalizerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.run=self.root/'run'
        self.dest=self.root/'new'
        self.snapshot=self.root/'snapshot.json'
        self.snapshot.write_text(json.dumps(synthetic_snapshot()), encoding='utf-8')
        for variant in ('aligned','scarf'):
            v=self.run/variant
            (v/'output').mkdir(parents=True)
            raw=synthetic_program()
            self.assertTrue(check_text(raw)['passed'], check_text(raw)['errors'])
            (v/'output'/'synthetic.gcode.disabled').write_bytes(raw.encode())
            (v/'effective-settings.json').write_text(json.dumps(settings(variant)), encoding='utf-8')
            (v/'output'/'result.json').write_text(json.dumps({'return_code':0,'strict_mode':True,'warnings':[],'sliced_plates':[{}]}), encoding='utf-8')
            (v/'exit-code.txt').write_text('0', encoding='utf-8')

    def test_complete_comparison_and_exact_hashes(self):
        before={p:p.read_bytes() for p in self.run.rglob('*') if p.is_file()}
        summary=main(self.run,self.snapshot,self.dest)
        self.assertEqual(summary['status'],'NOT_PRINT_RELEASED')
        self.assertFalse(summary['physical_print_validation'])
        self.assertTrue(summary['native_first_layer_commands_identical_excluding_M73'])
        manifest=json.loads((self.dest/'sha256.json').read_text())
        self.assertEqual(set(manifest),{p.name for p in self.dest.iterdir()}-{'sha256.json'})
        for name,digest in manifest.items():
            self.assertEqual(hashlib.sha256((self.dest/name).read_bytes()).hexdigest(),digest)
        for variant in ('aligned','scarf'):
            native=summary['variants'][variant]['native']
            candidate=summary['variants'][variant]['candidate']
            expected,audit=transform(synthetic_program())
            self.assertEqual((self.dest/native).read_bytes(),synthetic_program().encode())
            self.assertEqual((self.dest/candidate).read_bytes(),expected.encode())
            self.assertEqual(audit['changed_count'],44)
        self.assertEqual(before,{p:p.read_bytes() for p in self.run.rglob('*') if p.is_file()})

    def test_output_must_be_new(self):
        self.dest.mkdir()
        (self.dest/'keep').write_text('keep')
        with self.assertRaises(FileExistsError): main(self.run,self.snapshot,self.dest)
        self.assertEqual(list(self.dest.iterdir()),[self.dest/'keep'])

    def test_first_layer_mismatch_refused_without_output(self):
        p=self.run/'scarf/output/synthetic.gcode.disabled'
        p.write_text(synthetic_program().replace('G1 X110 E.3 F1200','G1 X110 E.31 F1200',1))
        with self.assertRaisesRegex(ValueError,'first-layer'): main(self.run,self.snapshot,self.dest)
        self.assertFalse(self.dest.exists())

    def test_non_strict_and_missing_plate_refused(self):
        p=self.run/'scarf/output/result.json'
        for change in ({'strict_mode':1},{'sliced_plates':[]},{'return_code':False},{'warnings':None}):
            with self.subTest(change=change):
                p.write_text(json.dumps({'return_code':0,'strict_mode':True,'warnings':[],'sliced_plates':[{}],**change}))
                with self.assertRaises(ValueError): main(self.run,self.snapshot,self.dest)
                self.assertFalse(self.dest.exists())

    def test_wrong_layer_marker_refused(self):
        p=self.run/'scarf/output/synthetic.gcode.disabled'
        p.write_text(synthetic_program().replace(';Z:0.44',';Z:0.45'))
        with self.assertRaisesRegex(ValueError,'marker'): main(self.run,self.snapshot,self.dest)
        self.assertFalse(self.dest.exists())

    def test_duplicate_json_key_refused(self):
        p=self.run/'scarf/output/result.json'
        p.write_text('{"return_code":1,"return_code":0}')
        with self.assertRaisesRegex(ValueError,'duplicate'): main(self.run,self.snapshot,self.dest)
        self.assertFalse(self.dest.exists())

    def test_cli_executes_real_offline_pair(self):
        p=Path(__file__).resolve().parents[1]/'JoPrint/finalize_t005.py'
        proc=subprocess.run([sys.executable,str(p),str(self.run),'--snapshot',str(self.snapshot),'--output',str(self.dest)],capture_output=True,text=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertEqual(json.loads(proc.stdout)['status'],'NOT_PRINT_RELEASED')

    def test_crlf_and_unicode_comment_remain_byte_identical(self):
        for variant in ('aligned','scarf'):
            p=self.run/variant/'output/synthetic.gcode.disabled'
            p.write_bytes(synthetic_program().replace('G1 X100 E.3 F1200','G1 X100 E.3 F1200 ; comment\u2028text',1).replace('\n','\r\n').encode())
        s=main(self.run,self.snapshot,self.dest)
        out=(self.dest/s['variants']['aligned']['candidate']).read_bytes()
        self.assertIn(b' ; comment\xe2\x80\xa8text\r\n',out)
        self.assertEqual(out.count(b'\n'),out.count(b'\r\n'))

    def test_hotend_temperature_and_both_machine_limit_modes_checked(self):
        data=settings()
        data['nozzle_temperature']=['235','300']
        with self.assertRaises(ValueError): validate_effective(data,'aligned',synthetic_snapshot())
        for prefix, axes in [('machine_max_speed_','xyze'),('machine_max_acceleration_','xyze')]:
            for axis in axes:
                for index in (0,1):
                    data=settings()
                    data[prefix+axis][index]='999'
                    with self.assertRaises(ValueError): validate_effective(data,'aligned',synthetic_snapshot())

    def test_valid_and_extra_effective_difference(self):
        a,b=settings(),settings('scarf')
        validate_effective(a,'aligned',synthetic_snapshot())
        self.assertEqual(compare_effective_pair([a,b]),{'seam_slope_type':['none','external']})
        b['outer_wall_speed']='29'
        with self.assertRaises(ValueError): compare_effective_pair([a,b])

    def test_optimized_python_still_refuses_wrong_temperature(self):
        code='from JoPrint.finalize_t005 import validate_effective; validate_effective('+repr(dict(settings(),nozzle_temperature='300'))+',"aligned",'+repr(synthetic_snapshot())+')'
        p=subprocess.run([sys.executable,'-O','-c',code],capture_output=True,text=True)
        self.assertNotEqual(p.returncode,0)
        self.assertIn('nozzle_temperature',p.stderr)

if __name__ == '__main__':
    unittest.main()
