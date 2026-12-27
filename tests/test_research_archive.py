import json
from pathlib import Path
import tempfile
import unittest
from JoLight.research_archive import inspect_archive


class ResearchArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest = {'version': 1, 'kind': 'fixture_research', 'session_id': 'synthetic', 'samples': 3, 'created_at': 10, 'updated_at': 20, 'channels': 11, 'plan': {}}
        self.sample = {'version': 1, 'created_at': 11, 'step_index': 0, 'channel': 1, 'value': 0, 'phase': 'baseline', 'metrics': {}}
        self.event = {'version': 1, 'created_at': 12, 'kind': 'error', 'channel': 0, 'phase': 'event', 'metrics': {}, 'payload': {'message': 'private'}}

    def write(self, records=None, manifest=None):
        (self.root/'manifest.json').write_text(json.dumps(self.manifest if manifest is None else manifest))
        if records is not None:
            (self.root/'samples.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in records))

    def test_duplicates_are_attempts_not_unique_steps(self):
        self.write([self.sample, self.event, dict(self.sample, created_at=13)])
        r = inspect_archive(self.root)
        self.assertEqual(r['recorded_rows'], 3)
        self.assertEqual(r['distinct_step_indices'], 1)
        self.assertEqual(r['repeated_step_rows'], 1)
        self.assertEqual(r['error_events'], 1)
        self.assertEqual(r['count_status'], 'matches')
        self.assertNotIn('private', json.dumps(r))
        self.assertFalse(r['execution_authorized'])

    def test_corrupt_rows_are_not_silently_discarded(self):
        self.write([self.sample, self.event])
        with (self.root/'samples.jsonl').open('a') as f: f.write('{broken\n')
        r = inspect_archive(self.root)
        self.assertEqual(r['invalid_rows'], 1)
        self.assertEqual(r['count_status'], 'unverified')

    def test_missing_and_empty_distinguished(self):
        self.manifest['samples'] = 0
        self.write()
        self.assertEqual(inspect_archive(self.root)['sample_file'], 'missing')
        self.write([])
        self.assertEqual(inspect_archive(self.root)['sample_file'], 'present')
        self.assertEqual(inspect_archive(self.root)['count_status'], 'matches')

    def test_manifest_lags_when_append_then_checkpoint_interrupted(self):
        self.manifest['samples'] = 1
        self.write([self.sample, self.event])
        r = inspect_archive(self.root)
        self.assertEqual(r['count_status'], 'mismatch')
        self.assertEqual(r['count_delta'], 1)

    def test_checkpoint_counts_not_steps(self):
        self.write([self.sample, self.event, dict(self.sample, step_index=5)])
        (self.root/'checkpoint.json').write_text(json.dumps({'version':1,'folder':'/private/path','state':{'observation_count':1,'next_index':5},'updated_at':13}))
        r=inspect_archive(self.root)
        self.assertEqual(r['checkpoint']['observation_count'],1)
        self.assertEqual(r['checkpoint']['count_delta'],2)
        self.assertNotIn('/private/path',json.dumps(r))
        self.assertFalse(r['checkpoint']['resume_verified'])

    def test_completed_manifest_is_not_completion_proof(self):
        self.manifest.update(finished_at=20, candidate_file='candidate_fixture.json', research_state={'observation_count':3,'next_index':7,'completed':False})
        self.write([self.sample,self.event,self.sample])
        r=inspect_archive(self.root)
        self.assertEqual(r['candidate_file'],'missing')
        self.assertTrue(r['finish_recorded'])
        self.assertFalse(r['physical_measurement_verified'])
        (self.root/'candidate_fixture.json').write_text('{}')
        self.assertEqual(inspect_archive(self.root)['candidate_file'],'present_unverified')

    def test_wrong_version_and_bool_counter(self):
        self.write([],dict(self.manifest,samples=True))
        with self.assertRaises(ValueError): inspect_archive(self.root)

    def test_invalid_records_and_unterminated_tail(self):
        self.write([dict(self.sample, step_index=True)])
        with (self.root/'samples.jsonl').open('a') as f: f.write(json.dumps(self.sample))
        r=inspect_archive(self.root)
        self.assertEqual(r['invalid_rows'],2)
        self.assertEqual(r['recorded_rows'],0)

    def test_report_is_read_only(self):
        self.write([self.sample,self.event,self.sample])
        before={p.name:p.read_bytes() for p in self.root.iterdir()}
        inspect_archive(self.root)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir()})
