"""Authenticated review UI and actual fixed read adapter, synthetic GETs only."""
import copy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import jotasks
import project_work_reader as reader
import project_work_binding as binding
import software_change_contract as contract
import test_development_forms as forms
import test_project_work_binding as fixtures


class ProjectReviewFormsTests(unittest.TestCase):
    def setUp(self):
        self.ui=forms.DevelopmentFormsTests("test_issue_preview_uses_existing_auth_csrf_rate_limit_and_never_queues")
        self.addCleanup(self.ui.doCleanups)
        self.ui.setUp()
        f=fixtures.ProjectWorkBindingTests("test_scope_and_capsule_ci_pins_are_non_authorizing")
        f.setUp()
        self.f=f
        e=f.evidence
        e["ci"]["id"]=reader.BASELINE_RUN
        for job in e["jobs"]:job["run_id"]=reader.BASELINE_RUN
        self.expected=f.binding()
        p=contract.JODATA_REVIEW
        self.responses={
            "/branches/main":e["branch_before"],
            "":e["repository"],
            "/commits/"+p["base_sha"]:e["commit"],
            "/git/trees/"+p["tree_sha"]+"?recursive=1":e["tree"],
            "/actions/runs/"+str(reader.BASELINE_RUN):e["ci"],
            "/actions/runs/"+str(reader.BASELINE_RUN)+"/attempts/1/jobs?per_page=100&page=1":
                {"total_count":2,"jobs":e["jobs"]},
            "/issues/"+str(f.issue["number"]):f.issue,
            "/pulls/"+str(f.pull["number"]):f.pull,
            "/commits/"+f.pull["head"]["sha"]:f.commit,
        }
        self.calls=[]
        self.original=reader.read_review
        self.csrf=self.ui.draft()["csrf"]
        self.form={"csrf":self.csrf,"issue":str(f.issue["number"]),"pr":str(f.pull["number"])}
        self.confirm=self.form|{"scope_ack":"on","scope_sha256":self.expected["scope_sha256"]}

    def transport(self, argv, **kwargs):
        self.assertEqual(argv[:6],["gh","api","--hostname","github.com","--method","GET"])
        self.assertEqual(len(argv),7)
        self.assertTrue(argv[-1].startswith("repos/jo-reference-owner/JoData"))
        self.assertEqual(kwargs["timeout"],6)
        self.assertFalse(kwargs["check"])
        endpoint=argv[-1].removeprefix("repos/jo-reference-owner/JoData")
        self.calls.append(endpoint)
        return SimpleNamespace(returncode=0,stdout=json.dumps(self.responses[endpoint]))

    def read(self,issue,pr):
        return self.original(issue,pr,transport=self.transport)

    def test_fixed_reader_rechecks_exact_snapshots(self):
        _,_,r=self.read(self.f.issue["number"],self.f.pull["number"])
        self.assertEqual(r,self.expected)
        self.assertEqual(len(self.calls),12)
        self.assertEqual(self.calls[0],self.calls[-1])
        self.assertEqual(self.calls.count("/issues/186"),2)
        self.assertEqual(self.calls.count("/pulls/187"),2)

    def test_authenticated_preview_register_and_no_dispatch(self):
        preview="/development/handoff/project-preview"
        register="/development/handoff/project-register"
        self.assertIn(preview,self.ui.request()[2])
        with patch.object(reader,"read_review",side_effect=self.read):
            status,_,page=self.ui.request(preview,self.form)
            self.assertEqual(status,200)
            self.assertIn(self.expected["scope_sha256"],page)
            self.assertIn("tests/test_duplicate_pages.py",page)
            self.assertIn(register,page)
            self.assertEqual(jotasks.list_jobs(),[])
            status,_,page=self.ui.request(register,self.confirm)
            self.assertEqual(status,200)
            self.assertIn("pausiert registriert",page)
        jobs=jotasks.list_jobs()
        self.assertEqual(len(jobs),1)
        self.assertEqual(jobs[0]["status"],"paused")
        self.assertFalse(jotasks.run_next())
        self.assertEqual(len(self.calls),24)
        status,_,page=self.ui.request()
        self.assertEqual(status,200)
        self.assertIn("Projektumfang registriert, kein Startrecht",page)
        self.assertIn("tests/test_duplicate_pages.py",page)
        self.assertNotIn(self.expected["source_ref"],page)
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET result='{}'")
        status,_,page=self.ui.request()
        self.assertEqual(status,200)
        self.assertIn("Projektprüfung nicht verifizierbar",page)


    def test_auth_origin_csrf_and_invalid_input_block_before_read(self):
        path="/development/handoff/project-preview"
        with patch.object(reader,"read_review") as read:
            self.assertEqual(self.ui.request(path,self.form,use_cookies=False)[0],401)
            self.assertEqual(self.ui.request(path,self.form,origin="https://foreign")[0],403)
            self.assertEqual(self.ui.request(path,self.form|{"csrf":"bad"})[0],403)
            for form in (self.form|{"repository":"other"},self.form|{"issue":"../1"},
                         self.form|{"pr":"187?x=1"},self.form|{"pr":"186"}):
                self.assertEqual(self.ui.request(path,form)[0],400)
            read.assert_not_called()
        self.assertEqual(jotasks.list_jobs(),[])

    def test_scope_and_session_changed_no_registration(self):
        path="/development/handoff/project-register"
        with patch.object(reader,"read_review",side_effect=self.read):
            self.assertEqual(self.ui.request(path,self.confirm|{"scope_sha256":"0"*64})[0],400)
            self.assertEqual(jotasks.list_jobs(),[])
        def revoked(*args):
            value=self.read(*args)
            jotasks.SESSIONS.clear()
            return value
        with patch.object(reader,"read_review",side_effect=revoked):
            self.assertEqual(self.ui.request(path,self.confirm)[0],401)
        self.assertEqual(jotasks.list_jobs(),[])

    def test_transport_failure_and_snapshot_drift_fail_closed(self):
        with self.assertRaises(OSError):
            self.original(186,187,transport=lambda *a,**k:
                          SimpleNamespace(returncode=1,stdout=""))
        def drift(argv,**kw):
            r=self.transport(argv,**kw)
            if self.calls.count("/pulls/187")==2 and argv[-1].endswith("/pulls/187"):
                value=json.loads(r.stdout);value["state"]="closed"
                r.stdout=json.dumps(value)
            return r
        with self.assertRaisesRegex(contract.ContractRejected,"PROJECT_SNAPSHOT_CHANGED"):
            self.original(186,187,transport=drift)

    def test_readonly_and_rate_limited(self):
        with patch.object(reader,"read_review") as read, \
             patch.object(jotasks,"_development_write_allowed",return_value=False):
            self.assertEqual(self.ui.request("/development/handoff/project-preview",self.form)[0],429)
            read.assert_not_called()
        self.assertEqual(jotasks.list_jobs(),[])


if __name__=="__main__":
    unittest.main()
