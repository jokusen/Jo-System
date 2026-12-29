import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import cv2
import numpy as np
from JoLight import jocam_evaluation as e
from JoLight.jocam_pairing import summarize_evaluation
from JoLight.jocam_protocol import JoCamError
from JoLight.jocam_serial import SSCMASerialTransport, StockKiCamTransport
from JoLight.kicam_transport import UnifiedFrame
from JoCam.calibration.checker import analyze
from test_jolight_jocam_serial import Serial, event


class Source:
    def __init__(self, identity, role, clock, jpeg):
        self.expected_device_id=identity
        self.role=role
        self.clock=clock
        self.jpeg=jpeg
        self.fail=False
        self.bad_identity=False
        self.overlap=False
    def identify(self):
        return {'device_id':self.expected_device_id,'role':self.role,'transport':'serial'}
    def inference(self):
        self.clock['order'].append(self.role)
        if self.fail:
            raise JoCamError('private error must not leak')
        self.clock['t']+=2_000_000
        s=self.clock['t']
        if self.overlap: s=1
        return UnifiedFrame('wrong' if self.bad_identity else self.expected_device_id,self.role,
             '2026-01-01T00:00:00Z',s,s+1_000_000,self.jpeg,width=240,height=300)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'new'
        clock={'t':0,'order':[]}
        self.clock=clock
        image=np.full((300,240),255,np.uint8)
        for row in range(10):
            for col in range(7):
                if (row+col)%2==0:
                    image[40+row*20:40+(row+1)*20,40+col*20:40+(col+1)*20]=0
        self.left=Source('test-left','kicam_left',clock,cv2.imencode('.jpg',image)[1].tobytes())
        self.right=Source('test-right','kicam_right',clock,cv2.imencode('.jpg',np.roll(image,5,axis=1))[1].tobytes())

    def test_complete_report_uses_original_schema_and_saved_checker(self):
        out=e.write_evaluation_report(self.root,self.left,self.right,pairs=2)
        report=json.loads(out.read_text())
        self.assertEqual(out.name,'jocam-report.json')
        self.assertEqual(self.clock['order'],['kicam_left','kicam_right','kicam_right','kicam_left'])
        self.assertEqual(summarize_evaluation(report)['successful_pairs'],2)
        self.assertFalse(report['timing']['hardware_synchronized'])
        for pair in report['pairs']:
            for frame in pair['frames']:
                self.assertEqual(hashlib.sha256((self.root/frame['file']).read_bytes()).hexdigest(), frame['sha256'])
        check=analyze(out,left_id='test-left',right_id='test-right',square_mm=25,min_pairs=12)
        self.assertEqual(check['accepted_pairs'],1)
        self.assertEqual(check['status'],'NOT_READY_INSUFFICIENT_DETECTED_PAIRS')

    def test_existing_directory_refused_before_capture(self):
        self.root.mkdir()
        (self.root/'keep').write_text('keep')
        with self.assertRaises(FileExistsError):
            e.write_evaluation_report(self.root,self.left,self.right,pairs=2)
        self.assertEqual(self.clock['order'],[])
        self.assertEqual((self.root/'keep').read_text(),'keep')

    def test_failed_second_camera_preserves_partial_not_complete(self):
        self.right.fail=True
        out=e.write_evaluation_report(self.root,self.left,self.right,pairs=2)
        report=json.loads(out.read_text())
        self.assertEqual(out.name,'jocam-partial.json')
        self.assertEqual(report['schema'],'jocam-stock-incomplete-v1')
        self.assertEqual(report['completed_pairs'],0)
        self.assertEqual(report['interrupted_pair']['role'],'kicam_right')
        self.assertEqual(len(report['interrupted_pair']['frames']),1)
        self.assertFalse((self.root/'jocam-report.json').exists())
        self.assertNotIn('private error',out.read_text())
        self.assertEqual(self.clock['order'],['kicam_left','kicam_right'])

    def test_wrong_identity_blocks_next_capture(self):
        self.left.bad_identity=True
        out=e.write_evaluation_report(self.root,self.left,self.right,pairs=2)
        self.assertEqual(out.name,'jocam-partial.json')
        self.assertEqual(self.clock['order'],['kicam_left'])
        self.assertFalse(list(self.root.glob('*.jpg')))

    def test_overlap_not_accepted(self):
        self.right.overlap=True
        out=e.write_evaluation_report(self.root,self.left,self.right,pairs=2)
        self.assertEqual(out.name,'jocam-partial.json')
        self.assertEqual(len(list(self.root.glob('*.jpg'))),1)

    def test_distinct_id_and_bounded_pairs_before_io(self):
        for count in (0,251,True):
            with self.assertRaises(ValueError):
                e.write_evaluation_report(self.root,self.left,self.right,pairs=count)
        self.right.expected_device_id=self.left.expected_device_id
        with self.assertRaises(ValueError):
            e.write_evaluation_report(self.root,self.left,self.right,pairs=1)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.clock['order'],[])

    def test_actual_stock_adapter_with_simulated_serial_reply(self):
        adapters=[]
        for identity,role,port,jpeg in [('test-left','kicam_left','COM99',self.left.jpeg),
                                      ('test-right','kicam_right','COM98',self.right.jpeg)]:
            wire=Serial()
            wire.responses={'AT+ID?':[event('ID?',identity)],
                'AT+INVOKE=1,0,0':[event('INVOKE',{'image':base64.b64encode(jpeg).decode(),
                                                   'resolution':[240,300],'boxes':[]},kind=1)]}
            transport=SSCMASerialTransport(port,serial_factory=lambda **kw:wire,ready_timeout=0)
            self.addCleanup(transport.close)
            adapters.append((StockKiCamTransport(transport,identity,role),wire))
        out=e.write_evaluation_report(self.root,adapters[0][0],adapters[1][0],pairs=1)
        self.assertEqual(out.name,'jocam-report.json')
        for _,wire in adapters:
            self.assertEqual(wire.commands,['AT+ID?','AT+ID?','AT+INVOKE=1,0,0','AT+ID?'])

    def test_cli_no_capture_without_explicit_opt_in(self):
        with patch.object(e,'SSCMASerialTransport',side_effect=AssertionError('opened')):
            self.assertEqual(e.main(['--left-port','COM99','--right-port','COM98',
                                     '--left-id','left','--right-id','right','--output',str(self.root)]),2)
        self.assertFalse(self.root.exists())

    def test_cli_executes_selected_pair_and_closes(self):
        adapters=[]
        for identity,jpeg in [('left',self.left.jpeg),('right',self.right.jpeg)]:
            wire=Serial()
            wire.responses={'AT+ID?':[event('ID?',identity)],
                'AT+INVOKE=1,0,0':[event('INVOKE',{'image':base64.b64encode(jpeg).decode(),
                                                   'resolution':[240,300],'boxes':[]},kind=1)]}
            adapters.append(wire)
        opened=[]
        def local_serial(port):
            wire=adapters[len(opened)]
            opened.append(port)
            return SSCMASerialTransport(port,serial_factory=lambda **kw:wire,ready_timeout=0)
        with patch.object(e,'SSCMASerialTransport',side_effect=local_serial):
            rc=e.main(['--capture','--left-port','COM99','--right-port','COM98',
                       '--left-id','left','--right-id','right','--pairs','1','--output',str(self.root)])
        self.assertEqual(rc,0)
        self.assertEqual(opened,['COM99','COM98'])
        self.assertTrue(all(w.closed for w in adapters))
        self.assertEqual(summarize_evaluation(json.loads((self.root/'jocam-report.json').read_text()))['successful_pairs'],1)

    def test_same_port_rejected_before_io(self):
        with patch.object(e,'SSCMASerialTransport',side_effect=AssertionError('opened')):
            self.assertEqual(e.main(['--capture','--left-port','COM99','--right-port','COM99',
                                     '--left-id','left','--right-id','right','--output',str(self.root)]),2)

    def test_partial_report_keeps_completed_pair_and_does_not_claim_more(self):
        old=self.right.inference
        def second_call():
            if self.clock['order'].count('kicam_right') >= 1:
                return self.right_failure()
            return old()
        def failed():
            self.clock['order'].append('kicam_right')
            raise JoCamError('private failure')
        self.right_failure=failed
        self.right.inference=second_call
        out=e.write_evaluation_report(self.root,self.left,self.right,pairs=3)
        report=json.loads(out.read_text())
        self.assertEqual(report['completed_pairs'],1)
        self.assertEqual(report['requested_pairs'],3)
        self.assertEqual(len(report['pairs']),1)
        self.assertEqual(len(list(self.root.glob('*.jpg'))),2)
        self.assertEqual(self.clock['order'],['kicam_left','kicam_right','kicam_right'])
        with self.assertRaises(ValueError):
            summarize_evaluation(report)
