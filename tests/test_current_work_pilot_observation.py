# SPDX-License-Identifier: EUPL-1.2
"""Synthetic portable adaptations of original Work issue and readiness tests."""
import copy
import json
import unittest

from JoTasks import work_pilot_observation as pilot

BASE = "a" * 40
PINS = pilot.WorkPins("example/project", 123, "example", 456, "main")
AT = "2026-01-02T00:00:00+00:00"

def issue(number=10, priority=50, **changes):
    body = {"base_sha": BASE, "priority": priority,
            "test_file": "tests/test_example.py", "depends_on": []}
    body.update(changes)
    return {"number": number, "title": "Synthetic <title>", "state": "open",
            "repository_url": PINS.issue_repo_url,
            "user": {"id": PINS.owner_id, "login": PINS.owner_login},
            "labels": [{"name": pilot.ISSUE_LABEL}],
            "body": pilot.ISSUE_MARKER + json.dumps(body)}

def preview(items, **kwargs):
    return pilot.issue_preview(items, **({"current_base": BASE, "checked_base": BASE, "pins": PINS, "complete": True} | kwargs))

class IssuePreviewTests(unittest.TestCase):

    def test_priority_then_issue_number_deterministic(self):
        items = [issue(10, 20), issue(20, 70), issue(19, 70)]
        actual = preview(items)
        self.assertEqual(actual, preview(list(reversed(items))))
        self.assertEqual(actual["candidate"]["issue"], 19)
        self.assertEqual(actual["eligible"], 3)
        self.assertEqual(actual["examined"], 3)
        self.assertIs(actual["execution_authorized"], False)
        self.assertEqual(actual["provider_dispatch"], "NONE")
        self.assertEqual(actual["decision"], pilot.DECISION)
        self.assertEqual(len(actual["candidate"]["proposal_sha256"]), 64)


    def test_ordered_followup_becomes_eligible_after_completion(self):
        later = issue(11, 99, depends_on=[10])
        first = issue(10, 20)
        self.assertEqual(preview([later, first])["candidate"]["issue"], 10)
        result = preview([later, first], registered={10}, completed={10})
        self.assertEqual(result["candidate"]["issue"], 11)
        self.assertEqual(result["candidate"]["depends_on"], [10])
        self.assertIs(result["execution_authorized"], False)
        self.assertEqual(result["provider_dispatch"], "NONE")
        self.assertNotEqual(result["candidate"]["selection_sha256"],
            preview([issue(11, 99)])["candidate"]["selection_sha256"])


    def test_unknown_self_duplicate_or_cycle_does_not_unlock_followup(self):
        for dependencies in ([11], [10, 10], [True], [0], [10000000], ["10"], [999]):
            with self.subTest(dependencies=dependencies):
                self.assertIsNone(preview([issue(11, depends_on=dependencies)],
                    completed={10})["candidate"])
        self.assertIsNone(preview([issue(10, depends_on=[11]),
                                   issue(11, depends_on=[10])])["candidate"])


    def test_input_is_not_mutated(self):
        items = [issue()]
        before = copy.deepcopy(items)
        preview(items)
        self.assertEqual(items, before)


    def test_non_proposal_foreign_author_closed_or_pr_not_eligible(self):
        for change in (
                {"body": "Implement this now"}, {"user": {"id": 1, "login": PINS.owner_login}},
                {"user": {"id": PINS.owner_id, "login": "other"}},
                {"state": "closed"}, {"pull_request": {}},
                {"repository_url": "https://api.github.com/repos/other/repo"},
                {"labels": []}, {"title": "\nnot printable"}):
            with self.subTest(change=change):
                self.assertIsNone(preview([issue() | change])["candidate"])


    def test_invalid_scope_stale_base_dependencies_and_extra_fields_ineligible(self):
        for change in (
                {"test_file": "jotasks.py"}, {"test_file": "tests/../test_escape.py"},
                {"test_file": "tests/test_a.py\n*.py"}, {"test_file": ["tests/test_a.py"]},
                {"base_sha": "b" * 40}, {"priority": True}, {"priority": 101},
                {"depends_on": [1]}, {"depends_on": None},
                {"execution_authorized": True}, {"command": "ignored"}):
            with self.subTest(change=change):
                self.assertIsNone(preview([issue(**change)])["candidate"])


    def test_duplicate_json_key_is_not_authority(self):
        item = issue()
        item["body"] = item["body"][:-1] + ', "priority": 100}'
        self.assertIsNone(preview([item])["candidate"])


    def test_stale_or_incomplete_list_refused(self):
        for items, options in (
                ([issue()], {"checked_base": "b"*40}),
                ([issue()], {"current_base": None}),
                ([issue(), issue()], {}), ([None], {}),
                ([issue() | {"number": True}], {}),
                ([issue(n) for n in range(1, 32)], {})):
            with self.subTest(options=options, size=len(items)):
                with self.assertRaises(pilot.PreparationBlocked):
                    preview(items, **options)

