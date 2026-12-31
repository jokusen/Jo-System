"""Existing owner, bounded read-only proposal discovery; no real providers."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import jocontrol_handoff as handoff
import jocontrol_work_pilot as pilot
import jocontrol_view as view
import jotasks

BASE = "a" * 40


def issue(number=10, priority=50, **changes):
    body = {"base_sha": BASE, "priority": priority,
            "test_file": "tests/test_example.py", "depends_on": []}
    body.update(changes)
    return {"number": number, "title": "Synthetic <title>", "state": "open",
            "repository_url": pilot.ISSUE_REPO_URL,
            "user": {"id": pilot.ISSUE_OWNER_ID, "login": "jo-reference-owner"},
            "labels": [{"name": pilot.ISSUE_LABEL}],
            "body": pilot.ISSUE_MARKER + json.dumps(body)}


def preview(items, **kwargs):
    return pilot.issue_preview(items, **({"current_base": BASE, "checked_base": BASE} | kwargs))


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
        self.assertIn("Abgeschlossene Vorgänger: #10", view.issue_preview_page(result).decode())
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
                {"body": "Implement this now"}, {"user": {"id": 1, "login": "jo-reference-owner"}},
                {"user": {"id": pilot.ISSUE_OWNER_ID, "login": "other"}},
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

    def test_empty_list_and_escaped_preview(self):
        self.assertIsNone(preview([])["candidate"])
        html = view.issue_preview_page(preview([issue()])).decode()
        self.assertIn("Synthetic &lt;title&gt;", html)
        self.assertNotIn("Synthetic <title>", html)
        self.assertIn("https://github.com/jo-reference-owner/JoTasks/issues/10", html)
        self.assertIn("keine Ausführungsberechtigung", html)

    def test_owner_fixed_reads_and_no_queue_write(self):
        branch = {"name": pilot.TARGET, "commit": {"sha": BASE}}
        endpoints = ["/branches/" + pilot.TARGET,
                     "/issues?state=open&labels=jotask-proposal&per_page=31&page=1",
                     pilot.PULLS_ENDPOINT, "/branches/" + pilot.TARGET]
        responses = [branch, [issue()], [pull()], branch]
        calls = []
        def gh(*args):
            calls.append(args)
            return SimpleNamespace(returncode=0, stdout=json.dumps(responses.pop(0)))
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "jobs.sqlite3"
            with sqlite3.connect(db_path) as c:
                c.execute("CREATE TABLE jobs (source_ref TEXT, kind TEXT, origin TEXT, result TEXT)")
            with patch.object(jotasks, "DB", db_path), patch.object(handoff, "limited_gh", side_effect=gh), \
                 patch.object(jotasks, "db", side_effect=AssertionError("no writable DB")), \
                 patch.object(jotasks, "add_job", side_effect=AssertionError("no queue")):
                result = jotasks.owner_preview_work_issue()
        self.assertEqual(result["candidate"]["issue"], 10)
        self.assertEqual(result["draft_hint"]["pr"], 99)
        self.assertEqual(calls, [("api", "--hostname", "github.com", "repos/" + handoff.REPO + e)
                                 for e in endpoints])

    def test_owner_base_change_refuses_and_transport_failure_stops(self):
        first = {"name": pilot.TARGET, "commit": {"sha": BASE}}
        changed = {"name": pilot.TARGET, "commit": {"sha": "b"*40}}
        with patch.object(handoff, "_read", side_effect=[first, [issue()], [], changed]), \
             patch("jocontrol_tasks.open_read_only", return_value=sqlite3.connect(":memory:")), \
             patch.object(pilot, "registered_issue_numbers", return_value=set()), \
             patch.object(pilot, "bound_work_refs", return_value=set()):
            with self.assertRaises(pilot.PreparationBlocked):
                jotasks.owner_preview_work_issue()
        with patch.object(handoff, "_read", side_effect=OSError) as read:
            with self.assertRaises(OSError):
                jotasks.owner_preview_work_issue()
            read.assert_called_once()


def pull(number=99, branch="pilot/work-task-issue-10"):
    repo = {"id": 990000000006, "full_name": handoff.REPO}
    return {"number": number, "state": "open", "draft": True,
            "user": {"id": pilot.ISSUE_OWNER_ID, "login": "jo-reference-owner"},
            "head": {"sha": "b"*40, "ref": branch, "repo": dict(repo)},
            "base": {"sha": BASE, "ref": pilot.TARGET, "repo": dict(repo)}}


def fields(item, pr=99):
    return {"issue": str(item["number"]), "pr": str(pr), "scope_ack": "on",
            "selection_sha256": preview([item])["candidate"]["selection_sha256"]}


class WorkReadinessTests(unittest.TestCase):
    def candidate(self):
        return preview([issue()])["candidate"]

    def prepared(self):
        return {"job_id":48, "work_pr":99, "work_branch":pull()["head"]["ref"],
                "base_sha":BASE, "expected_head_sha":"b"*40,
                "claim_branch":"pilot/work-claim-"+"f"*32}

    def trigger(self, pr=162, branch="pilot/work-development-trigger-48-20261225"):
        return pull(pr, branch) | {"title":"JoTasks – Entwicklungspilot",
                                  "created_at":"2026-12-25T19:32:06Z"}

    def claim(self, sha="b"*40):
        return {"ref":"refs/heads/"+self.prepared()["claim_branch"],
                "object":{"type":"commit","sha":sha}}

    def observe(self, triggers=(), refs=(), work=None):
        return pilot.event_observation(self.prepared(), pull() if work is None else work,
                                       list(triggers), list(refs))

    def test_exact_issue_draft_suggested_and_prefilled_not_approved(self):
        result = preview([issue()])
        result["draft_hint"] = pilot.draft_hint(self.candidate(),
            [pull(98,"pilot/work-task-issue-100"),pull(99,"pilot/work-task-issue-10-20261225")])
        self.assertEqual(result["draft_hint"]["pr"],99)
        self.assertIs(result["execution_authorized"],False)
        html = view.issue_preview_page(result,csrf="x").decode()
        self.assertIn('value="99" required',html)
        self.assertIn("Nur Vorschlag",html)
        self.assertIn("Keine Ausführungsfreigabe",html)

    def test_ambiguous_already_bound_wrong_repo_and_stale_draft_not_suggested(self):
        for pulls,bound,decision in (
                ([pull(),pull(98,"pilot/work-task-issue-10-20261225")],(),"AMBIGUOUS_DRAFTS"),
                ([pull()],{99},"DRAFT_NOT_ELIGIBLE"),
                ([pull()],{pull()["head"]["ref"]},"DRAFT_NOT_ELIGIBLE"),
                ([pull() | {"draft":False}],(),"DRAFT_NOT_ELIGIBLE"),
                ([pull(99,"pilot/work-task-issue-100")],(),"NO_MATCHING_DRAFT")):
            with self.subTest(decision=decision):
                self.assertEqual(pilot.draft_hint(self.candidate(),pulls,bound=bound),
                                 {"decision":decision})
        for side in ("head","base"):
            wrong = pull()
            wrong[side]["repo"]["id"] = 1
            self.assertEqual(pilot.draft_hint(self.candidate(),[wrong])["decision"],
                             "DRAFT_NOT_ELIGIBLE")
        stale = pull()
        stale["base"]["sha"]="c"*40
        self.assertEqual(pilot.draft_hint(self.candidate(),[stale])["decision"],
                         "DRAFT_NOT_ELIGIBLE")

    def test_incomplete_or_duplicate_pull_snapshot_fails_closed(self):
        for pulls in ([pull(),pull()], [pull(n) for n in range(1,101)], [None]):
            with self.subTest(count=len(pulls)), self.assertRaises(pilot.PreparationBlocked):
                pilot.draft_hint(self.candidate(),pulls)

    def test_event_observation_without_claim_never_proves_missed_event(self):
        out = self.observe([self.trigger(),self.trigger(164,"pilot/work-development-trigger-48-r2-20261225"),
                            self.trigger(165,"pilot/work-development-trigger-480-20261225")])
        self.assertEqual(out["decision"],"EVENT_RECEIPT_UNCONFIRMED")
        self.assertEqual([x["pr"] for x in out["trigger_candidates"]],[162,164])
        self.assertEqual(out["work_run_status"],"UNKNOWN")
        self.assertIs(out["retry_authorized"],False)
        self.assertIs(out["execution_authorized"],False)
        self.assertEqual(out["provider_dispatch"],"NONE")
        html = view.work_event_page(out,"f"*32).decode()
        self.assertIn("Ereignisübernahme durch Work unbestätigt",html)
        self.assertIn("keine automatische Wiederholung",html)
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



class IssueRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("""CREATE TABLE jobs (
            id INTEGER PRIMARY KEY, kind TEXT, title TEXT, status TEXT, origin TEXT,
            source_ref TEXT UNIQUE, created TEXT, result TEXT,
            priority INTEGER DEFAULT 50, attempts INTEGER DEFAULT 0)""")

    def register(self, item=None, pr=None, form=None, **changes):
        item = issue() if item is None else item
        pr = pull() if pr is None else pr
        form = fields(item, pr["number"]) if form is None else form
        with self.conn:
            return pilot.register_issue(self.conn, form, item, pr,
                **({"current_base": BASE, "checked_base": BASE, "at": "now"} | changes))

    def race_registrations(self, pairs, *, reject=False):
        from contextlib import closing
        from threading import Barrier, Thread

        schema = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='jobs'").fetchone()[0]
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "owner.sqlite"
            with closing(sqlite3.connect(database)) as observer:
                observer.row_factory = sqlite3.Row
                observer.execute(schema)
                if reject:
                    observer.execute("""CREATE TRIGGER reject_binding BEFORE UPDATE ON jobs
                        BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
                observer.commit()
                ready = Barrier(2, timeout=5)
                results = [None, None]

                def worker(index, item, pr):
                    try:
                        with closing(sqlite3.connect(database, timeout=5)) as conn:
                            conn.row_factory = sqlite3.Row
                            form = fields(item, pr["number"])
                            ready.wait()
                            with conn:
                                request = pilot.register_issue(
                                    conn, form, item, pr, current_base=BASE,
                                    checked_base=BASE, at="now")
                            results[index] = request
                    except Exception as error:
                        results[index] = error

                threads = [Thread(target=worker, args=(i, item, pr), daemon=True)
                           for i, (item, pr) in enumerate(pairs)]
                with patch("subprocess.Popen", side_effect=AssertionError("dispatch")) as dispatch:
                    for thread in threads:
                        thread.start()
                    for thread in threads:
                        thread.join(timeout=12)
                    self.assertFalse(any(thread.is_alive() for thread in threads))
                    dispatch.assert_not_called()
                rows = observer.execute("SELECT * FROM jobs").fetchall()
                if reject:
                    self.assertEqual(rows, [])
                    for result in results:
                        self.assertIsInstance(result, sqlite3.IntegrityError)
                        self.assertIn("simulated failure", str(result))
                    return
                self.assertEqual(len(rows), 1, results)
                row = rows[0]
                self.assertEqual((row["origin"], row["kind"], row["status"], row["attempts"]),
                                 ("jocontrol", handoff.KIND, "paused", 0))
                record = json.loads(row["result"])
                self.assertIs(record["scope"]["execution_authorized"], False)
                self.assertNotIn("approval", record)
                self.assertNotIn(pilot.FIELD, record)
                binding = record["issue_binding"]
                winner = (binding["issue"], record["pr"], binding["work_branch"])
                candidates = [(item["number"], pr["number"], pr["head"]["ref"])
                              for item, pr in pairs]
                self.assertIn(winner, candidates)
                expected = pilot.issue_request_id(winner[0])
                self.assertEqual(row["source_ref"], handoff.PREFIX + expected)
                for candidate, result in zip(candidates, results):
                    if candidate == winner:
                        self.assertEqual(result, expected)
                    else:
                        self.assertIsInstance(result, pilot.PreparationBlocked)

    def test_concurrent_identical_registration_is_idempotent(self):
        self.race_registrations([(issue(), pull()), (issue(), pull())])

    def test_concurrent_issue_cannot_bind_two_prs(self):
        self.race_registrations([(issue(), pull()),
                                 (issue(), pull(100, "pilot/work-task-alternate"))])

    def test_concurrent_pr_cannot_bind_two_issues(self):
        self.race_registrations([(issue(), pull()), (issue(11), pull())])

    def test_concurrent_binding_failures_roll_back_both_inserts(self):
        self.race_registrations([(issue(), pull()), (issue(), pull())], reject=True)

    def test_registration_reuses_existing_paused_handoff_with_priority_and_monitor(self):
        item = issue(priority=70)
        with patch.object(handoff, "limited_gh", side_effect=AssertionError("no network in transaction")):
            req = self.register(item)
            self.assertEqual(self.register(item), req)
        row = handoff.load(self.conn, req)
        record = row["record"]
        self.assertEqual(row["status"], "paused")
        self.assertEqual(record["scope"]["paths"], ["tests/test_example.py"])
        self.assertEqual(record["scope"]["source_issue_id"], 99)
        self.assertEqual(record["issue_binding"]["issue"], 10)
        self.assertEqual(record["issue_binding"]["work_branch"], "pilot/work-task-issue-10")
        self.assertIs(record["scope"]["execution_authorized"], False)
        self.assertIs(record["monitor"], True)
        self.assertNotIn("approval", record)
        self.assertNotIn(pilot.FIELD, record)
        self.assertEqual(tuple(self.conn.execute("SELECT count(*),priority,attempts FROM jobs").fetchone()),
                         (1,70,0))
        self.assertEqual(pilot.registered_issue_numbers(self.conn, [item, issue(11)]), {10})
        self.assertEqual(preview([item, issue(11)], registered={10})["candidate"]["issue"], 11)

    def prepared_predecessor(self):
        import hashlib
        req = self.register()
        row = handoff.load(self.conn, req)
        record = row["record"]
        # Synthetic local approval audit; never an execution grant.
        record["approval"] = {
            "schema": pilot.approval.AUDIT_SCHEMA,
            "decision": pilot.approval.AUDIT_DECISION,
            "proposal_sha256": record["scope"]["proposal_sha256"],
            "request_id_digest": hashlib.sha256(req.encode("ascii")).hexdigest(),
            "approval_id_fingerprint": "a"*64, "checked_at": 1,
            **dict.fromkeys(("code_execution","provider_dispatch","hardware_action",
                             "production_deployment"),"NONE"),
        }
        with self.conn:
            self.conn.execute("UPDATE jobs SET result=? WHERE id=?",
                              (json.dumps(record),row["id"]))
        with self.conn:
            pilot.prepare_once(self.conn, request_id=req, current_pull=pull())
        self.conn.execute("ALTER TABLE jobs ADD COLUMN last_outcome TEXT")
        self.conn.execute("ALTER TABLE jobs ADD COLUMN finished TEXT")
        return req

    def complete_predecessor(self, req):
        row = handoff.load(self.conn, req)
        with self.conn:
            handoff.save(self.conn, row, {"head":"d"*40,"run":123,
                         "ci":"passed","checked":"now"}, "now")

    def test_real_owner_completion_unlocks_followup_without_grant(self):
        req = self.prepared_predecessor()
        item = issue(11, 90, depends_on=[10])
        items = [issue(), item]
        self.assertEqual(pilot.completed_issue_numbers(self.conn, items, current_base=BASE),set())
        self.complete_predecessor(req)
        done = pilot.completed_issue_numbers(self.conn, items, current_base=BASE)
        self.assertEqual(done,{10})
        registered = pilot.registered_issue_numbers(self.conn,items)
        next_item = preview(items,registered=registered,completed=done)["candidate"]
        self.assertEqual(next_item["issue"],11)
        new_pr = pull(100,"pilot/work-task-issue-11")
        form = {"issue":"11","pr":"100","scope_ack":"on",
                "selection_sha256":next_item["selection_sha256"]}
        new = self.register(item=item,pr=new_pr,form=form)
        row = handoff.load(self.conn,new)
        self.assertEqual(row["status"],"paused")
        self.assertEqual(row["record"]["issue_binding"]["depends_on"],[10])
        self.assertIs(row["record"]["scope"]["execution_authorized"],False)
        self.assertNotIn("approval",row["record"])
        self.assertNotIn(pilot.FIELD,row["record"])
        self.assertEqual(self.register(item=item,pr=new_pr,form=form),new)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM jobs").fetchone()[0],2)

    def test_completion_must_be_owned_and_exact(self):
        req = self.prepared_predecessor()
        item = issue(11,depends_on=[10])
        self.complete_predecessor(req)
        row = handoff.load(self.conn,req)
        valid = row["record"]
        self.assertEqual(pilot.completed_issue_numbers(self.conn,[item],current_base=BASE),{10})
        for mutate in (
                lambda r:r.pop("proof"),
                lambda r:r["proof"].update(ci="pending"),
                lambda r:r["proof"].update(head=r["parent"]),
                lambda r:r["proof"].update(run=True),
                lambda r:r["approval"].update(request_id_digest="0"*64),
                lambda r:r["issue_binding"].update(issue=12),
                lambda r:r[pilot.FIELD].update(work_pr=101),
                lambda r:r["scope"].update(paths=["tests/test_unbound.py"])):
            changed = copy.deepcopy(valid)
            mutate(changed)
            with self.conn:
                self.conn.execute("UPDATE jobs SET result=? WHERE id=?",
                                  (json.dumps(changed),row["id"]))
            self.assertEqual(pilot.completed_issue_numbers(self.conn,[item],current_base=BASE),set())
        with self.conn:
            self.conn.execute("UPDATE jobs SET result=?,origin='foreign' WHERE id=?",
                              (json.dumps(valid),row["id"]))
        self.assertEqual(pilot.completed_issue_numbers(self.conn,[item],current_base=BASE),set())

    def test_registration_rechecks_dependency_in_owner_transaction(self):
        req = self.prepared_predecessor()
        self.complete_predecessor(req)
        item = issue(11,depends_on=[10])
        ready = preview([item],completed={10})["candidate"]
        form = {"issue":"11","pr":"100","scope_ack":"on",
                "selection_sha256":ready["selection_sha256"]}
        # An owner change after preview cannot be treated as completion.
        with self.conn:
            self.conn.execute("UPDATE jobs SET status='paused'")
        with self.assertRaisesRegex(pilot.PreparationBlocked,"ISSUE_DEPENDENCIES_NOT_COMPLETED"):
            self.register(item=item,pr=pull(100,"pilot/work-task-issue-11"),form=form)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM jobs").fetchone()[0],1)

    def test_registered_issue_cannot_be_reassigned_even_after_completion(self):
        req = self.register()
        with self.conn:
            self.conn.execute("UPDATE jobs SET status='done'")
        with self.assertRaises(pilot.PreparationBlocked):
            self.register(pr=pull(100))
        with self.assertRaises(pilot.PreparationBlocked):
            self.register(item=issue(priority=90))
        self.assertEqual(self.register(), req)
        self.assertEqual(handoff.load(self.conn, req)["status"], "done")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_duplicate_pr_or_branch_refused_and_manual_route_cannot_reuse(self):
        self.register()
        for pr in (pull(), pull(100)):
            with self.assertRaises(pilot.PreparationBlocked):
                self.register(item=issue(11), pr=pr)
        manual = {"request_id": "c"*32, "title": "other", "pr": "99", "parent": "b"*40}
        with self.assertRaises(handoff.Conflict), self.conn:
            handoff.start(self.conn, manual, "now")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_existing_manual_pr_cannot_be_reassigned(self):
        with self.conn:
            handoff.start(self.conn, {"request_id":"c"*32, "title":"legacy",
                "pr":"99", "parent":"b"*40}, "now")
        with self.assertRaises(pilot.PreparationBlocked):
            self.register()
        self.assertEqual(self.conn.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_stale_selection_title_priority_scope_or_base_rejected(self):
        item = issue()
        form = fields(item)
        for changed in (issue(priority=90), issue(test_file="tests/test_other.py"),
                        item | {"title": "different"}, item | {"state": "closed"},
                        issue(base_sha="c"*40)):
            with self.subTest(changed=changed), self.assertRaises(pilot.PreparationBlocked):
                self.register(item=changed, form=form)
        with self.assertRaises(pilot.PreparationBlocked):
            self.register(form=form, checked_base="c"*40)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)

    def test_wrong_pr_identity_branch_and_scope_ack_rejected(self):
        for changed in (pull() | {"draft": False}, pull() | {"state": "closed"},
                        pull(branch="main"), pull() | {"user": {"id": 1, "login": "jo-reference-owner"}},
                        pull() | {"base": pull()["base"] | {"sha": "c"*40}},
                        pull() | {"head": pull()["head"] | {"repo": {"id":1, "full_name":handoff.REPO}}}):
            with self.subTest(changed=changed), self.assertRaises(pilot.PreparationBlocked):
                self.register(pr=changed)
        for changed in (fields(issue()) | {"scope_ack": "off"},
                        fields(issue()) | {"provider_dispatch": "yes"},
                        fields(issue()) | {"selection_sha256": "0"*64}):
            with self.assertRaises(pilot.PreparationBlocked):
                self.register(form=changed)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)

    def test_owner_rechecks_session_after_fixed_reads(self):
        branch = {"name":pilot.TARGET, "commit":{"sha":BASE}}
        item = issue()
        with patch.object(handoff, "_read", side_effect=[branch,item,pull(),branch]) as read, \
             patch.object(jotasks, "db", side_effect=AssertionError("revoked session")):
            with self.assertRaises(pilot.PreparationBlocked):
                jotasks.owner_register_work_issue(fields(item), session_check=lambda:False)
        self.assertEqual([x.args[1] for x in read.call_args_list],
            ["/branches/"+pilot.TARGET,"/issues/10","/pulls/99","/branches/"+pilot.TARGET])

    def test_atomic_rollback_if_registration_update_fails(self):
        self.conn.execute("""CREATE TRIGGER reject_binding BEFORE UPDATE ON jobs
                           BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.register()
        self.assertEqual(self.conn.execute("SELECT count(*) FROM jobs").fetchone()[0],0)


if __name__ == "__main__":
    unittest.main()
