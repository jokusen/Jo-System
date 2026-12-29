"""Existing manual Work source/CI observation, synthetic complete GET snapshots."""
import copy
import unittest

from JoTasks import jocontrol_software_scope as scope
try:
    from JoTasks import jocontrol_handoff as handoff
except ImportError:
    handoff=None

REPO="example/project"
ID="a"*32
PARENT="a"*40
HEAD="b"*40
BASE="c"*40
PR=7
BRANCH="pilot/work-task-issue-6"
CI_PATH=".github/workflows/regression.yml"


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(handoff,"public Work observation component missing")
        self.pins=handoff.ReviewPins(REPO,42,99,CI_PATH)
        self.repo={"id":42,"full_name":REPO}
        self.record={"request_id":ID,"pr":PR,"parent":PARENT,
                     "pr_base_sha":BASE,"pr_base_ref":"main","work_branch":BRANCH,
                     "scope":scope.from_form({"intent":"test_only","paths":"tests/test_example.py","scope_ack":"on"},
                                            pr=PR,parent=PARENT,repository=REPO)}
        self.pull={"number":PR,"state":"open","draft":True,
                   "head":{"repo":self.repo,"ref":BRANCH,"sha":HEAD},
                   "base":{"repo":self.repo,"ref":"main","sha":BASE}}
        self.commit={"sha":HEAD,"parents":[{"sha":PARENT}],
                     "commit":{"message":"Change\n\nJoTasks-Request: "+ID+
                                       "\nJoTasks-Scope: "+self.record["scope"]["proposal_sha256"]},
                     "files":[{"filename":"tests/test_example.py","status":"modified","patch":"@@ -1 +1 @@\n-a\n+b"}]}
        self.run={"id":100,"run_attempt":1,"event":"pull_request","workflow_id":99,"path":CI_PATH,
                  "head_sha":HEAD,"head_branch":BRANCH,"repository":self.repo,"head_repository":self.repo,
                  "pull_requests":[{"number":PR,"head":{"sha":HEAD,"ref":BRANCH,"repo":self.repo},
                                    "base":{"sha":BASE,"ref":"main","repo":self.repo}}],
                  "status":"completed","conclusion":"success"}
        self.pages=[self.run]
        self.calls=[]
        self.commit_complete=True
        self.list_complete=True
        self.pull_read=0
        self.changed_pull=None

    def read(self,repository,endpoint):
        self.assertEqual(repository,REPO)
        self.calls.append(endpoint)
        if endpoint=="/pulls/7":
            self.pull_read+=1
            return handoff.ReadSnapshot(self.changed_pull if self.changed_pull and self.pull_read>1 else self.pull,True)
        if endpoint=="/commits/"+HEAD:
            return handoff.ReadSnapshot(self.commit,self.commit_complete)
        if endpoint=="/actions/runs/100":
            return handoff.ReadSnapshot(self.run,True)
        if endpoint=="/actions/runs/101":
            return handoff.ReadSnapshot(self.pages[-1],True)
        if endpoint=="/actions/runs?head_sha="+HEAD+"&event=pull_request&per_page=50":
            return handoff.ReadSnapshot({"workflow_runs":self.pages,"total_count":len(self.pages)},self.list_complete)
        raise AssertionError("Unexpected endpoint "+endpoint)

    def proof(self):
        return handoff.evidence({"head":HEAD,"run":"100"},self.record,self.read,"2026-01-01",pins=self.pins)

    def test_exact_source_and_newest_workflow_observation_never_completion(self):
        result=self.proof()
        self.assertEqual((result["head"],result["run"],result["attempt"],result["ci"]),(HEAD,100,1,"passed"))
        self.assertFalse(result["completion_authorized"])
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(self.calls.count("/pulls/7"),2)

    def test_newer_failed_run_never_reuses_old_green(self):
        newer=copy.deepcopy(self.run);newer.update(id=101,conclusion="failure")
        self.pages=[self.run,newer]
        with self.assertRaises(handoff.Conflict):
            self.proof()
        auto=handoff.auto_evidence(self.record,self.read,"2026-01-01",pins=self.pins)
        self.assertEqual((auto["run"],auto["ci"],auto["diagnostic_code"]),(101,"failed","CI_CAUSE_UNKNOWN"))

    def test_changed_rerun_attempt_refused(self):
        self.pages=[self.run|{"run_attempt":2}]
        with self.assertRaises(handoff.Conflict):
            self.proof()

    def test_newer_unresolved_association_blocks_older_match(self):
        self.pages=[self.run,self.run|{"id":101,"pull_requests":[]}]
        with self.assertRaises(handoff.Conflict):
            self.proof()

    def test_older_unresolved_association_cannot_supersede_newest(self):
        self.pages=[self.run|{"id":99,"pull_requests":[]},self.run]
        self.assertEqual(self.proof()["ci"],"passed")

    def test_foreign_repository_run_and_wrong_head_ref_not_accepted(self):
        for change in ({"repository":{"id":43,"full_name":"other/project"}},
                       {"head_repository":{"id":43,"full_name":"other/project"}},
                       {"workflow_id":12},{"head_branch":"other"},
                       {"pull_requests":[{"number":PR,"head":{"sha":HEAD,"ref":BRANCH,"repo":{"id":43}},
                                          "base":{"sha":BASE,"ref":"main","repo":self.repo}}]}):
            old=self.run;self.run=old|change
            with self.assertRaises(handoff.Conflict):
                self.proof()
            self.run=old

    def test_request_marker_scope_and_complete_commit_file_list(self):
        old=copy.deepcopy(self.commit)
        for change in ("request","scope","foreign_file","parent"):
            self.commit=copy.deepcopy(old)
            if change=="request": self.commit["commit"]["message"]=self.commit["commit"]["message"].replace(ID,"f"*32)
            if change=="scope": self.commit["commit"]["message"]+="\nJoTasks-Scope: duplicate"
            if change=="foreign_file": self.commit["files"][0]["filename"]="private.env"
            if change=="parent": self.commit["parents"]=[{"sha":"f"*40}]
            with self.assertRaises(handoff.Conflict):
                self.proof()
        self.commit=old;self.commit_complete=False
        with self.assertRaises(handoff.Conflict):
            self.proof()

    def test_pr_changed_between_read_and_observation_refused(self):
        self.changed_pull=copy.deepcopy(self.pull)
        self.changed_pull["base"]["sha"]="f"*40
        with self.assertRaises(handoff.Conflict):
            self.proof()

    def test_incomplete_listing_never_proves_latest(self):
        self.list_complete=False
        with self.assertRaises(handoff.Conflict):
            self.proof()

    def test_source_only_receipt_waits_for_matching_ci(self):
        self.pages=[]
        result=handoff.auto_evidence(self.record,self.read,"2026-01-01",pins=self.pins)
        self.assertIsNone(result["run"])
        self.assertIsNone(result["attempt"])
        self.assertEqual(result["ci"],"pending")
        self.assertFalse(result["completion_authorized"])
        self.assertIn("/commits/"+HEAD,self.calls)

    def test_unscoped_or_forged_scope_not_observed(self):
        for record in ({k:v for k,v in self.record.items() if k!="scope"},
                       self.record|{"scope":self.record["scope"]|{"execution_authorized":True}}):
            with self.assertRaises((ValueError,handoff.Conflict)):
                handoff.auto_evidence(record,self.read,"2026-01-01",pins=self.pins)

if __name__=="__main__":
    unittest.main()
