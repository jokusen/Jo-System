"""One-file candidate policy and unchanged mandatory isolation launcher."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_project_source_capsule as fixture

check=fixture.check
builder=fixture.builder
ORIGINAL=("import unittest\n\nclass Example(unittest.TestCase):\n"+
          "".join("    def test_%d(self):\n        self.assertTrue(True)\n"%i
                  for i in range(6))).encode()
EXTRA=b"    def test_new(self):\n        self.assertEqual(1,1)\n"
CANDIDATE=ORIGINAL+EXTRA


class CandidatePolicyTests(unittest.TestCase):
    def test_exact_new_direct_method(self):
        r=check.candidate_policy(ORIGINAL,CANDIDATE,7)
        self.assertEqual(r["candidate_tests"],7)
        self.assertEqual(r["added_tests"],["Example.test_new"])
        self.assertEqual(r["original_sha256"],check.sha(ORIGINAL))

    def test_original_method_setup_import_and_module_unchanged(self):
        for raw in (CANDIDATE.replace(b"assertTrue(True)",b"assertTrue(False)",1),
                    CANDIDATE+b"    def setUp(self):\n        pass\n",
                    b"import os\n"+CANDIDATE,
                    CANDIDATE+b"print('unexpected')\n",
                    CANDIDATE+EXTRA):
            with self.subTest(raw=raw[-60:]):
                with self.assertRaises(ValueError):check.candidate_policy(ORIGINAL,raw,7)

    def test_decorated_async_default_and_wrong_count_refused(self):
        for extra in (b"    @unittest.skip('no')\n"+EXTRA,
                      EXTRA.replace(b"def ",b"async def "),
                      EXTRA.replace(b"(self)",b"(self,x=1)")):
            with self.assertRaises(ValueError):
                check.candidate_policy(ORIGINAL,ORIGINAL+extra,7)
        with self.assertRaisesRegex(ValueError,"CANDIDATE_COUNT_MISMATCH"):
            check.candidate_policy(ORIGINAL,CANDIDATE,8)


class CandidateLauncherTests(unittest.TestCase):
    def setUp(self):
        f=fixture.ProjectCapsuleTests("test_exact_repository_and_manifest_identity")
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f=f
        (f.repo/check.JODATA_TEST).write_bytes(ORIGINAL)
        f.git("add",".");f.git("commit","-qm","reviewed tests fixture")
        head,tree=f.git("rev-parse","HEAD"),f.git("rev-parse","HEAD^{tree}")
        self.enterContext(patch.multiple(check,JODATA_BASE=head,JODATA_TREE=tree))
        self.head,self.tree=f.seed()
        self.archive=f.root/"seed-candidate.zip"
        self.result=builder.build(f.repo,self.head,self.tree,self.archive,
                                  repository=check.JODATA_REPO,issue=17)
        self.path=f.root/"candidate.py"
        self.path.write_bytes(CANDIDATE);self.path.chmod(0o600)
        self.argv=["preflight",str(self.archive),"--sha256",self.result["archive_sha256"],
            "--head",self.head,"--tree",self.tree,"--repository",check.JODATA_REPO,
            "--issue","17","--expected-tests","6","--candidate-file",str(self.path),
            "--candidate-sha256",check.sha(CANDIDATE),"--candidate-tests","7"]

    def test_baseline_then_candidate_read_only_overlay(self):
        observed=[]
        def execute(cmd,**kwargs):
            self.assertTrue(kwargs["check"])
            self.assertIn("--clearenv",cmd)
            self.assertIn("--cap-drop",cmd)
            self.assertIn("--unshare-pid",cmd)
            idx=cmd.index("/src")
            root=Path(cmd[idx-1])
            self.assertEqual((root/check.JODATA_TEST).read_bytes(),ORIGINAL)
            if len(observed)==1:
                idx=cmd.index("/src/"+check.JODATA_TEST)
                self.assertEqual(cmd[idx-2],"--ro-bind")
                overlay=Path(cmd[idx-1])
                self.assertEqual(overlay.read_bytes(),CANDIDATE)
                self.assertEqual(overlay.stat().st_mode&0o777,0o444)
            observed.append(cmd)
        with patch.object(sys,"argv",self.argv),patch.object(check.subprocess,"run",side_effect=execute):
            check.main()
        self.assertEqual(len(observed),2)
        self.assertEqual(observed[0][-3:],[json.dumps([check.JODATA_TEST]),"6",check.JODATA_REPO])
        self.assertEqual(observed[1][-4:],[json.dumps([check.JODATA_TEST]),"7",check.JODATA_REPO,"candidate"])
        self.assertNotIn("/src/"+check.JODATA_TEST,observed[0])
        self.assertEqual(self.path.read_bytes(),CANDIDATE)

    def test_failed_baseline_never_starts_candidate(self):
        with patch.object(sys,"argv",self.argv),patch.object(check.subprocess,"run",
             side_effect=subprocess.CalledProcessError(1,["fixture"])) as run:
            with self.assertRaises(subprocess.CalledProcessError):check.main()
            self.assertEqual(run.call_count,1)

    def test_wrong_digest_and_candidate_symlink_stop_before_execution(self):
        with patch.object(sys,"argv",self.argv),patch.object(check.subprocess,"run") as run:
            self.path.write_bytes(CANDIDATE+b"\n")
            with self.assertRaisesRegex(ValueError,"CANDIDATE_DIGEST_MISMATCH"):check.main()
            self.path.unlink()
            target=self.f.root/"target.py";target.write_bytes(CANDIDATE)
            self.path.symlink_to(target)
            with self.assertRaises(OSError):check.main()
            run.assert_not_called()

    def test_candidate_requires_exact_seed_and_all_pins(self):
        for argv in (self.argv+["--verify-only"],
                     self.argv[:-2],
                     self.argv[:self.argv.index("--issue")]+self.argv[self.argv.index("--issue")+2:]):
            with patch.object(sys,"argv",argv),patch.object(check.subprocess,"run") as run:
                with self.assertRaisesRegex(ValueError,"CANDIDATE_PROFILE_INVALID"):check.main()
                run.assert_not_called()


if __name__=="__main__":
    unittest.main()
