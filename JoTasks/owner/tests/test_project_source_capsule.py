"""Project profile capsule tests; temporary Git objects, never real execution."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

TOOL_DIR = Path(__file__).resolve().parents[1] / "ops/work_pilot"
with patch.object(sys, "path", [str(TOOL_DIR), *sys.path]):
    import work_source_preflight as check
    import build_source_capsule as builder
import software_change_contract as contract


class ProjectCapsuleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.repo=self.root/"source"
        self.repo.mkdir()
        self.git("init","-q")
        self.git("config","user.name","Capsule fixture")
        self.git("config","user.email","fixture@example.invalid")
        for path in check.JODATA_FILES:
            f=self.repo/path
            f.parent.mkdir(parents=True,exist_ok=True)
            f.write_text("# synthetic data only\n")
        self.git("add",".")
        self.git("commit","-qm","fixture")
        self.head,self.tree=self.git("rev-parse","HEAD"),self.git("rev-parse","HEAD^{tree}")
        # Substitute only synthetic reviewed source pins, not verification.
        pins=patch.multiple(check,JODATA_BASE=self.head,JODATA_TREE=self.tree)
        pins.start()
        self.addCleanup(pins.stop)
        self.archive=self.root/"base.zip"
        self.result=builder.build(self.repo,self.head,self.tree,self.archive,
                                  repository=check.JODATA_REPO)

    def git(self,*args):
        return subprocess.check_output(["git","-C",str(self.repo),*args],text=True).strip()

    def verify(self, path=None, head=None, tree=None, **kw):
        path=path or self.archive
        return check.verify(path,check.sha(path.read_bytes()),head or self.head,
                            tree or self.tree,repository=check.JODATA_REPO,**kw)

    def variant(self, mutation):
        dst=self.root/"variant.zip"
        with zipfile.ZipFile(self.archive) as source,zipfile.ZipFile(dst,"x") as out:
            for info in source.infolist():
                raw=source.read(info)
                if info.filename=="manifest.json":
                    m=json.loads(raw);mutation(m);raw=json.dumps(m).encode()
                out.writestr(copy.copy(info),raw)
        return dst

    def seed(self, issue=17, change=False):
        f=self.repo/"docs/work-pilot"/("issue-"+str(issue)+".md")
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_text("# inert marker\n")
        if change:
            (self.repo/check.JODATA_TEST).write_text("# changed reviewed file\n")
        self.git("add",".");self.git("commit","-qm","fixture marker")
        return self.git("rev-parse","HEAD"),self.git("rev-parse","HEAD^{tree}")

    def test_exact_repository_and_manifest_identity(self):
        r=self.verify()
        self.assertEqual(r["repository_id"],990000000010)
        self.assertEqual(r["schema"],check.PROJECT_SCHEMA)
        self.assertEqual(r["files"],5)
        self.assertEqual(r["head"],self.head)
        self.assertIsNone(r["issue"])
        with self.assertRaisesRegex(ValueError,"MANIFEST_BINDING"):
            check.verify(self.archive,r["archive_sha256"],self.head,self.tree)
        with self.assertRaisesRegex(ValueError,"REPOSITORY_NOT_SUPPORTED"):
            check.verify(self.archive,r["archive_sha256"],self.head,self.tree,
                         repository="jo-reference-owner/other")

    def test_repository_id_or_issue_cannot_be_substituted(self):
        for field,value in (("repository_id",990000000006),("issue",17),("schema",check.SCHEMA)):
            with self.subTest(field=field):
                path=self.variant(lambda m:m.update({field:value}))
                with self.assertRaisesRegex(ValueError,"MANIFEST_BINDING"):
                    self.verify(path)
                path.unlink()

    def test_exact_seed_tree_only_one_marker(self):
        h,t=self.seed()
        dest=self.root/"seed.zip"
        r=builder.build(self.repo,h,t,dest,repository=check.JODATA_REPO,issue=17)
        self.assertEqual(r["issue"],17)
        self.assertEqual(r["files"],6)
        self.assertEqual(self.verify(dest,h,t,issue=17)["tree"],t)
        with self.assertRaisesRegex(ValueError,"MANIFEST_BINDING"):
            self.verify(dest,h,t,issue=18)
        with self.assertRaisesRegex(ValueError,"PROJECT_BASE_NOT_REVIEWED"):
            builder.build(self.repo,h,t,self.root/"wrong.zip",repository=check.JODATA_REPO)

    def test_changed_reviewed_source_refused_before_publish(self):
        h,t=self.seed(change=True)
        dest=self.root/"bad.zip"
        with self.assertRaisesRegex(ValueError,"PROJECT_BASE_TREE_CHANGED"):
            builder.build(self.repo,h,t,dest,repository=check.JODATA_REPO,issue=17)
        self.assertFalse(dest.exists())

    def test_unreviewed_base_and_issue_never_admitted(self):
        for issue in (False,0,-1,"17"):
            with self.assertRaisesRegex(ValueError,"PROJECT_ISSUE_INVALID"):
                check.repository_fields(check.JODATA_REPO,issue)
        with self.assertRaisesRegex(ValueError,"BASELINE_PROFILE_NOT_SUPPORTED"):
            check.baseline_paths("tests/test_execution.py",check.JODATA_REPO)

    def test_joData_launcher_retains_existing_isolation(self):
        argv=["preflight",str(self.archive),"--sha256",self.result["archive_sha256"],
              "--head",self.head,"--tree",self.tree,"--repository",check.JODATA_REPO,
              "--expected-tests","6"]
        with patch.object(sys,"argv",argv),patch.object(check.subprocess,"run") as run:
            check.main()
        cmd=run.call_args.args[0]
        self.assertEqual(cmd[-3:], [json.dumps([check.JODATA_TEST]),"6",check.JODATA_REPO])
        for arg in ("--unshare-all","--ro-bind","--cap-drop","--clearenv","--unshare-pid","--die-with-parent"):
            self.assertIn(arg,cmd)
        for marker in ("SOURCE_IMPORT_MISMATCH","FOREIGN_TEST_DISCOVERED","ISOLATION_PASS"):
            self.assertIn(marker,check.DRIVER)
        with patch.object(sys,"argv",argv[:-1]+["7"]),patch.object(check.subprocess,"run") as run:
            with self.assertRaisesRegex(ValueError,"PROJECT_BASELINE_COUNT_MISMATCH"):
                check.main()
            run.assert_not_called()

    def test_verify_only_never_executes(self):
        argv=["preflight",str(self.archive),"--sha256",self.result["archive_sha256"],
              "--head",self.head,"--tree",self.tree,"--repository",check.JODATA_REPO,"--verify-only"]
        with patch.object(sys,"argv",argv),patch.object(check.subprocess,"run") as run:
            check.main()
            run.assert_not_called()


class ReviewedProfileConsistencyTests(unittest.TestCase):
    def test_scope_and_capsule_review_pins_match(self):
        p=contract.JODATA_REVIEW
        self.assertEqual((check.JODATA_REPO,check.JODATA_REPO_ID,check.JODATA_BASE,
                          check.JODATA_TREE,check.JODATA_TEST),
                         (p["repository"],p["repository_id"],p["base_sha"],p["tree_sha"],p["test_file"]))
        self.assertEqual(check.JODATA_FILES,set(contract._JODATA_REVIEW_FILES))


if __name__=="__main__":
    unittest.main()
