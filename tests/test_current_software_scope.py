"""Existing manual B0 scope form and single-commit observation."""
import copy
import unittest

from JoControl import software_change_contract as legacy
try:
    from JoTasks import jocontrol_software_scope as scope
except ImportError:
    scope=None

REPO="example/project"
PR=7
BASE="a"*40
HEAD="b"*40
FILES=["docs/example.md","docs/guide.md"]


def fields(intent="documentation_only",paths=FILES,ack="on"):
    return {"intent":intent,"paths":"\n".join(paths),"scope_ack":ack}


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(scope,"public manual scope adapter missing")
        self.value=scope.from_form(fields(),pr=PR,parent=BASE,repository=REPO)

    def commit(self):
        return {"sha":HEAD,"parents":[{"sha":BASE}],
                "commit":{"message":"Change\n\nJoTasks-Scope: "+self.value["proposal_sha256"]},
                "files":[{"filename":FILES[0],"status":"modified","patch":"@@ -1 +1 @@\n-old\n+new"}]}

    def require(self,commit=None,**changes):
        return scope.require_commit_scope(self.commit() if commit is None else commit,self.value,
               **({"pr":PR,"parent":BASE,"head":HEAD,"repository":REPO,"files_complete":True}|changes))

    def test_shared_contract_exact_digest_no_authority(self):
        proposal={"version":legacy.SCHEMA,"issue_id":PR,"repository":REPO,"base_sha":BASE,
                  "intent":"documentation_only","paths":sorted(FILES),"test_profile":legacy.TEST_PROFILE}
        existing=legacy.validate_proposal(proposal,expected_base_sha=BASE,expected_repository=REPO)
        self.assertEqual(self.value["proposal_sha256"],existing["proposal_sha256"])
        self.assertFalse(self.value["execution_authorized"])
        self.assertIsNone(self.require())

    def test_form_requires_ack_and_reuses_public_path_rules(self):
        for f in (fields(ack="yes"),fields(paths=["docs/../../secret.md"]),
                  fields(paths=["docs/A.md","docs/a.md"]),fields(intent="test_only",paths=["tests/setup.py"]),
                  fields()|{"provider":"codex"}):
            with self.assertRaises(scope.ScopeRejected):
                scope.from_form(f,pr=PR,parent=BASE,repository=REPO)

    def test_single_exact_head_parent_and_complete_files(self):
        for changes in ({"head":"c"*40},{"parent":"c"*40},{"pr":8},{"repository":"other/project"},
                        {"files_complete":False}):
            with self.assertRaises(scope.ScopeRejected):
                self.require(**changes)
        c=self.commit();c["parents"].append({"sha":"c"*40})
        with self.assertRaises(scope.ScopeRejected):self.require(c)

    def test_scope_trailer_and_exact_subset_only(self):
        self.assertIsNone(self.require())
        c=self.commit();c["commit"]["message"]+="\nJoTasks-Scope: "+self.value["proposal_sha256"]
        with self.assertRaises(scope.ScopeRejected):self.require(c)
        for changes in ({"filename":"private.env"},{"status":"deleted"},{"patch":""},
                        {"previous_filename":FILES[1]}):
            c=self.commit();c["files"][0].update(changes)
            with self.assertRaises(scope.ScopeRejected):self.require(c)

    def test_stored_scope_tampering(self):
        for changes in ({"execution_authorized":True},{"proposal_sha256":"0"*64},
                        {"source_issue_id":True},{"paths":list(reversed(self.value["paths"]))}):
            with self.assertRaises(scope.ScopeRejected):
                scope.revalidate(self.value|changes,pr=PR,parent=BASE,repository=REPO)

if __name__=="__main__":
    unittest.main()