def pull(number=99, branch="pilot/work-task-issue-10"):
    repo = {"id": PINS.repository_id, "full_name": PINS.repository}
    return {"number": number, "state": "open", "draft": True,
            "user": {"id": PINS.owner_id, "login": PINS.owner_login},
            "head": {"sha": "b"*40, "ref": branch, "repo": dict(repo)},
            "base": {"sha": BASE, "ref": PINS.target_branch, "repo": dict(repo)}}

def hint(candidate, pulls, **kwargs):
    return pilot.draft_hint(candidate, pulls, pins=PINS, complete=True, **kwargs)

class WorkReadinessTests(unittest.TestCase):

    def candidate(self):
        return preview([issue()])["candidate"]


    def prepared(self):
        return {"job_id":48, "work_pr":99, "work_branch":pull()["head"]["ref"],
                "base_sha":BASE, "expected_head_sha":"b"*40,
                "claim_branch":"pilot/work-claim-"+"f"*32}


    def trigger(self, pr=162, branch="pilot/work-development-trigger-48-20261225"):
        return pull(pr, branch) | {"title":"JoTasks – Entwicklungspilot",
                                  "created_at":"2026-01-01T10:00:00Z"}


    def claim(self, sha="b"*40):
        return {"ref":"refs/heads/"+self.prepared()["claim_branch"],
                "object":{"type":"commit","sha":sha}}


    def observe(self, triggers=(), refs=(), work=None):
        return pilot.event_observation(self.prepared(), pull() if work is None else work,
                                       list(triggers), list(refs), pins=PINS, complete=True)


    def test_exact_issue_draft_suggested_and_prefilled_not_approved(self):
        result = preview([issue()])
        result["draft_hint"] = hint(self.candidate(),
            [pull(98,"pilot/work-task-issue-100"),pull(99,"pilot/work-task-issue-10-20261225")])
        self.assertEqual(result["draft_hint"]["pr"],99)
        self.assertIs(result["execution_authorized"],False)


    def test_ambiguous_already_bound_wrong_repo_and_stale_draft_not_suggested(self):
        for pulls,bound,decision in (
                ([pull(),pull(98,"pilot/work-task-issue-10-20261225")],(),"AMBIGUOUS_DRAFTS"),
                ([pull()],{99},"DRAFT_NOT_ELIGIBLE"),
                ([pull()],{pull()["head"]["ref"]},"DRAFT_NOT_ELIGIBLE"),
                ([pull() | {"draft":False}],(),"DRAFT_NOT_ELIGIBLE"),
                ([pull(99,"pilot/work-task-issue-100")],(),"NO_MATCHING_DRAFT")):
            with self.subTest(decision=decision):
                self.assertEqual(hint(self.candidate(),pulls,bound=bound),
                                 {"decision":decision})
        for side in ("head","base"):
            wrong = pull()
            wrong[side]["repo"]["id"] = 1
            self.assertEqual(hint(self.candidate(),[wrong])["decision"],
                             "DRAFT_NOT_ELIGIBLE")
        stale = pull()
        stale["base"]["sha"]="c"*40
        self.assertEqual(hint(self.candidate(),[stale])["decision"],
                         "DRAFT_NOT_ELIGIBLE")


    def test_incomplete_or_duplicate_pull_snapshot_fails_closed(self):
        for pulls in ([pull(),pull()], [pull(n) for n in range(1,101)], [None]):
            with self.subTest(count=len(pulls)), self.assertRaises(pilot.PreparationBlocked):
                hint(self.candidate(),pulls)


    def test_event_observation_without_claim_never_proves_missed_event(self):
        out = self.observe([self.trigger(),self.trigger(164,"pilot/work-development-trigger-48-r2-20261225"),
                            self.trigger(165,"pilot/work-development-trigger-480-20261225")])
        self.assertEqual(out["decision"],"EVENT_RECEIPT_UNCONFIRMED")
        self.assertEqual([x["pr"] for x in out["trigger_candidates"]],[162,164])
        self.assertEqual(out["work_run_status"],"UNKNOWN")
        self.assertIs(out["retry_authorized"],False)
        self.assertIs(out["execution_authorized"],False)
        self.assertEqual(out["provider_dispatch"],"NONE")
        self.assertEqual(self.observe()["decision"],"NO_OPEN_TRIGGER_OBSERVED")


    def test_claim_and_changed_head_are_not_completion_or_run_authority(self):
        for sha,decision in (("b"*40,"CLAIM_OBSERVED"),("c"*40,"CLAIM_CONFLICT")):
            out=self.observe([self.trigger()],[self.claim(sha)])
            self.assertEqual(out["decision"],decision)
            self.assertEqual(out["work_run_status"],"UNKNOWN")
            self.assertIs(out["retry_authorized"],False)
        changed = pull()
        changed["head"]["sha"]="d"*40
        self.assertEqual(self.observe(refs=[self.claim()],work=changed)["decision"],
                         "HEAD_CHANGED_CHECK_CI")
        self.assertEqual(self.observe(refs=[self.claim("c"*40)],work=changed)["decision"],
                         "CLAIM_CONFLICT")


    def test_wrong_ref_and_work_identity_are_refused(self):
        wrong=self.claim() | {"ref":self.claim()["ref"]+"-other"}
        for refs in ([wrong],[self.claim(),wrong],[self.claim()|{"object":{"type":"tag","sha":"b"*40}}]):
            with self.subTest(refs=refs),self.assertRaises(pilot.PreparationBlocked):
                self.observe(refs=refs)
        wrong=pull()
        wrong["head"]["repo"]["id"]=1
        with self.assertRaises(pilot.PreparationBlocked):
            self.observe(work=wrong)


