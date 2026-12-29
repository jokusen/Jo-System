"""Original scoped Antigravity text-only preparation and intake, no invocation."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from JoTasks import work_source_preflight as check
from test_current_work_source_capsule import package,LAUNCHER

try:
    from JoTasks import antigravity_provider as ap
except ImportError:
    ap=None

TEST_FILE="tests/test_handoff_ci_observation.py"
CLASS="HandoffCiObservationTests"
ORIGINAL=b"""import unittest
class HandoffCiObservationTests(unittest.TestCase):
    def test_existing(self):
        self.assertTrue(True)
"""
RESPONSE="""```python
    def test_new(self):
        self.assertEqual(1,1)
```"""


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(ap,"public Antigravity text-only contract missing")
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.scope=check.CapsuleScope("example/fixture",required_paths=(TEST_FILE,))
        request_id=hashlib.sha256(b"jocontrol-work-issue-v1:example/fixture:7").hexdigest()[:32]
        self.preparation={"repository":self.scope.repository,"request_id":request_id,
            "scope_sha256":"b"*64,"expected_head_sha":"a"*40,"allowed_test_file":TEST_FILE,
            "work_branch":"pilot/work-task-issue-7-20261229","unneeded_private":"not forwarded"}
        self.archive,self.tree=package(self.scope,{TEST_FILE:ORIGINAL,
            "docs/work-pilot/issue-7.md":b"synthetic scoped task",
            "jocontrol_handoff.py":b"# synthetic source context"},
            self.preparation["expected_head_sha"])
        self.path=self.root/"source.zip";self.path.write_bytes(self.archive)
        self.pins=dict(scope=self.scope,tree=self.tree,archive_sha256=check.sha(self.archive),
                       launcher_sha256=check.sha(LAUNCHER),baseline_tests=10)

    def prepare(self):
        return ap.prepare(self.preparation,self.path,**self.pins)

    def reply(self,response=RESPONSE,**changes):
        return json.dumps(dict(dict(status="SUCCESS",conversation_id="0"*8+"-0000-0000-0000-"+"0"*12,
                                    response=response),**changes)).encode()

    def test_prepare_exact_scoped_private_files_no_extra_owner_data(self):
        req=self.prepare()
        self.assertEqual(req["class"],CLASS)
        self.assertEqual(req["original"],ORIGINAL.decode())
        self.assertIn("synthetic scoped task",req["prompt"])
        self.assertNotIn("not forwarded",json.dumps(req))
        self.assertFalse(req["execution_authorized"])
        self.assertEqual(req["request_sha256"],ap.request_digest(req))
        self.assertEqual(req["input_sha256"],check.sha(req["prompt"].encode()))

    def test_successful_response_is_candidate_not_completion(self):
        req=self.prepare()
        result=ap.review(self.preparation,self.path,req,returncode=0,stdout=self.reply(),stderr=b"",**self.pins)
        self.assertEqual(result["methods"],["test_new"])
        self.assertEqual(result["path"],TEST_FILE)
        self.assertIn(ORIGINAL.decode(),result["content"])
        self.assertEqual(result["functional_tests"],"NOT_RUN")
        self.assertEqual(result["delivery_status"],"NOT_DELIVERED")
        self.assertFalse(result["completion_authorized"])

    def test_reject_modified_owner_binding_or_prompt(self):
        req=self.prepare()
        modified=copy.deepcopy(req)
        modified["prompt"]+="changed"
        with self.assertRaises(ValueError):
            ap.candidate(modified,returncode=0,stdout=self.reply(),stderr=b"")
        # A self-calculated digest is not trusted owner evidence.
        modified["input_sha256"]=check.sha(modified["prompt"].encode())
        modified["request_sha256"]=ap.request_digest(modified)
        with self.assertRaises(ValueError):
            ap.review(self.preparation,self.path,modified,returncode=0,stdout=self.reply(),stderr=b"",**self.pins)
        self.preparation["scope_sha256"]="c"*64
        with self.assertRaises(ValueError):
            ap.review(self.preparation,self.path,req,returncode=0,stdout=self.reply(),stderr=b"",**self.pins)

    def test_mismatched_capsule_and_issue_identity_refused(self):
        self.preparation["request_id"]="d"*32
        with self.assertRaises(ValueError):
            self.prepare()
        self.preparation["request_id"]=hashlib.sha256(b"jocontrol-work-issue-v1:example/fixture:7").hexdigest()[:32]
        self.path.write_bytes(b"not the verified archive")
        with self.assertRaises(ValueError):
            self.prepare()

    def test_invalid_provider_output_never_yields_candidate(self):
        req=self.prepare()
        for bad in (self.reply(status="FAILED"),self.reply(error="bad"),
                    self.reply(structured_output={}),self.reply(conversation_id="not-uuid"),
                    b'{"status":"SUCCESS","status":"SUCCESS"}',
                    self.reply(response="I succeeded")):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                ap.candidate(req,returncode=0,stdout=bad,stderr=b"")
        for code,err in ((1,b""),(0,b"anything")):
            with self.assertRaises(ValueError):
                ap.candidate(req,returncode=code,stdout=self.reply(),stderr=err)

    def test_only_new_direct_methods_are_added_and_compile_only(self):
        source=ORIGINAL.decode()
        for bad in (RESPONSE.replace("test_new","test_existing"),RESPONSE.replace("self):","self,x=1):"),
                    RESPONSE.replace("self.assertEqual(1,1)","import os"),
                    RESPONSE.replace("    def test_new","    @staticmethod\n    def test_new"),
                    "```python\n    def test_new(self):\n        break\n```",
                    "```python\n    def test_new(self):\n        self.assertTrue(True)\n\nprint('outside')\n```"):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                ap.append_methods(source,CLASS,bad)

    def test_argv_is_description_only_no_actual_cli_required(self):
        req=self.prepare()
        command=ap.argv(req,self.root/"agy")
        self.assertIn("--no-server",command)
        self.assertIn("--sandbox",command)
        self.assertIn("plan",command)
        settings=json.loads(command[command.index("--settings")+1])
        self.assertIs(settings["useG1Credits"],False)
        self.assertIn("command(*)",settings["permissions"]["deny"])
        self.assertFalse((self.root/"agy").exists())

if __name__=="__main__":
    unittest.main()
