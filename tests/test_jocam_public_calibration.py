import json
import tempfile
import unittest
from pathlib import Path
from JoCam.calibration import checker as c
import numpy as np
import cv2


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.report = self.root / 'report.json'
        image = np.full((300, 240), 255, np.uint8)
        for row in range(10):
            for col in range(7):
                if (row+col)%2==0:
                    image[40+row*20:40+(row+1)*20,40+col*20:40+(col+1)*20] = 0
        for name, shift in [('left.jpg',0),('right.jpg',5)]:
            self.assertTrue(cv2.imwrite(str(self.root/name), np.roll(image, shift, axis=1)))
        self.pair = {'pair_success': True, 'frames':[
            {'role':'kicam_left','device_id':'test-left','file':'left.jpg'},
            {'role':'kicam_right','device_id':'test-right','file':'right.jpg'}]}

    def pairs(self, *pairs):
        self.report.write_text(json.dumps({'schema':'jocam-stock-evaluation-v2','pairs':pairs}))
        return list(c._load_pairs(self.report,'test-left','test-right'))

    def test_selfcheck(self):
        self.assertEqual(c._self_test()['detected_corners'], 54)

    def test_valid_real_jpeg_pair(self):
        rows = self.pairs(self.pair)
        self.assertIsNone(rows[0][3])
        self.assertTrue(c._find_board(rows[0][1])[0])

    def capture_pair(self):
        import hashlib
        frames = []
        for frame in self.pair['frames']:
            payload = (self.root/frame['file']).read_bytes()
            frames.append(dict(frame, sha256=hashlib.sha256(payload).hexdigest(),
                               width=240, height=300))
        return dict(self.pair, frames=frames)

    def test_supplied_capture_metadata_must_match_jpeg(self):
        self.assertIsNone(self.pairs(self.capture_pair())[0][3])
        for role in (0, 1):
            for field, value in (('sha256','0'*64), ('sha256',None),
                                 ('width',241), ('height',301), ('width',240.0),
                                 ('height',True)):
                with self.subTest(role=role, field=field, value=value):
                    pair = self.capture_pair()
                    pair['frames'][role][field] = value
                    self.assertEqual(self.pairs(pair)[0][3], 'capture_metadata_mismatch')

    def test_valid_but_replaced_jpeg_cannot_count_as_captured_pair(self):
        pair = self.capture_pair()
        path = self.root/'left.jpg'
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        self.assertTrue(cv2.imwrite(str(path), np.roll(image, 10, axis=1)))
        self.assertTrue(c._find_board(cv2.imread(str(path), cv2.IMREAD_GRAYSCALE))[0])
        self.pairs(pair)
        result = c.analyze(self.report, left_id='test-left', right_id='test-right',
                           square_mm=25, min_pairs=12)
        self.assertEqual(result['accepted_pairs'], 0)
        self.assertEqual(result['pair_quality'][0]['reason'], 'capture_metadata_mismatch')
        self.assertFalse(result['runtime_calibration_activated'])

    def variant_pair(self, name, shifts, brightness):
        frames = []
        for frame, shift in zip(self.pair['frames'], shifts):
            image = cv2.imread(str(self.root/frame['file']), cv2.IMREAD_GRAYSCALE)
            image = np.roll(image, shift, axis=1)
            image = np.round(image.astype(np.float32)*0.8 + brightness).astype(np.uint8)
            filename = name + '-' + frame['file']
            self.assertTrue(cv2.imwrite(str(self.root/filename), image))
            # The geometry is still detectable, and decoded bytes are distinct.
            decoded = cv2.imread(str(self.root/filename), cv2.IMREAD_GRAYSCALE)
            self.assertTrue(c._find_board(decoded)[0])
            self.assertFalse(np.array_equal(decoded, cv2.imread(
                str(self.root/frame['file']), cv2.IMREAD_GRAYSCALE)))
            frames.append(dict(frame, file=filename))
        return dict(self.pair, frames=frames)

    def test_reencoded_pose_is_not_new_calibration_evidence(self):
        repeat = self.variant_pair('repeat', (0, 0), 20)
        stale_left = self.variant_pair('stale-left', (0, 8), 30)
        stale_right = self.variant_pair('stale-right', (8, 0), 40)
        moved = self.variant_pair('moved', (8, 8), 10)
        older_pose = self.variant_pair('older', (0, 0), 15)
        self.pairs(self.pair, repeat, stale_left, stale_right, moved, older_pose)
        result = c.analyze(self.report, left_id='test-left', right_id='test-right',
                           square_mm=25, min_pairs=12)
        self.assertEqual(result['accepted_pairs'], 2)
        for row, roles in zip(result['pair_quality'][1:4],
                              [['kicam_left', 'kicam_right'], ['kicam_left'], ['kicam_right']]):
            self.assertEqual(row['result'], 'REJECTED')
            self.assertEqual(row['reason'], 'repeated_checkerboard_pose')
            self.assertEqual(row['repeated_pose_roles'], roles)
        self.assertEqual(result['pair_quality'][4]['result'], 'ACCEPTED_FOR_PROVISIONAL_FIT')
        self.assertEqual(result['pair_quality'][5]['reason'], 'repeated_checkerboard_pose')
        self.assertFalse(result['runtime_calibration_activated'])

    def test_duplicate_geometry_is_independent_of_corner_enumeration(self):
        image = cv2.imread(str(self.root/'left.jpg'), cv2.IMREAD_GRAYSCALE)
        ok, corners, _ = c._find_board(image)
        self.assertTrue(ok)
        self.assertTrue(c._same_board_pose(corners[::-1], corners))
        self.assertTrue(c._same_board_pose(corners + np.float32([0.5, 0]), corners))
        self.assertFalse(c._same_board_pose(corners + np.float32([2, 0]), corners))

    def test_repeated_pair_rejected(self):
        rows = self.pairs(self.pair,self.pair)
        self.assertIsNone(rows[0][3])
        self.assertIsNotNone(rows[1][3])

    def test_repeated_role_rejected(self):
        altered=dict(self.pair,frames=self.pair['frames']+[self.pair['frames'][0]])
        self.assertIsNotNone(self.pairs(altered)[0][3])

    def test_same_camera_identity_rejected(self):
        self.pairs(self.pair)
        with self.assertRaises(ValueError):
            c.analyze(self.report,left_id='same',right_id='same',square_mm=25,min_pairs=12)

    def test_same_image_cannot_be_both_inputs(self):
        bad=dict(self.pair,frames=[self.pair['frames'][0],dict(self.pair['frames'][1],file='left.jpg')])
        self.assertIsNotNone(self.pairs(bad)[0][3])

    def test_invalid_frame_container_rejected(self):
        self.assertIsNotNone(self.pairs(dict(self.pair,frames=None))[0][3])

    def test_non_jpeg_rejected(self):
        cv2.imwrite(str(self.root/'left.png'),np.zeros((128,128),np.uint8))
        bad=dict(self.pair,frames=[dict(self.pair['frames'][0],file='left.png'),self.pair['frames'][1]])
        self.assertIsNotNone(self.pairs(bad)[0][3])

    def test_decoded_duplicate_under_other_filename_rejected(self):
        (self.root/'renamed.jpg').write_bytes((self.root/'left.jpg').read_bytes())
        altered=dict(self.pair,frames=[dict(self.pair['frames'][0],file='renamed.jpg'),self.pair['frames'][1]])
        rows=self.pairs(self.pair,altered)
        self.assertIsNotNone(rows[1][3])

    def test_no_physical_calibration_claim_from_one_pair(self):
        self.pairs(self.pair)
        result=c.analyze(self.report,left_id='test-left',right_id='test-right',square_mm=25,min_pairs=12)
        self.assertEqual(result['accepted_pairs'],1)
        self.assertEqual(result['status'],'NOT_READY_INSUFFICIENT_DETECTED_PAIRS')
        self.assertFalse(result['runtime_calibration_activated'])
        self.assertFalse(result['hardware_sync_proven'])

    def test_invalid_numeric_parameters_rejected(self):
        self.pairs(self.pair)
        for size,minimum in [(float('nan'),12),(0,12),(25,1),(25,True),(True,12)]:
            with self.subTest(size=size,minimum=minimum),self.assertRaises(ValueError):
                c.analyze(self.report,left_id='test-left',right_id='test-right',square_mm=size,min_pairs=minimum)

    def test_cli_output_never_overwrites_dangling_symlink(self):
        target=self.root/'missing.json'
        output=self.root/'out.json'
        output.symlink_to(target)
        with self.assertRaises(SystemExit) as failure:
            c.main(['--self-test','--output',str(output)])
        self.assertEqual(failure.exception.code,2)
        self.assertFalse(target.exists())

    def test_published_source_manifest_and_cad_evidence(self):
        import hashlib
        root=Path(__file__).resolve().parents[1]/'JoCam'
        source=json.loads((root/'SOURCE_MANIFEST.json').read_text())
        self.assertEqual(len(source['sources']),10)
        self.assertFalse(source['third_party_shell_included'])
        for record in source['sources']+[source['target']]:
            self.assertEqual(hashlib.sha256((root/record['path']).read_bytes()).hexdigest(),record['sha256'])
        rows=json.loads((root/'CAD_VERIFICATION.json').read_text())['parts']
        self.assertEqual(len(rows),36)
        self.assertEqual({r['version'] for r in rows},{f'v0.{n}' for n in range(1,10)})
        self.assertTrue(all(r['closed'] and r['winding_consistent'] and r['bodies']==1 and r['volume_mm3']>0 and r['within_comparison_tolerance'] and not r['openscad_warning'] for r in rows))
        self.assertFalse(list((root/'cad').rglob('*.stl')))

    def test_synthetic_stereo_projection_remains_provisional(self):
        W,H=700,600
        K=np.array([[850.,0,350],[0,850,300],[0,0,1]])
        board=np.zeros((400,280),np.uint8)
        for y in range(10):
            for x in range(7):
                board[y*40:(y+1)*40,x*40:(x+1)*40]=0 if (x+y)%2==0 else 255
        world=np.float32([[0,0,0],[175,0,0],[175,250,0],[0,250,0]])
        src=np.float32([[0,0],[279,0],[279,399],[0,399]])
        p=self.root
        pairs=[]
        for i in range(12):
            r=np.float64([(-.24+.12*(i%5)),(-.2+.16*(i%4)),(-.10+.06*(i%3))])
            t=np.float64([-42+18*(i%4),-115+12*(i%3), 710+20*(i%5)])
            pair={'pair_success':True,'frames':[]}
            for label,offset in [('left',0),('right',142)]:
                dest,_=cv2.projectPoints(world,r,t-np.array([offset,0,0]),K,np.zeros(5))
                M=cv2.getPerspectiveTransform(src,dest.reshape(4,2).astype(np.float32))
                im=cv2.warpPerspective(board,M,(W,H),borderValue=255)
                filename=f'{label}-{i}.jpg'
                self.assertTrue(cv2.imwrite(str(p/filename),im))
                pair['frames'].append({'role':'kicam_'+label,'device_id':'test-'+label,'file':filename})
            pairs.append(pair)
        report=p/'report.json';report.write_text(json.dumps({'schema':'jocam-stock-evaluation-v2','pairs':pairs}))
        result=c.analyze(report,left_id='test-left',right_id='test-right',square_mm=25,min_pairs=12)
        self.assertEqual(result['status'],'PROVISIONAL_REQUIRES_PHYSICAL_VALIDATION')
        self.assertEqual(result["accepted_pairs"],12)
        self.assertAlmostEqual(result["fit"]["measured_optical_baseline_mm_provisional"],142,delta=8)
        self.assertFalse(result["runtime_calibration_activated"])
        self.assertFalse(result["hardware_sync_proven"])
