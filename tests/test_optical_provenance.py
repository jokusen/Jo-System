# SPDX-License-Identifier: EUPL-1.2
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from JoLight.optical import synthetic_optical_sources as synth
from JoLight.optical import optical_stress_benchmark as stress

@unittest.skipUnless(synth.cv2 is not None, 'OpenCV required')
class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'synthetic'; synth.build_dataset(self.path,'a'*40)
        self.manifest=self.path/'labels.json';self.labels=json.loads(self.manifest.read_text())
    def save(self): self.manifest.write_text(synth.canonical_json(self.labels))
    def test_hash_updated_arbitrary_pixels_are_not_synthetic(self):
        record=self.labels['scenes'][0]['frames'][0];p=self.path/record['file'];image=synth.cv2.imread(str(p));image[10,10]=(0,0,0);synth.cv2.imwrite(str(p),image);record['sha256']=hashlib.sha256(p.read_bytes()).hexdigest();self.save()
        for action in (synth.benchmark_dataset,lambda d:stress.evaluate_dataset(d,('clean',))):
            with self.assertRaises(ValueError):action(self.path)
    def test_oracle_label_tampering_is_rejected(self):
        frame=self.labels['scenes'][0]['frames'][2];frame['optical_region_labels'][0]['center_xy']=[5,5];self.save()
        for action in (synth.benchmark_dataset,lambda d:stress.evaluate_dataset(d,('clean',))):
            with self.assertRaises(ValueError):action(self.path)
    def test_duplicate_scene_is_rejected(self):
        self.labels['scenes'][1]=self.labels['scenes'][0];self.save()
        with self.assertRaises(ValueError):stress.evaluate_dataset(self.path,('clean',))
    def test_real_flag_denied_by_both_paths(self):
        self.labels['calcam_or_real_device']=True;self.save()
        with self.assertRaises(ValueError):synth.benchmark_dataset(self.path)
    def test_baseline_does_not_write_to_input(self):
        report=self.path/'benchmark.json';report.write_text('leave me')
        synth.benchmark_dataset(self.path)
        self.assertEqual(report.read_text(),'leave me')
