"""Synthetic CI snapshots; no GitHub connection or provider dispatch."""
import json
from types import SimpleNamespace
import unittest

import jocontrol_handoff as handoff


class HandoffCiObservationTests(unittest.TestCase):
    def setUp(self):
        self.head = 'c' * 40
        self.record = {'pr': 48, 'parent': 'b' * 40, 'request_id': 'a' * 32}
        repo = {'full_name': 'jo-reference-owner/JoTasks'}
        self.pull = {'number': 48, 'state': 'open', 'draft': True,
                     'head': {'sha': self.head, 'repo': repo},
                     'base': {'sha': 'd' * 40, 'ref': 'base', 'repo': repo}}
        self.commit = {'sha': self.head, 'parents': [{'sha': self.record['parent']}],
                       'commit': {'message': 'Delivery\n\nJoTasks-Request: ' + self.record['request_id']}}
        self.run = {'id': 123, 'event': 'pull_request', 'workflow_id': 990000000002,
                    'path': '.github/workflows/regression.yml', 'head_sha': self.head,
                    'pull_requests': [{'number': 48, 'head': {'sha': self.head}}],
                    'run_attempt': 1, 'status': 'completed', 'conclusion': 'success'}
        self.listed = [dict(self.run)]
        self.calls = []
        self.list_override = None

    def gh(self, *args):
        endpoint = args[3].removeprefix('repos/jo-reference-owner/JoTasks')
        self.calls.append(endpoint)
        responses = {'/pulls/48': self.pull, '/commits/' + self.head: self.commit,
                     '/actions/runs/123': self.run,
                     '/actions/runs?head_sha=' + self.head + '&event=pull_request&per_page=50':
                         (self.list_override if self.list_override is not None else
                          {'total_count': len(self.listed), 'workflow_runs': self.listed})}
        return SimpleNamespace(returncode=0, stdout=json.dumps(responses[endpoint]))

    def evidence(self):
        return handoff.evidence({'head': self.head, 'run': '123'}, self.record, self.gh, 1)

    def foreign_success_cases(self):
        other_head = 'e' * 40
        return {
            'workflow_id': {'workflow_id': self.run['workflow_id'] + 1},
            'workflow_path': {'path': '.github/workflows/other.yml'},
            'event': {'event': 'push'},
            'pr_number': {'pull_requests': [
                {'number': self.record['pr'] + 1, 'head': {'sha': self.head}}]},
            'pr_head': {'pull_requests': [
                {'number': self.record['pr'], 'head': {'sha': other_head}}]},
            'run_head': {'head_sha': other_head},
        }

    def test_manual_rejects_foreign_success_despite_matching_listing(self):
        for field, change in self.foreign_success_cases().items():
            with self.subTest(field=field):
                self.run = dict(self.listed[0], **change)
                with self.assertRaises(handoff.Conflict):
                    self.evidence()

    def test_discovery_skips_foreign_success_before_detail_lookup(self):
        for field, change in self.foreign_success_cases().items():
            with self.subTest(field=field):
                self.calls.clear()
                self.listed = [dict(self.run, **change)]
                with self.assertRaises(handoff.Conflict):
                    handoff.auto_evidence(self.record, self.gh, 1)
                self.assertNotIn('/actions/runs/123', self.calls)

    def test_stable_success(self):
        self.assertEqual(self.evidence()['ci'], 'passed')
        self.assertEqual(len(self.calls), 5)

    def test_same_id_rerun_in_progress(self):
        self.listed[0].update(run_attempt=2, status='in_progress', conclusion=None)
        with self.assertRaises(handoff.Conflict):
            self.evidence()

    def test_same_id_rerun_failed(self):
        self.listed[0].update(run_attempt=2, conclusion='failure')
        with self.assertRaises(handoff.Conflict):
            self.evidence()

    def test_same_id_new_success_attempt(self):
        self.listed[0]['run_attempt'] = 2
        with self.assertRaises(handoff.Conflict):
            self.evidence()

    def test_status_changes_without_attempt_metadata(self):
        self.run.pop('run_attempt')
        self.listed[0].pop('run_attempt')
        self.listed[0].update(status='queued', conclusion=None)
        with self.assertRaises(handoff.Conflict):
            self.evidence()

    def test_newer_unclassifiable_run_cannot_hide_behind_older_green(self):
        for field in ('id', 'event', 'workflow_id', 'path', 'head_sha', 'pull_requests'):
            with self.subTest(field=field):
                newer = dict(self.run, id=124, conclusion='failure')
                newer.pop(field)
                self.listed = [dict(self.run), newer]
                with self.assertRaises((handoff.Conflict, OSError)):
                    self.evidence()
                with self.assertRaises((handoff.Conflict, OSError)):
                    handoff.auto_evidence(self.record, self.gh, 1)

    def test_ambiguous_pr_association_cannot_hide_newer_run(self):
        for associations in ([], None, [{'number': 48}],
                             [{'number': '48', 'head': {'sha': self.head}}]):
            with self.subTest(associations=associations):
                self.listed = [dict(self.run), dict(self.run, id=124,
                               pull_requests=associations, conclusion='failure')]
                with self.assertRaises((handoff.Conflict, OSError)):
                    self.evidence()

    def test_stable_success_requires_valid_attempt_in_both_snapshots(self):
        for attempt in (None, True, 0, -1, '1'):
            with self.subTest(attempt=attempt):
                self.run['run_attempt'] = attempt
                self.listed = [dict(self.run)]
                with self.assertRaises((handoff.Conflict, OSError)):
                    self.evidence()
        self.run.pop('run_attempt')
        self.listed = [dict(self.run)]
        with self.assertRaises((handoff.Conflict, OSError)):
            self.evidence()

    def test_known_foreign_newer_run_does_not_block_exact_success(self):
        self.listed = [dict(self.run), dict(self.run, id=124, workflow_id=99)]
        self.assertEqual(self.evidence()['ci'], 'passed')

    def test_older_explicitly_unassociated_run_does_not_supersede_match(self):
        self.listed = [dict(self.run, id=122, pull_requests=[]), dict(self.run)]
        self.assertEqual(self.evidence()['ci'], 'passed')
        self.listed = [dict(self.run, pull_requests=[])]
        with self.assertRaises((handoff.Conflict, OSError)):
            handoff.auto_evidence(self.record, self.gh, 1)

    def test_conflicting_identity_for_same_run_id_denies_success(self):
        self.listed = [dict(self.run), dict(self.run, workflow_id=99)]
        with self.assertRaises((handoff.Conflict, OSError)):
            self.evidence()

    def test_stable_pending(self):
        self.run.update(status='queued', conclusion=None)
        self.listed = [dict(self.run)]
        self.assertEqual(self.evidence()['ci'], 'pending')

    def test_missing_list_status_does_not_accept_old_green(self):
        self.listed[0].pop('status')
        with self.assertRaises(handoff.Conflict):
            self.evidence()

    def test_contradictory_duplicate_run(self):
        self.listed.append(dict(self.run, status='queued', conclusion=None))
        with self.assertRaises(handoff.Conflict):
            self.evidence()

    def test_newer_run_still_rejected(self):
        self.listed.append(dict(self.run, id=124, status='queued', conclusion=None))
        with self.assertRaises(handoff.Conflict):
            self.evidence()

    def test_auto_check_cannot_accept_stale_success(self):
        self.listed[0].update(run_attempt=2, status='in_progress', conclusion=None)
        with self.assertRaises(handoff.Conflict):
            handoff.auto_evidence(self.record, self.gh, 1)

    def test_incomplete_listing_never_confirms_old_success(self):
        for count in (2, 51, 1000):
            with self.subTest(count=count):
                self.list_override = {'total_count': count, 'workflow_runs': self.listed}
                with self.assertRaises(OSError):
                    self.evidence()
                with self.assertRaises(OSError):
                    handoff.auto_evidence(self.record, self.gh, 1)

    def test_missing_or_invalid_total_count_denies_evidence(self):
        for page in ({'workflow_runs': self.listed},
                     *({'total_count': n, 'workflow_runs': self.listed}
                       for n in (True, -1, 0, '1', None))):
            with self.subTest(page=page):
                self.list_override = page
                with self.assertRaises(OSError):
                    self.evidence()

    def test_oversized_listing_is_not_sliced(self):
        self.list_override = {'total_count': 51,
                              'workflow_runs': [dict(self.run, id=123+i) for i in range(51)]}
        with self.assertRaises(OSError):
            self.evidence()

    def test_complete_empty_listing_is_not_success(self):
        self.list_override = {'total_count': 0, 'workflow_runs': []}
        with self.assertRaises(handoff.Conflict):
            self.evidence()
        with self.assertRaises(handoff.Conflict):
            handoff.auto_evidence(self.record, self.gh, 1)

    def test_failed_conclusions_are_bounded_observations_not_root_causes(self):
        for conclusion, expected in (
                ("failure","CI_CAUSE_UNKNOWN"), ("cancelled","CI_CANCELLED"),
                ("timed_out","CI_TIMED_OUT"), ("action_required","CI_ACTION_REQUIRED"),
                ("startup_failure","CI_STARTUP_FAILURE"), ("skipped","CI_NO_SUCCESS"),
                ("neutral","CI_NO_SUCCESS"), ("stale","CI_NO_SUCCESS"),
                ("<secret>","CI_CAUSE_UNKNOWN"), (None,"CI_CAUSE_UNKNOWN")):
            with self.subTest(conclusion=conclusion):
                self.run.update(status="completed", conclusion=conclusion)
                self.listed = [dict(self.run)]
                proof = self.evidence()
                self.assertEqual(proof["ci"],"failed")
                self.assertEqual(proof["diagnostic_code"],expected)
                self.assertNotIn("<secret>",json.dumps(proof))
        self.run.update(status="completed",conclusion="success")
        self.listed = [dict(self.run)]
        self.assertNotIn("diagnostic_code",self.evidence())

    def test_detail_renders_only_known_diagnostics_and_legacy_fallback(self):
        import jocontrol_view as view
        base = {"id":1,"title":"Example", "record":self.record}
        self.run.update(status="completed", conclusion="cancelled")
        self.listed = [dict(self.run)]
        proof = self.evidence()
        for code, expected in (("CI_CANCELLED","CI wurde abgebrochen"),
                               (None,"CI-Ursache nicht bestätigt"),
                               ("<private-log>","CI-Ursache nicht bestätigt")):
            record = self.record | {"proof":proof | {"diagnostic_code":code}}
            html = view.manual_work_detail(base | {"record":record},self.record["request_id"],"csrf")
            self.assertIn(expected,html)
            self.assertNotIn("private-log",html)

    def test_detail_recovery_advice_does_not_authorize_or_act_on_closed_jobs(self):
        import jocontrol_view as view
        self.run.update(status="completed", conclusion="timed_out")
        self.listed=[dict(self.run)]
        proof=self.evidence()
        job={"id":1,"title":"Example","status":"paused","record":self.record | {"proof":proof}}
        html=view.manual_work_detail(job,self.record["request_id"],"csrf")
        self.assertIn("Zeitgrenze und Ursache prüfen",html)
        self.assertNotIn("Korrekturentwurf vorbereiten",html)
        for status in ("done","cancelled","running"):
            self.assertNotIn("Nächster Schritt (nur Empfehlung)",view.manual_work_detail(
                job | {"status":status},self.record["request_id"],"csrf"))