class AbortAndSummaryTests(unittest.TestCase):
    def prepared(self):
        return {"job_id":48, "work_pr":99,"work_branch":"pilot/work-task-issue-10",
                "base_sha":BASE,"expected_head_sha":"b"*40,
                "claim_branch":"pilot/work-claim-"+"f"*32,
                "request_id":"f"*32,"scope_sha256":"e"*64}

    def trigger(self):
        return pull(162,"pilot/work-development-trigger-48-20260101") | {
            "title":"JoTasks – Entwicklungspilot","created_at":"2026-01-01T10:00:00Z"}

    def observe(self, claimed=False, *, prepared=None, triggers=None):
        p=self.prepared() if prepared is None else prepared
        refs=[{"ref":"refs/heads/"+p["claim_branch"],
               "object":{"type":"commit","sha":p["expected_head_sha"]}}] if claimed else []
        return pilot.event_observation(p,pull(),[self.trigger()] if triggers is None else triggers,
                                       refs,pins=PINS,complete=True)

    def report(self, code="SOURCE_TRANSPORT_UNAVAILABLE"):
        p=self.prepared()
        return {k:p[k] for k in ("request_id","scope_sha256","work_pr","expected_head_sha")} | {
            "schema":pilot.ABORT_SCHEMA,"source":"WORK_SELF_REPORT",
            "trigger_pr":162,"trigger_head":"b"*40,
            "run_id":"12345678-1234-1234-1234-123456789abc","code":code}

    def comment(self, report=None, **changes):
        return {"id":12,"issue_url":PINS.issue_repo_url+"/issues/162",
                "user":{"id":PINS.owner_id,"login":PINS.owner_login},"author_association":"OWNER",
                "created_at":"2026-01-01T11:00:00Z","updated_at":"2026-01-01T11:00:00Z",
                "body":pilot.ABORT_MARKER+json.dumps(self.report() if report is None else report)} | changes

    def parse(self, obs, comments, *, prepared=None, complete=True, at=AT, pins=PINS):
        return pilot.parse_abort_report(self.prepared() if prepared is None else prepared,
                                        obs,comments,at,pins=pins,complete=complete)

    def test_abort_before_claim_is_advisory_only(self):
        obs=self.observe()
        report=self.parse(obs,[self.comment()])
        self.assertEqual(report["payload"],self.report())
        summary=pilot.observation_summary(self.prepared(),obs,AT,pins=PINS)
        self.assertIs(summary["retry_authorized"],False)
        self.assertIs(summary["execution_authorized"],False)
        self.assertNotIn("body",summary)
        self.assertEqual(summary["trigger_prs"],[162])

    def test_abort_after_claim_requires_actual_claim(self):
        c=self.comment(self.report("REGRESSION_TEST_FAILED"))
        self.assertIsNone(self.parse(self.observe(),[c]))
        self.assertIsNotNone(self.parse(self.observe(True),[c]))
        self.assertIsNone(self.parse(self.observe(True),[self.comment()]))

    def test_report_claim_conflict_or_changed_work_head_not_a_failure_receipt(self):
        p=self.prepared()
        for work,refs in ((pull() | {"head":pull()["head"] | {"sha":"c"*40}},[]),
                          (pull(),[{"ref":"refs/heads/"+p["claim_branch"],"object":{"type":"commit","sha":"d"*40}}])):
            o=pilot.event_observation(p,work,[self.trigger()],refs,pins=PINS,complete=True)
            self.assertIsNone(self.parse(o,[self.comment()]))

    def test_duplicate_foreign_edited_or_wrong_target_reports_refused(self):
        c=self.comment()
        for rows in ([c,c], [c,self.comment(id=13,user={"id":1,"login":"other"})],
                     [self.comment(user={"id":1,"login":PINS.owner_login})],
                     [self.comment(author_association="CONTRIBUTOR")],
                     [self.comment(updated_at="2026-01-01T12:00:00Z")],
                     [self.comment(issue_url=PINS.issue_repo_url+"/issues/163")],
                     [self.comment(created_at="2026-01-01T09:00:00Z",updated_at="2026-01-01T09:00:00Z")],
                     [self.comment(created_at="2026-01-03T11:00:00Z",updated_at="2026-01-03T11:00:00Z")],
                     [dict(c,body=c["body"][:-1]+', "code":"REGRESSION_TEST_FAILED"}')]):
            with self.subTest(rows=len(rows)):
                self.assertIsNone(self.parse(self.observe(),rows))

    def test_report_exact_binding_and_typed_payload(self):
        for changed in ({"scope_sha256":"d"*64},{"trigger_pr":163},{"trigger_head":"c"*40},
                        {"request_id":"d"*32},{"work_pr":True},{"run_id":"bad"},
                        {"code":"RUN_COMPLETE"},{"untrusted":"ignore"},{"source":"OTHER"}):
            self.assertIsNone(self.parse(self.observe(),[self.comment(self.report() | changed)]))
        # A self-report claiming native readback is still only an advisory comment.
        result=self.parse(self.observe(),[self.comment(self.report() | {"source":"NATIVE_RUN_READBACK"})])
        self.assertEqual(result["payload"]["source"],"NATIVE_RUN_READBACK")
        self.assertIs(self.observe()["execution_authorized"],False)

    def test_complete_required_and_mixed_snapshot_refused(self):
        with self.assertRaises(pilot.PreparationBlocked):
            preview([issue()],complete=False)
        with self.assertRaises(pilot.PreparationBlocked):
            pilot.event_observation(self.prepared(),pull(),[],[],pins=PINS,complete=1)
        with self.assertRaises(pilot.PreparationBlocked):
            self.parse(self.observe(),[self.comment()],complete=False)
        p=self.prepared()
        with self.assertRaises(pilot.PreparationBlocked):
            pilot.event_observation(p,pull(),[pull() | {"head":pull()["head"] | {"sha":"c"*40}}],[],pins=PINS,complete=True)

    def test_summary_rejects_mixed_preparation_or_pins_and_tampered_decision(self):
        obs=self.observe()
        p=self.prepared()
        with self.assertRaises(pilot.PreparationBlocked):
            pilot.observation_summary(p | {"scope_sha256":"a"*64},obs,AT,pins=PINS)
        with self.assertRaises(pilot.PreparationBlocked):
            pilot.observation_summary(p,obs,AT,pins=pilot.WorkPins("example/project",999,"example",456,"main"))
        with self.assertRaises(pilot.PreparationBlocked):
            pilot.observation_summary(p,obs | {"decision":"RUN_COMPLETE"},AT,pins=PINS)
        with self.assertRaises(pilot.PreparationBlocked):
            pilot.observation_summary(p,obs,"bad",pins=PINS)
        self.assertIsNone(self.parse(obs,[self.comment()],prepared=p | {"scope_sha256":"a"*64}))

    def test_unavailable_summary_and_multiple_triggers_not_abort_proof(self):
        result=pilot.observation_summary(self.prepared(),None,AT,pins=PINS)
        self.assertEqual(result["decision"],"OBSERVATION_UNAVAILABLE")
        self.assertEqual(result["trigger_prs"],[])
        second=self.trigger() | {"number":163,"head":self.trigger()["head"] | {"ref":"pilot/work-development-trigger-48-r2-20260101"}}
        self.assertIsNone(self.parse(self.observe(triggers=[self.trigger(),second]),[self.comment()]))

    def test_foreign_actor_and_repository_not_observed_as_trigger(self):
        p=self.prepared()
        wrong=self.trigger() | {"user":{"id":PINS.owner_id+1,"login":PINS.owner_login}}
        o=pilot.event_observation(p,pull(),[wrong],[],pins=PINS,complete=True)
        self.assertEqual(o["trigger_candidates"],[])
        self.assertEqual(o["decision"],"NO_OPEN_TRIGGER_OBSERVED")

    def test_stable_issue_identity_and_explicit_repository_pins(self):
        self.assertEqual(pilot.issue_request_id(10,pins=PINS),pilot.issue_request_id(10,pins=PINS))
        self.assertNotEqual(pilot.issue_request_id(10,pins=PINS),pilot.issue_request_id(10,pins=pilot.WorkPins("example/other",124,"example",456,"main")))
        self.assertIsNone(preview([issue()],pins=pilot.WorkPins("example/other",124,"example",456,"main"))["candidate"])

    def test_unknown_trigger_time_cannot_confirm_abort(self):
        t=self.trigger() | {"created_at":"untrusted prose"}
        o=self.observe(triggers=[t])
        self.assertEqual(o["trigger_candidates"][0]["created_at"],"")
        self.assertIsNone(self.parse(o,[self.comment()]))

if __name__ == "__main__":
    unittest.main()
