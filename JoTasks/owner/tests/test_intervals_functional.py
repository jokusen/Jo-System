"""B2 integration regression: fake child transport, NO untrusted source execution."""
import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ai_software
import intervals_functional as gate

SOURCE = "def merge_intervals(intervals):\n    return []\n"


class FunctionalSandboxGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='jotasks-interval-gate-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.task_id = 'a' * 32
        self.parent_sha = 'b' * 40
        req = ai_software.request(self.task_id, self.parent_sha)
        response = {'task_id': self.task_id, 'parent_sha': self.parent_sha,
                    'spec_sha256': req['spec_sha256'], 'path': 'intervals.py',
                    'content': SOURCE}
        self.candidate = ai_software.candidate(json.dumps(response), req)
        self.sha = hashlib.sha256(SOURCE.encode()).hexdigest()

    def run_gate(self, result, *, candidate=None):
        # The fake child returns bounded verifier data; no OS sandbox starts
        # and no model text is evaluated by this test.
        fake = SimpleNamespace(pid=87654, stdout=object(), stderr=object())
        with patch.object(gate.subprocess, 'Popen', return_value=fake) as launch,              patch.object(gate, 'capture', return_value=result) as cap:
            value = gate.run(candidate if candidate is not None else self.candidate,
                task_id=self.task_id, parent_sha=self.parent_sha,
                scratch_root=self.root)
        return value, launch, cap

    def result(self, passed=True, *, returncode=0, source_sha=None, reason='COMPLETED'):
        if passed:
            raw = json.dumps({'schema':'jotasks-interval-functional-v1',
                              'functional_pass':True,'cases':157,
                              'source_sha256':source_sha or self.sha}).encode()
        else:
            raw = b'{"schema":"jotasks-interval-functional-v1","functional_pass":false,"error_class":"AssertionError"}'
        return {'reason':reason,'returncode':returncode,'stdout':raw,'stderr':b'',
                'observed_bytes':{},'stop_callback_succeeded':None}

    def test_valid_bound_external_receipt_remains_review_and_delivery_pending(self):
        value, launch, cap = self.run_gate(self.result())
        self.assertEqual(value['functional_tests'], 'PASSED')
        receipt = value['functional_receipt']
        self.assertEqual(receipt['cases'], 157)
        self.assertEqual(receipt['source_sha256'], self.sha)
        self.assertEqual(receipt['parent_sha'], self.parent_sha)
        self.assertEqual(receipt['task_id'], self.task_id)
        self.assertNotIn('delivery_status', value)
        self.assertNotIn('independent_review', value)
        command = launch.call_args.args[0]
        for flag in ('--unshare-all','--unshare-user','--disable-userns',
                     '--remount-ro','--clearenv','--cap-drop'):
            self.assertIn(flag, command)
        self.assertNotIn('/home/jo-operator/.codex', command)
        self.assertNotIn('codex', ' '.join(command).lower())
        self.assertEqual(command[0], '/usr/bin/prlimit')
        self.assertTrue(launch.call_args.kwargs['start_new_session'])
        self.assertEqual(cap.call_args.kwargs['stdout_limit'], 4096)
        self.assertEqual(cap.call_args.kwargs['wall_seconds'], 12)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_actual_negative_verifier_receipt_is_failure_not_success(self):
        value, _, _ = self.run_gate(self.result(False, returncode=1))
        self.assertEqual(value['functional_tests'], 'FAILED')
        self.assertEqual(value['functional_receipt']['error_class'], 'AssertionError')

    def test_unattested_success_shape_cannot_be_accepted(self):
        cases=[self.result(returncode=1),
               self.result(source_sha='c'*64),
               self.result(reason='OUTPUT_LIMIT'),
               {**self.result(), 'stdout':b'{}'}]
        for result in cases:
            with self.subTest(case=result.get('reason')):
                value,_,_=self.run_gate(result)
                self.assertEqual(value['functional_tests'], 'BLOCKED')
                self.assertNotIn('functional_receipt', value)

    def test_wrong_content_hash_parent_or_file_is_rejected_before_launch(self):
        cases=[
            {**self.candidate,'parent_sha':'c'*40},
            {**self.candidate,'files':[dict(self.candidate['files'][0],sha256='d'*64)]},
            {**self.candidate,'files':[dict(self.candidate['files'][0],path='../intervals.py')]},
            {**self.candidate,'files':[]},
        ]
        for candidate in cases:
            with self.subTest(case=str(candidate.get('files'))[:24]),                  patch.object(gate.subprocess,'Popen',side_effect=AssertionError('must not launch')):
                result=gate.run(candidate,task_id=self.task_id,parent_sha=self.parent_sha,
                                scratch_root=self.root)
                self.assertEqual(result['functional_tests'],'BLOCKED')

    def test_untrusted_directory_and_cancel_fail_without_start(self):
        with patch.object(gate.subprocess,'Popen',side_effect=AssertionError('launch forbidden')):
            result=gate.run(self.candidate,task_id=self.task_id,parent_sha=self.parent_sha,
                            scratch_root=self.root/'missing')
            self.assertEqual(result['functional_tests'],'BLOCKED')
            event=threading.Event();event.set()
            result=gate.run(self.candidate,task_id=self.task_id,parent_sha=self.parent_sha,
                            scratch_root=self.root,cancel=event)
            self.assertEqual(result['functional_reason'],'FUNCTIONAL_CANCELLED')

    def test_modified_verifier_fails_closed_before_process_launch(self):
        changed = self.root / 'changed-verifier.py'
        changed.write_text('unapproved')
        with patch.object(gate, 'VERIFIER', changed), \
             patch.object(gate.subprocess, 'Popen', side_effect=AssertionError('unexpected process')):
            result = gate.run(self.candidate, task_id=self.task_id,
                              parent_sha=self.parent_sha, scratch_root=self.root)
        self.assertEqual(result['functional_reason'], 'FUNCTIONAL_VERIFIER_HASH_CHANGED')
        self.assertEqual(result['functional_tests'], 'BLOCKED')

    def test_verifier_mount_is_hash_checked_snapshot_not_source_file(self):
        captured = []
        fake = SimpleNamespace(pid=87654, stdout=object(), stderr=object())
        def inspect(command, **kwargs):
            index = command.index('/work/verifier.py')
            actual_path = Path(command[index - 1])
            self.assertNotEqual(actual_path, gate.VERIFIER)
            self.assertEqual(hashlib.sha256(actual_path.read_bytes()).hexdigest(), gate.VERIFIER_SHA256)
            captured.append(actual_path)
            return fake
        with patch.object(gate.subprocess, 'Popen', side_effect=inspect), \
             patch.object(gate, 'capture', return_value=self.result()):
            result = gate.run(self.candidate, task_id=self.task_id,
                              parent_sha=self.parent_sha, scratch_root=self.root)
        self.assertEqual(result['functional_tests'], 'PASSED')
        self.assertTrue(captured)
        self.assertFalse(captured[0].exists())

    def test_missing_bwrap_or_process_spawn_is_fail_closed(self):
        with patch.object(gate.subprocess,'Popen',side_effect=FileNotFoundError()):
            result=gate.run(self.candidate,task_id=self.task_id,parent_sha=self.parent_sha,
                            scratch_root=self.root)
        self.assertEqual(result['functional_reason'],'FUNCTIONAL_SANDBOX_UNAVAILABLE')
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
