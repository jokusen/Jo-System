"""Existing owner preparation and native JSON candidate intake; no provider call."""
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import antigravity_provider as a
import jocontrol_work_pilot as pilot

OLD = """import unittest

class SourceCapsuleTests(unittest.TestCase):
    def test_existing(self):
        self.assertTrue(True)

if __name__ == "__main__":
    unittest.main()
"""
METHOD = "    def test_new(self):\n        self.assertEqual(1, 1)"
RESPONSE = "```python\n"+METHOD+"\n```"
REQ = pilot.issue_request_id(205)

class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.repo = Path(self.tmp)/"repo"
        self.repo.mkdir()
        def git(*args):
            return subprocess.check_output(["git","-C",str(self.repo),*args],text=True).strip()
        git("init","-q")
        git("config","user.name","Test fixture")
        git("config","user.email","fixture@example.invalid")
        allowed = "tests/test_work_source_capsule.py"
        for name, content in {
            allowed: OLD,
            "docs/work-pilot/issue-205.md": "Synthetic test task.",
            "ops/work_pilot/work_source_preflight.py": "# public source\n",
            "ops/work_pilot/build_source_capsule.py": "# public builder\n",
            "jotasks.py": "def _github_sync_create_schema(): pass\n",
            a.handoff.BASELINES[0]: "import unittest\nclass A(unittest.TestCase):\n    def test_a(self): pass\n",
            a.handoff.BASELINES[1]: "import unittest\nclass B(unittest.TestCase):\n    def test_b(self): pass\n",
        }.items():
            f=self.repo/name
            f.parent.mkdir(parents=True,exist_ok=True)
            f.write_text(content)
        git("add",".");git("commit","-qm","fixture")
        head=git("rev-parse","HEAD");tree=git("rev-parse","HEAD^{tree}")
        p={"schema":pilot.SCHEMA,"decision":pilot.DECISION,
           "execution_authorized":False,"provider_dispatch":"NONE",
           "repository":"jo-reference-owner/JoTasks","job_id":51,"request_id":REQ,"work_pr":207,
           "work_branch":"pilot/work-task-issue-205-20261227","target_branch":pilot.TARGET,
           "base_sha":"a"*40,"expected_head_sha":head,"scope_sha256":"b"*64,
           "allowed_test_file":allowed,"test_profile":"jotasks-stdlib-simulated",
           "claim_branch":"pilot/work-claim-"+REQ}
        self.snap={"preparation":p,"tree":tree}
        self.archive=Path(self.tmp)/"source.zip"
        a.handoff.builder.build(self.repo,head,tree,self.archive)

    def prepare(self):
        with patch.object(a.handoff,"snapshot",return_value=self.snap) as snap:
            r=a.prepare(None,REQ,self.archive)
            self.assertEqual(snap.call_count,2)
        return r

    def reply(self, **changes):
        return json.dumps({"status":"SUCCESS","conversation_id":"12345678-abcd-4321-1234-123456789abc",
                           "response":RESPONSE, "num_turns":1} | changes).encode()

    def test_exact_owner_source_to_cli_and_candidate(self):
        r=self.prepare()
        self.assertFalse(r["execution_authorized"])
        self.assertIn("Synthetic test task.",r["prompt"])
        self.assertIn(OLD,r["prompt"])
        args=a.argv(r,Path("/opt/example/agy"))
        self.assertNotIn("--dangerously-skip-permissions",args)
        self.assertNotIn("--disable-slash-commands",args)
        self.assertNotIn("--json-schema",args)
        settings=json.loads(args[args.index("--settings")+1])
        self.assertIs(settings["useG1Credits"],False)
        self.assertIn("command(*)",settings["permissions"]["deny"])
        v=a.candidate(r,returncode=0,stdout=self.reply(),stderr=b"")
        self.assertEqual(v["request_id"],REQ)
        self.assertEqual(v["scope_sha256"],"b"*64)
        self.assertEqual(v["path"],r["preparation"]["allowed_test_file"])
        self.assertEqual(v["methods"],["test_new"])
        self.assertEqual(v["content"].replace("\n"+METHOD+"\n","",1),OLD)
        self.assertEqual(v["functional_tests"],"NOT_RUN")
        self.assertFalse(v["completion_authorized"])

    def test_stale_owner_or_wrong_issue_or_capsule_rejected(self):
        with patch.object(a.handoff,"snapshot",side_effect=[self.snap,self.snap|{"tree":"f"*40}]):
            with self.assertRaisesRegex(ValueError,"ANTIGRAVITY_OWNER_CHANGED"):
                a.prepare(None,REQ,self.archive)
        with patch.object(a.handoff,"snapshot",return_value=self.snap):
            with self.assertRaisesRegex(ValueError,"ANTIGRAVITY_ISSUE_BINDING"):
                a.prepare(None,"c"*32,self.archive)
        self.archive.write_bytes(b"invalid")
        with patch.object(a.handoff,"snapshot",return_value=self.snap):
            with self.assertRaises((ValueError,a.zipfile.BadZipFile)):
                a.prepare(None,REQ,self.archive)

    def test_invalid_result_or_warning_not_candidate(self):
        r=self.prepare()
        for result in (self.reply(status="ERROR"),self.reply(conversation_id=""),
                       self.reply(structured_output={"irrelevant":True}),
                       self.reply(response="I did it"),b'{"status":"SUCCESS","status":"SUCCESS"}'):
            with self.subTest(result=result), self.assertRaises(ValueError):
                a.candidate(r,returncode=0,stdout=result,stderr=b"")
        for code,err in ((1,b""),(0,b"warning")):
            with self.assertRaises(ValueError):
                a.candidate(r,returncode=code,stdout=self.reply(),stderr=err)

    def test_no_scope_widening_or_existing_test_replacement(self):
        r=self.prepare()
        for method in (
                "    def test_existing(self): pass",
                "    @property\n    def test_new(self): pass",
                "    def helper(self): pass",
                "    def test_new(self, other): pass",
                "    def test_new(self):\n        import os",
                "    def test_new(self): pass\nother = 1",
                METHOD+"\n"+METHOD):
            with self.subTest(method=method),self.assertRaises(ValueError):
                a.candidate(r,returncode=0,
                    stdout=self.reply(response="```python\n"+method+"\n```"),stderr=b"")

    def test_native_candidate_uses_exact_existing_isolated_launcher(self):
        r=self.prepare()
        result=a.candidate(r,returncode=0,stdout=self.reply(),stderr=b"")
        target=Path(self.tmp)/"candidate.py"
        target.write_text(result["content"])
        args=a.preflight_argv(r,self.archive,target,result)
        self.assertEqual(args[:2],["/usr/bin/python3","-ISB"])
        self.assertEqual(args[args.index("--expected-tests")+1],"3")
        self.assertEqual(args[args.index("--candidate-tests")+1],"4")
        self.assertEqual(args[args.index("--test-file")+1],r["preparation"]["allowed_test_file"])
        for key in ("request_sha256","request_id","scope_sha256","parent_sha","path",
                    "archive_sha256","tree","task_sha256","source_sha256"):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError,"ANTIGRAVITY_CANDIDATE_BINDING"):
                    a.preflight_argv(r,self.archive,target,result|{key:"invalid"})

    def test_expected_tree_matches_actual_git_tree_with_only_the_candidate(self):
        request=self.prepare()
        result=a.candidate(request,returncode=0,stdout=self.reply(),stderr=b"")
        expected=a.expected_delivery_tree(request,self.archive,result)
        def git(*args):
            return subprocess.check_output(["git","-C",str(self.repo),*args],text=True).strip()
        (self.repo/result["path"]).write_text(result["content"])
        git("add",result["path"])
        self.assertEqual(expected,git("write-tree"))
        # Even with identical approved test bytes, a second change is a
        # different complete Git tree.
        (self.repo/"jotasks.py").write_text("# unrelated change")
        git("add","jotasks.py")
        self.assertNotEqual(expected,git("write-tree"))
        changed=result|{"content":result["content"].replace("assertTrue(True)","assertTrue(False)")}
        changed["source_sha256"]=a.digest(changed["content"].encode())
        with self.assertRaises(ValueError):
            a.expected_delivery_tree(request,self.archive,changed)
        with self.assertRaisesRegex(ValueError,"ANTIGRAVITY_CANDIDATE_METHODS_CHANGED"):
            a.expected_delivery_tree(request,self.archive,result|{"methods":["test_wrong"]})
        self.archive.write_bytes(self.archive.read_bytes()+b"unexpected")
        with self.assertRaisesRegex(ValueError,"ANTIGRAVITY_ARCHIVE_CHANGED"):
            a.expected_delivery_tree(request,self.archive,result)

    def test_owner_delivery_evidence_reconstructs_native_bytes_and_checks_full_tree(self):
        import jotasks
        import jocontrol_handoff as handoff
        from jocontrol_software_scope import from_form
        from types import SimpleNamespace
        p=self.snap["preparation"]
        scope=from_form({"intent":"test_only","paths":p["allowed_test_file"],"scope_ack":"on"},
                        pr=p["work_pr"],parent=p["expected_head_sha"])
        p["scope_sha256"]=scope["proposal_sha256"]
        request=self.prepare()
        stdout=self.reply()
        candidate=a.candidate(request,returncode=0,stdout=stdout,stderr=b"")
        expected=a.expected_delivery_tree(request,self.archive,candidate)
        head="c"*40
        repo={"full_name":p["repository"]}
        pull={"number":207,"state":"open","draft":True,
              "head":{"sha":head,"ref":p["work_branch"],"repo":repo},
              "base":{"sha":p["base_sha"],"ref":p["target_branch"],"repo":repo}}
        commit={"sha":head,"parents":[{"sha":p["expected_head_sha"]}],
                "commit":{"tree":{"sha":expected},
                          "message":"Delivery\n\nJoTasks-Request: "+REQ+"\nJoTasks-Scope: "+p["scope_sha256"]},
                "files":[{"filename":p["allowed_test_file"],"status":"modified","patch":"+test"}]}
        run={"id":123,"event":"pull_request","workflow_id":990000000002,
             "path":".github/workflows/regression.yml","head_sha":head,
             "pull_requests":[{"number":207,"head":{"sha":head}}],
             "run_attempt":1,"status":"completed","conclusion":"success"}
        initial={"sha":p["expected_head_sha"],"commit":{"tree":{"sha":request["tree"]}}}
        listing={"total_count":1,"workflow_runs":[run]}
        responses={"/commits/"+p["expected_head_sha"]:initial,
                   "/pulls/207":pull,"/commits/"+head:commit,
                   "/actions/runs/123":run,
                   "/actions/runs?head_sha="+head+"&event=pull_request&per_page=50":listing}
        def gh(*args):
            self.assertEqual(args[:3],("api","--hostname","github.com"))
            return SimpleNamespace(returncode=0,
                stdout=json.dumps(responses[args[3].removeprefix("repos/jo-reference-owner/JoTasks")]))
        def observe():
            with patch.object(a.handoff,"load_prepared",return_value=p), \
                 patch.object(handoff,"limited_gh",side_effect=gh), \
                 patch.object(jotasks,"db",side_effect=AssertionError("no write")):
                return jotasks.owner_observe_antigravity_delivery(
                    request,self.archive,returncode=0,stdout=stdout,stderr=b"")
        evidence=observe()
        self.assertEqual(evidence["proof"]["ci"],"passed")
        self.assertEqual(evidence["expected_tree"],expected)
        self.assertEqual(evidence["source_sha256"],candidate["source_sha256"])
        self.assertEqual(evidence["functional_tests"],"NOT_ATTESTED_HERE")
        self.assertFalse(evidence["completion_authorized"])
        # Green CI and valid trailers, but different delivered source.
        commit["commit"]["tree"]["sha"]="e"*40
        with self.assertRaises(handoff.Conflict):observe()
        # Interim source receipt also must not accept the wrong tree.
        listing.update(total_count=0,workflow_runs=[])
        with self.assertRaises(handoff.Conflict):observe()
        commit["commit"]["tree"]["sha"]=expected
        self.assertEqual(observe()["proof"]["ci"],"pending")
        listing.update(total_count=1,workflow_runs=[run])
        pull["head"]["ref"]="pilot/work-task-other"
        with self.assertRaises(handoff.Conflict):observe()
        pull["head"]["ref"]=p["work_branch"]
        with patch.object(a.handoff,"load_prepared",side_effect=[p,p|{"work_pr":208}]):
            with self.assertRaisesRegex(ValueError,"ANTIGRAVITY_OWNER_CHANGED"):
                a.delivery_evidence(None,request,self.archive,returncode=0,
                    stdout=stdout,stderr=b"",at=1,gh=gh)
        # Recomputed prompt digest is not a trusted request.
        changed=copy.deepcopy(request)
        changed["prompt"]+="\nother task"
        changed["input_sha256"]=a.digest(changed["prompt"].encode())
        changed["request_sha256"]=a.request_digest(changed)
        with patch.object(a.handoff,"load_prepared",return_value=p):
            with self.assertRaisesRegex(ValueError,"ANTIGRAVITY_OWNER_OR_SOURCE_CHANGED"):
                a.delivery_evidence(None,changed,self.archive,returncode=0,
                    stdout=stdout,stderr=b"",at=1,gh=gh)

    def test_owner_intake_rederives_exact_request(self):
        import jotasks
        with patch.object(a.handoff, "snapshot", return_value=self.snap) as snap:
            request = jotasks.owner_prepare_antigravity_candidate(REQ, self.archive)
            result = jotasks.owner_review_antigravity_candidate(request, self.archive,
                returncode=0, stdout=self.reply(), stderr=b"")
            self.assertEqual(snap.call_count, 4)
        self.assertEqual(result["task_sha256"], request["task_sha256"])
        self.assertEqual(result["archive_sha256"], request["archive_sha256"])
        self.assertEqual(result["tree"], request["tree"])
        self.assertFalse(result["completion_authorized"])
        # Even a recomputed self-consistent request digest is insufficient.
        changed = copy.deepcopy(request)
        changed["prompt"] += "\nother task"
        changed["input_sha256"] = a.digest(changed["prompt"].encode())
        changed["request_sha256"] = a.request_digest(changed)
        with patch.object(a.handoff, "snapshot", return_value=self.snap):
            with self.assertRaisesRegex(ValueError, "ANTIGRAVITY_OWNER_OR_SOURCE_CHANGED"):
                jotasks.owner_review_antigravity_candidate(changed, self.archive,
                    returncode=0, stdout=self.reply(), stderr=b"")

    def test_owner_drift_during_intake_is_rejected(self):
        import jotasks
        request = self.prepare()
        with patch.object(a.handoff, "snapshot", side_effect=[self.snap,
                              self.snap | {"tree": "f"*40}]):
            with self.assertRaisesRegex(ValueError, "ANTIGRAVITY_OWNER_CHANGED"):
                jotasks.owner_review_antigravity_candidate(request, self.archive,
                    returncode=0, stdout=self.reply(), stderr=b"")

    def test_mutated_request_cannot_be_consumed(self):
        r=self.prepare()
        for key,value in (("original",OLD+"# changed\n"),("prompt","different"),
                          ("execution_authorized",True),("class","Other")):
            changed=copy.deepcopy(r);changed[key]=value
            with self.assertRaisesRegex(ValueError,"ANTIGRAVITY_REQUEST_CHANGED"):
                a.argv(changed,"/opt/example/agy")
            with self.assertRaisesRegex(ValueError,"ANTIGRAVITY_REQUEST_CHANGED"):
                a.candidate(changed,returncode=0,stdout=self.reply(),stderr=b"")

if __name__=="__main__":
    unittest.main()
