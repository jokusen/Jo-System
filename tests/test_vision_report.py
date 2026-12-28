import json
from pathlib import Path
import tempfile
import unittest
from JoLight import vision_report
from JoLight.vision_session_store import VisionSessionStore
from JoLight.visual_candidate_store import append_run
from JoLight.recognition_dataset import RecognitionDatasetWriter
from JoLight.vision_autonomy import LongLearningPlan, LongLearningSettings, MODE_DATASET


class VisionReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_missing_is_not_empty_or_installed(self):
        report = vision_report.build_report(self.root)
        for section in ('profiles', 'candidates', 'rig', 'shows'):
            self.assertEqual(report[section]['status'], 'missing')
        self.assertFalse(report['physical_calibration_verified'])
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertNotIn('Kamera-Lernen ist installiert', vision_report.render_html(report))

    def test_real_candidate_and_historical_profile_are_separate(self):
        row = dict(fixture='fixture', profile='<script>profile</script>', camera_index=0,
                   roi=[0,0,1,1], created_at=100, accepted_for_learning=True,
                   confidence=.8, brightness_gamma=1.5, response_time_ms=12)
        append_run(self.root, row)
        (self.root/'fixture_vision_profiles.json').write_text(json.dumps(
            dict(version=3, runs=[dict(row, run_id='legacy', brightness_gamma=2)],
                 fixtures={'fixture': {'confidence': 1, 'brightness_gamma': 5}})))
        report = vision_report.build_report(self.root)
        self.assertEqual(report['profiles']['rows'][0]['brightness_gamma'], 2)
        self.assertEqual(report['candidates']['rows'][0]['brightness_gamma'], 1.5)
        html = vision_report.render_html(report)
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;profile&lt;/script&gt;', html)

    def test_legacy_rejected_false_flag_is_invalid(self):
        (self.root/'fixture_vision_profiles.json').write_text(json.dumps(
            dict(version=3, runs=[dict(fixture='a',run_id='a',accepted_for_learning='false')])))
        self.assertEqual(vision_report.build_report(self.root)['profiles']['status'], 'invalid')

    def test_rig_and_show_private_metadata_never_exported(self):
        store = VisionSessionStore(self.root)
        store.save_rig_map([dict(fixture='a',screen_x=.4,screen_y=.5,confidence=.6),
                           dict(fixture='b',screen_x=None,screen_y=None)], 'private-camera', (0,0,1,1))
        store.save_show_session(dict(frames=0,score=0), {'video':'private-video'})
        report = vision_report.build_report(self.root)
        self.assertEqual(report['rig']['located'], 1)
        self.assertEqual(report['shows']['rows'][0]['frames'], 0)
        self.assertNotIn('private-video', json.dumps(report))
        self.assertNotIn('private-camera', json.dumps(report))

    def test_corrupt_show_does_not_hide_valid_show(self):
        store = VisionSessionStore(self.root)
        store.save_show_session(dict(frames=3,score=70))
        (self.root/'sessions'/'show_zzzz.json').write_text('{')
        report = vision_report.build_report(self.root)['shows']
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['invalid'], 1)
        self.assertEqual(report['rows'][0]['score'], 70)

    def test_symlink_session_dir_rejected(self):
        target = self.root/'outside'
        target.mkdir()
        (self.root/'sessions').symlink_to(target, target_is_directory=True)
        self.assertEqual(vision_report.build_report(self.root)['shows']['status'], 'invalid')

    def test_dataset_and_research_counts_reported_without_claiming_measurement(self):
        plan = LongLearningPlan.create(LongLearningSettings(MODE_DATASET, ('a',), 60), 100)
        writer = RecognitionDatasetWriter(self.root, plan.snapshot(100), 0)
        writer.append('locator', 'a', {})
        research = self.root/'research'
        research.mkdir()
        (research/'manifest.json').write_text(json.dumps(dict(version=1,kind='fixture_research',created_at=1,updated_at=2,samples=1)))
        (research/'samples.jsonl').write_text('{broken\n')
        report = vision_report.build_report(self.root, dataset=writer.directory, research=research)
        self.assertEqual(report['dataset']['recorded_rows'], 1)
        self.assertEqual(report['research']['invalid_rows'], 1)
        self.assertEqual(report['research']['count_status'], 'unverified')
        self.assertFalse(report['physical_calibration_verified'])

    def test_recent_window_explicit(self):
        store = VisionSessionStore(self.root)
        for i in range(13):
            store.save_show_session(dict(frames=i,score=i))
        report = vision_report.build_report(self.root)['shows']
        self.assertEqual(report['available'], 13)
        self.assertEqual(report['not_inspected'], 1)
        self.assertEqual(len(report['rows']), 12)


if __name__ == '__main__':
    unittest.main()
