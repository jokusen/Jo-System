"""Non-authorizing preparation using temporary owner DB and Git objects."""
import copy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import jocontrol_handoff as handoff
import jocontrol_work_pilot as pilot
import test_jocontrol_owner_approval_b1c as owner_fixture
import jotasks

TOOL_DIR = Path(__file__).resolve().parents[1] / "ops/work_pilot"
with patch.object(sys, "path", [str(TOOL_DIR), *sys.path]):
    import prepare_handoff as planner
    import work_source_preflight as check

PARENT = "private_folder_fixture_123"
AUTO = "Automation_" + "a"*32
RUN = "12345678-abcd-4321-1234-123456789abc"
REQ = "b"*32


class OwnerPreparationTests(unittest.TestCase):
    def setUp(self):
        fixture = owner_fixture.B1cOwnerTests("test_pilot_preparation_is_nonexecuting_and_keeps_scope")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        from test_work_issue_preview import issue, fields, pull
        item = issue(test_file=planner.BASELINES[0])
        self.work = pull()
        with jotasks.db() as conn:
            self.req = pilot.register_issue(conn, fields(item), item, self.work,
                current_base="a"*40, checked_base="a"*40, at="now")
        receipt = fixture.issue(self.req)
        with jotasks.db() as conn:
            owner_fixture.b1c.consume_once(conn, request_id=self.req, private_receipt=receipt,
                trusted_key=owner_fixture.KEY, trusted_now=owner_fixture.NOW,
                trusted_operator_id=owner_fixture.b1b.OPERATOR_ID, current_pull=self.work)
        with jotasks.db() as conn:
            self.prepared = pilot.prepare_once(conn, request_id=self.req, current_pull=self.work)
        self.trigger = pull(162, "pilot/work-development-trigger-" +
                           str(self.prepared["job_id"]) + "-20261225")
        self.trigger["title"] = "JoTasks – Entwicklungspilot"
        self.trigger["created_at"] = "2026-12-25T20:20:00Z"
        self.db = jotasks.DB
        self.base = self.prepared["base_sha"]
        self.head = self.prepared["expected_head_sha"]
        self.tree = "c"*40
        self.reads = []
        self.endpoints = {
            "/branches/"+pilot.TARGET: {"name":pilot.TARGET,"commit":{"sha":self.base}},
            "/pulls/"+str(self.prepared["work_pr"]): self.work,
            pilot.PULLS_ENDPOINT: [self.work],
            "/git/matching-refs/heads/"+self.prepared["claim_branch"]: [],
            "/commits/"+self.head: {"sha":self.head,"commit":{"tree":{"sha":self.tree}}},
        }

    def gh(self,*args):
        self.assertEqual(args[:3],("api","--hostname","github.com"))
        self.assertTrue(args[3].startswith("repos/"+handoff.REPO+"/"))
        endpoint=args[3][len("repos/"+handoff.REPO):]
        self.reads.append(endpoint)
        return SimpleNamespace(returncode=0,stdout=json.dumps(self.endpoints[endpoint]))

    def test_owner_snapshot_is_read_only_and_exact(self):
        before=self.db.read_bytes()
        self.assertEqual(planner.snapshot(self.db,self.req,self.gh),
                         {"preparation":self.prepared,"tree":self.tree})
        self.assertEqual(self.db.read_bytes(),before)
        self.assertEqual(self.reads.count("/pulls/"+str(self.prepared["work_pr"])),2)

    def test_claim_trigger_head_and_base_drift_refused(self):
        original=copy.deepcopy(self.endpoints)
        ref="/git/matching-refs/heads/"+self.prepared["claim_branch"]
        for endpoint,value,reason in (
            (ref,[{"ref":"refs/heads/"+self.prepared["claim_branch"],
                   "object":{"type":"commit","sha":self.head}}],"WORK_ALREADY_OBSERVED_OR_CHANGED"),
            (pilot.PULLS_ENDPOINT,[self.work,self.trigger],"WORK_ALREADY_OBSERVED_OR_CHANGED"),
            ("/pulls/"+str(self.prepared["work_pr"]),self.work|{"head":self.work["head"]|{"sha":"d"*40}},"WORK_ALREADY_OBSERVED_OR_CHANGED"),
            ("/branches/"+pilot.TARGET,{"name":pilot.TARGET,"commit":{"sha":"d"*40}},"TARGET_BASE_CHANGED"),
            ("/commits/"+self.head,{"sha":"d"*40,"commit":{"tree":{"sha":self.tree}}},"SOURCE_COMMIT_UNVERIFIED"),
        ):
            with self.subTest(endpoint=endpoint):
                self.endpoints=copy.deepcopy(original)
                self.endpoints[endpoint]=value
                with self.assertRaisesRegex(pilot.PreparationBlocked,reason):
                    planner.snapshot(self.db,self.req,self.gh)

    def test_done_attempted_or_wrong_origin_not_exportable(self):
        with sqlite3.connect(self.db) as c:
            for column,value,restore in (("status","done","paused"),("attempts",1,0),
                                        ("origin","github","jocontrol")):
                c.execute(f"UPDATE jobs SET {column}=? WHERE id=?",(value,self.prepared["job_id"]))
                c.commit()
                with self.assertRaisesRegex(pilot.PreparationBlocked,"OWNER_NOT_ELIGIBLE"):
                    planner.load_prepared(self.db,self.req)
                c.execute(f"UPDATE jobs SET {column}=? WHERE id=?",(restore,self.prepared["job_id"]))
                c.commit()

    def test_no_scope_audit_or_duplicate_json_refused(self):
        with sqlite3.connect(self.db) as c:
            original=c.execute("SELECT result FROM jobs WHERE id=?",(self.prepared["job_id"],)).fetchone()[0]
            r=json.loads(original);r.pop("approval")
            c.execute("UPDATE jobs SET result=? WHERE id=?",(json.dumps(r),self.prepared["job_id"]))
            c.commit()
            with self.assertRaisesRegex(pilot.PreparationBlocked,"OWNER_PREPARATION_REQUIRED"):
                planner.load_prepared(self.db,self.req)
            c.execute("UPDATE jobs SET result=? WHERE id=?",(original[:-1]+',"monitor":true}',self.prepared["job_id"]))
            c.commit()
            with self.assertRaisesRegex(ValueError,"DUPLICATE_KEY"):
                planner.load_prepared(self.db,self.req)


class HandoffPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.root=Path(self.tmp)
        self.repo=self.root/"repo";self.repo.mkdir()
        self.git("init","-q")
        self.git("config","user.name","Test")
        self.git("config","user.email","test@example.invalid")
        for path,raw in {
            "jotasks.py":"def _github_sync_create_schema(): pass\n",
            planner.BASELINES[0]:"import unittest\nclass A(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): pass\n",
            planner.BASELINES[1]:"import unittest\nclass B(unittest.TestCase):\n    def test_c(self): pass\n",
        }.items():
            f=self.repo/path;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(raw)
        self.git("add",".");self.git("commit","-qm","fixture")
        self.head=self.git("rev-parse","HEAD");self.tree=self.git("rev-parse","HEAD^{tree}")
        self.prepared={"schema":pilot.SCHEMA,**{"decision":pilot.DECISION,
            "execution_authorized":False,"provider_dispatch":"NONE"},
            "repository":handoff.REPO,"job_id":51,"request_id":REQ,"work_pr":100,
            "work_branch":"pilot/work-task-issue-100","target_branch":pilot.TARGET,
            "base_sha":"a"*40,"expected_head_sha":self.head,"scope_sha256":"b"*64,
            "allowed_test_file":planner.BASELINES[0],"test_profile":"jotasks-stdlib-simulated",
            "claim_branch":"pilot/work-claim-"+REQ}
        self.snap={"preparation":self.prepared,"tree":self.tree}
        self.out=self.root/"plan"
        self.branch="pilot/work-development-trigger-51-20261226"
        self.trigger_head="d"*40
        self.trigger_ref="/git/matching-refs/heads/pilot/work-development-trigger-51-"
        self.query="/pulls?"+urlencode({"state":"all","head":"jo-reference-owner:"+self.branch,"per_page":2,"page":1})
        self.endpoints={
            self.trigger_ref:[{"ref":"refs/heads/"+self.branch,"object":{"type":"commit","sha":self.trigger_head}}],
            "/commits/"+self.trigger_head:{"sha":self.trigger_head,"parents":[{"sha":"a"*40}],
              "files":[{"filename":"docs/work-pilot/trigger-51-20261226.md","status":"added","deletions":0}]},
            self.query:[],
        }

    def git(self,*args):
        return subprocess.check_output(["git","-C",str(self.repo),*args],text=True).strip()

    def gh(self,*args):
        endpoint=args[3][len("repos/"+handoff.REPO):]
        return SimpleNamespace(returncode=0,stdout=json.dumps(self.endpoints[endpoint]))

    def prepare(self):
        with patch.object(planner,"snapshot",return_value=self.snap):
            p=planner.prepare(None,REQ,self.repo,self.out,PARENT,self.gh)
        self.source=p["source"]
        self.readback=self.root/"drive-download.zip"
        self.readback.write_bytes((self.out/"source.zip").read_bytes())
        self.metadata={"id":"drive_file_fixture_123","title":self.source["drive_filename"],
                       "shared":False,"parent_ids":[PARENT],
                       "sha256_checksum":self.source["archive_sha256"],
                       "size":str(self.source["capsule_bytes"]),
                       "permissions":[{"type":"user","role":"owner"}]}
        return p

    def bind(self,metadata=None,readback=None):
        with patch.object(planner,"snapshot",return_value=self.snap):
            return planner.bind(None,REQ,self.out,self.metadata if metadata is None else metadata,
                self.readback if readback is None else readback,self.branch,AUTO,RUN,PARENT,self.gh)

    def test_full_two_phase_configuration_never_grants(self):
        p=self.prepare()
        self.assertEqual(p["source"]["expected_tests"],3)
        self.assertFalse(p["execution_authorized"])
        self.assertEqual(p["baseline_status"],"NOT_EXECUTED")
        self.assertFalse((self.out/"CONFIGURATION.json").exists())
        result=self.bind()
        self.assertEqual(result["preparation"],self.prepared)
        self.assertEqual(result["source"],p["source"])
        self.assertEqual(result["event"]["head"],self.trigger_head)
        self.assertIsNone(result["event"]["pr"])
        self.assertEqual(result["native"]["status"],"NOT_CHECKED")
        text=result["review_prompt"]
        self.assertTrue(text.startswith("STOP – ENTWURF, KEINE AUSFÜHRUNGSFREIGABE"))
        for pin in (self.head,self.tree,self.trigger_head,self.source["archive_sha256"],
                    self.source["launcher_sha256"],REQ,"b"*64,self.branch,
                    self.metadata["id"],AUTO,RUN,"--expected-tests 3"):
            self.assertIn(pin,text)
        self.assertIn("NICHT FREIGEGEBEN",text)
        self.assertIn("SEPARAT GEPRÜFTE AUFGABE",text)

        self.assertEqual(result["trailers"]["JoTasks-Scope"],"b"*64)
        self.assertFalse(result["execution_authorized"])
        self.assertFalse(result["retry_authorized"])
        self.assertEqual(result["provider_dispatch"],"NONE")
        self.assertEqual(planner.read_json(self.out/"CONFIGURATION.json"),result)
        self.assertEqual((self.out/"CONFIGURATION.json").stat().st_mode&0o777,0o600)
        with self.assertRaises(FileExistsError):
            self.bind()

    def test_readback_contract_separates_parent_and_verified_delivery(self):
        self.prepare()
        result=self.bind()
        c=result["delivery_contract"]
        self.assertEqual(c["schema"],"jotasks-work-delivery-readback-v1")
        self.assertFalse(c["execution_authorized"])
        self.assertEqual(c["before_ref_update"],{"work_head":self.head,
            "commit_parent":self.head,"max_ref_updates":1,"force":False})
        immutable=c["immutable"]
        self.assertEqual(immutable["claim_head"],self.head)
        self.assertEqual(immutable["trigger_head"],self.trigger_head)
        self.assertEqual(immutable["base_sha"],self.prepared["base_sha"])
        self.assertEqual(immutable["work_pr"],self.prepared["work_pr"])
        self.assertEqual(immutable["request_id"],REQ)
        self.assertEqual(immutable["scope_sha256"],self.prepared["scope_sha256"])
        after=c["after_ref_update"]
        self.assertEqual(after["work_head"],"EXACT_PREVIOUSLY_VERIFIED_NEW_COMMIT_SHA")
        self.assertTrue(after["read_only"])
        self.assertTrue(after["expected_old_head_is_not_success"])
        self.assertFalse(after["write_retry"])
        self.assertEqual(after["max_additional_readback_rounds"],1)
        self.assertEqual(after["additional_readback_only"],
            "STALE_OLD_HEAD_WITH_ALL_OTHER_PINS_UNCHANGED")
        self.assertEqual(after["unknown_write_outcome"],"STOP_OWNER_READ_ONLY_RECONCILIATION")
        self.assertEqual(after["ci_acceptance"],"EXISTING_OWNER_EXACT_EVIDENCE")
        prompt=result["review_prompt"]
        for phrase in ("auf H1 prüfen, NICHT auf H0",
                       "niemals später aus dem Branch-Head ableiten",
                       "Claim bleibt auf H0",
                       "Kein erneutes update_ref",
                       "konkretes fehlgeschlagenes",
                       "pending CI ist kein Fehler"):
            self.assertIn(phrase,prompt)

    def test_cleanup_contract_does_not_authorize_remote_deletion_or_resume(self):
        self.prepare()
        result=self.bind()
        c=result["delivery_contract"]["cleanup"]
        self.assertEqual(c["scope"],"ONLY_RUN_OWNED_PRIVATE_TEMPORARY_DIRECTORY")
        self.assertTrue(c["on_all_normal_exits_including_stop"])
        self.assertTrue(c["never_remove_claim_or_remote_state"])
        self.assertEqual(c["unverified"],"REPORT_UNCONFIRMED")
        prompt=result["review_prompt"]
        self.assertIn("im finally nur diesen eigenen",prompt)
        self.assertIn("CLEANUP_UNCONFIRMED",prompt)
        self.assertIn("niemals nach bestätigter Ref-Aktualisierung",prompt)
        self.assertFalse(result["execution_authorized"])
        self.assertFalse(result["retry_authorized"])

    def test_preparation_drift_before_publication(self):
        changed=self.snap|{"tree":"f"*40}
        with patch.object(planner,"snapshot",side_effect=[self.snap,changed]):
            with self.assertRaisesRegex(pilot.PreparationBlocked,"PREPARATION_CHANGED"):
                planner.prepare(None,REQ,self.repo,self.out,PARENT,self.gh)
        self.assertFalse(self.out.exists())

    def test_shared_wrong_parent_digest_length_or_owner_refused(self):
        self.prepare()
        for change in ({"shared":True},{"parent_ids":["elsewhere"]},
                       {"sha256_checksum":"f"*64},{"size":"1"},
                       {"permissions":[{"type":"anyone","role":"reader"}]},
                       {"permissions":[{"type":"user","role":"owner"},{"type":"user","role":"reader"}]},
                       {"title":"other.zip"}):
            with self.subTest(change=change):
                with self.assertRaises(pilot.PreparationBlocked):
                    self.bind(self.metadata|change)
                self.assertFalse((self.out/"CONFIGURATION.json").exists())

    def test_same_file_and_damaged_drive_bytes_refused(self):
        self.prepare()
        with self.assertRaisesRegex(pilot.PreparationBlocked,"INDEPENDENT_READBACK_REQUIRED"):
            self.bind(readback=self.out/"source.zip")
        self.readback.write_bytes(b"partial")
        with self.assertRaisesRegex(pilot.PreparationBlocked,"DRIVE_BYTES_MISMATCH"):
            self.bind()
        self.assertFalse((self.out/"CONFIGURATION.json").exists())

    def test_tampered_plan_or_package_refused(self):
        self.prepare()
        original=(self.out/"PREPARATION.json").read_bytes()
        p=json.loads(original);p["execution_authorized"]=True
        (self.out/"PREPARATION.json").write_text(json.dumps(p))
        with self.assertRaisesRegex(pilot.PreparationBlocked,"PLAN_OR_SOURCE_CHANGED"):
            self.bind()
        (self.out/"PREPARATION.json").write_bytes(original)
        (self.out/"source.zip").write_bytes(b"partial")
        with self.assertRaises((ValueError, __import__("zipfile").BadZipFile)):
            self.bind()
        self.assertFalse((self.out/"CONFIGURATION.json").exists())

    def test_trigger_replay_wrong_parent_and_extra_refs_refused(self):
        self.prepare()
        original=copy.deepcopy(self.endpoints)
        for key,value in ((self.query,[{"number":101,"state":"closed"}]),
            (self.trigger_ref,original[self.trigger_ref]*2),
            ("/commits/"+self.trigger_head,original["/commits/"+self.trigger_head]|{"parents":[{"sha":"c"*40}]}),
            ("/commits/"+self.trigger_head,original["/commits/"+self.trigger_head]|{"files":[]})):
            self.endpoints=copy.deepcopy(original);self.endpoints[key]=value
            with self.assertRaises(pilot.PreparationBlocked):
                self.bind()
        self.assertFalse((self.out/"CONFIGURATION.json").exists())

    def test_bind_rechecks_owner_after_transport(self):
        self.prepare()
        changed=self.snap|{"tree":"f"*40}
        with patch.object(planner,"snapshot",side_effect=[self.snap,changed]):
            with self.assertRaisesRegex(pilot.PreparationBlocked,"PREPARATION_CHANGED"):
                planner.bind(None,REQ,self.out,self.metadata,self.readback,self.branch,AUTO,RUN,PARENT,self.gh)
        self.assertFalse((self.out/"CONFIGURATION.json").exists())

    def test_dynamic_baseline_rejected_before_publication(self):
        f=self.repo/planner.BASELINES[0]
        f.write_text(f.read_text()+"\ndef load_tests(loader, tests, pattern): return tests\n")
        self.git("add",".");self.git("commit","-qm","dynamic")
        self.snap={"preparation":self.prepared|{"expected_head_sha":self.git("rev-parse","HEAD")},
                   "tree":self.git("rev-parse","HEAD^{tree}")}
        with patch.object(planner,"snapshot",return_value=self.snap):
            with self.assertRaisesRegex(pilot.PreparationBlocked,"DYNAMIC_BASELINE"):
                planner.prepare(None,REQ,self.repo,self.out,PARENT,self.gh)
        self.assertFalse(self.out.exists())

    def test_extra_suite_planned_count_and_prompt_bound_to_authorized_file(self):
        extra=check.EXTRA_BASELINES[0]
        f=self.repo/extra
        f.write_text("import unittest\nclass C(unittest.TestCase):\n    def test_x(self): pass\n")
        self.git("add",".");self.git("commit","-qm","extra")
        self.head=self.git("rev-parse","HEAD");self.tree=self.git("rev-parse","HEAD^{tree}")
        self.prepared=self.prepared|{"expected_head_sha":self.head,"allowed_test_file":extra}
        self.snap={"preparation":self.prepared,"tree":self.tree}
        p=self.prepare()
        self.assertEqual(p["source"]["expected_tests"],4)
        self.assertEqual(p["source"]["baseline_files"],list(check.CORE_BASELINES)+[extra])
        result=self.bind()
        self.assertIn("--expected-tests 4 --test-file "+extra,result["review_prompt"])
        self.assertFalse(result["execution_authorized"])

    def test_missing_or_unreviewed_extra_cannot_prepare(self):
        for file in (check.EXTRA_BASELINES[0],"tests/test_unreviewed.py"):
            self.snap={"preparation":self.prepared|{"allowed_test_file":file},"tree":self.tree}
            with patch.object(planner,"snapshot",return_value=self.snap):
                with self.assertRaises((ValueError,planner.pilot.PreparationBlocked)):
                    planner.prepare(None,REQ,self.repo,self.out,PARENT,self.gh)
            self.assertFalse(self.out.exists())


if __name__=="__main__":
    unittest.main()
