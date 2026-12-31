"""Source capsule tooling; temporary Git objects, no actual sandbox/provider."""
import copy
import hashlib
import io
import json
from pathlib import Path
import stat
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


class SourceCapsuleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "source"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config","user.name","Capsule test")
        self.git("config","user.email","capsule@example.invalid")
        for name, data in {
            "jotasks.py": b"def _github_sync_create_schema(): pass\n",
            "tests/test_jocontrol_owner_approval_b1c.py": b"# B1c fixture\n",
            "tests/test_work_issue_preview.py": b"# Issue fixture\n",
            "tests/extra.py": b"# extra\n",
            "tests.txt": b"Tree sort edge\n",
        }.items():
            p=self.repo/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(data)
        self.git("add",".")
        self.git("commit","-qm","fixture")
        self.head=self.git("rev-parse","HEAD")
        self.tree=self.git("rev-parse","HEAD^{tree}")
        self.archive=self.root/"source.zip"
        self.result=builder.build(self.repo,self.head,self.tree,self.archive)

    def git(self,*args):
        return subprocess.check_output(["git","-C",str(self.repo),*args],text=True).strip()

    def variant(self, mutation):
        dst=self.root/"variant.zip"
        with zipfile.ZipFile(self.archive) as source, zipfile.ZipFile(dst,"x") as out:
            for info in source.infolist():
                raw=source.read(info)
                modified=mutation(info.filename,raw)
                if modified is not None:
                    out.writestr(copy.copy(info),modified)
        return dst

    def verify(self, path=None, out=None):
        path=path or self.archive
        return check.verify(path,check.sha(path.read_bytes()),self.head,self.tree,out)

    def test_build_reproducible_exact_tree_and_exclusive_output(self):
        other=self.root/"second.zip"
        result=builder.build(self.repo,self.head,self.tree,other)
        self.assertEqual(self.archive.read_bytes(),other.read_bytes())
        self.assertEqual(self.result["archive_sha256"],result["archive_sha256"])
        self.assertEqual(self.result["files"],5)
        self.assertEqual(stat.S_IMODE(other.stat().st_mode),0o600)
        with self.assertRaisesRegex(ValueError,"OUTPUT_EXISTS"):
            builder.build(self.repo,self.head,self.tree,other)

    def test_publication_conflict_preserves_existing_file_and_cleans_temp(self):
        target=self.root/"race.zip"
        def race(pending,destination):
            target.write_bytes(b"other writer")
            raise FileExistsError("simulated race")
        with patch.object(builder.os,"link",side_effect=race):
            with self.assertRaises(FileExistsError):
                builder.build(self.repo,self.head,self.tree,target)
        self.assertEqual(target.read_bytes(),b"other writer")
        self.assertEqual(list(self.root.glob(".jotasks-capsule-*")),[])

    def test_unsupported_git_symlink_rejected_before_publication(self):
        (self.repo/"link").symlink_to("jotasks.py")
        self.git("add","link")
        self.git("commit","-qm","symlink")
        output=self.root/"denied.zip"
        with self.assertRaisesRegex(ValueError,"UNSUPPORTED_TREE_ENTRY"):
            builder.build(self.repo,self.git("rev-parse","HEAD"),
                          self.git("rev-parse","HEAD^{tree}"),output)
        self.assertFalse(output.exists())

    def test_dirty_and_wrong_pins_fail_before_output(self):
        output=self.root/"denied.zip"
        with self.assertRaisesRegex(ValueError,"HEAD_TREE_MISMATCH"):
            builder.build(self.repo,"1"*40,self.tree,output)
        self.assertFalse(output.exists())
        with self.assertRaisesRegex(ValueError,"HEAD_TREE_MISMATCH"):
            builder.build(self.repo,self.head,"2"*40,output)
        (self.repo/"jotasks.py").write_text("different")
        with self.assertRaisesRegex(ValueError,"DIRTY_SOURCE"):
            builder.build(self.repo,self.head,self.tree,output)
        self.assertFalse(output.exists())

    def test_verify_extracts_exact_bytes_and_readonly_mode(self):
        out=self.root/"extract"
        out.mkdir()
        self.verify(out=out)
        self.assertEqual((out/"jotasks.py").read_bytes(),(self.repo/"jotasks.py").read_bytes())
        self.assertEqual(stat.S_IMODE((out/"jotasks.py").stat().st_mode),0o444)
        self.assertFalse((out/".git").exists())
        with self.assertRaisesRegex(ValueError,"EMPTY_PRIVATE_EXTRACTION"):
            self.verify(out=out)

    def test_partial_blob_rejected_before_any_extraction(self):
        variant=self.variant(lambda n,b: b[:1] if n=="source/tests/extra.py" else b)
        out=self.root/"extract";out.mkdir()
        with self.assertRaisesRegex(ValueError,"SOURCE_BYTE_MISMATCH"):
            self.verify(variant,out)
        self.assertEqual(list(out.iterdir()),[])

    def test_missing_blob_rejected(self):
        variant=self.variant(lambda n,b: None if n=="source/jotasks.py" else b)
        with self.assertRaisesRegex(ValueError,"MANIFEST_COMPLETENESS"):
            self.verify(variant)

    def test_duplicate_manifest_key_rejected(self):
        variant=self.variant(lambda n,b: b[:-1]+b',"head":"'+self.head.encode()+b'"}'
                             if n=="manifest.json" else b)
        with self.assertRaisesRegex(ValueError,"DUPLICATE_MANIFEST_KEY"):
            self.verify(variant)

    def test_archive_sha_and_tree_mismatch(self):
        with self.assertRaisesRegex(ValueError,"ARCHIVE_DIGEST_MISMATCH"):
            check.verify(self.archive,"0"*64,self.head,self.tree)
        with self.assertRaisesRegex(ValueError,"MANIFEST_BINDING"):
            check.verify(self.archive,self.result["archive_sha256"],self.head,"0"*40)

    def test_launcher_requires_exact_count_before_sandbox(self):
        argv=["preflight",str(self.archive),"--sha256",self.result["archive_sha256"],
              "--head",self.head,"--tree",self.tree]
        with patch.object(sys,"argv",argv), patch.object(check.subprocess,"run") as run:
            with self.assertRaises(SystemExit) as exc:
                check.main()
            self.assertEqual(exc.exception.code,2)
            run.assert_not_called()
        with patch.object(sys,"argv",argv+["--expected-tests","55"]), \
             patch.object(check.subprocess,"run") as run:
            check.main()
            command=run.call_args.args[0]
            self.assertEqual(command[-1],"55")
            self.assertIn("suite.countTestCases()==expected_count",check.DRIVER)
            self.assertIn("r.testsRun==expected_count",check.DRIVER)
            self.assertIn("--cap-drop",command)
            self.assertIn("--ro-bind",command)
            self.assertIn("--unshare-all",command)

    def test_selected_baseline_is_allowlisted_and_never_omits_core(self):
        for file in check.SUPPORTED_TEST_FILES:
            paths=check.baseline_paths(file)
            self.assertEqual(paths[:2],check.CORE_BASELINES)
            self.assertEqual(paths.count(file),1)
            self.assertEqual(len(paths),2 if file in check.CORE_BASELINES else 3)
        for file in ("tests/test_unknown.py","../../test.py","test_handoff_ci_observation",None):
            with self.assertRaisesRegex(ValueError,"BASELINE_PROFILE_NOT_SUPPORTED"):
                check.baseline_paths(file)

    def test_missing_extra_baseline_never_starts_isolation(self):
        argv=["preflight",str(self.archive),"--sha256",self.result["archive_sha256"],
              "--head",self.head,"--tree",self.tree,"--expected-tests","55",
              "--test-file",check.EXTRA_BASELINES[0]]
        with patch.object(sys,"argv",argv), patch.object(check.subprocess,"run") as run:
            with self.assertRaisesRegex(ValueError,"BASELINE_FILE_MISSING"):
                check.main()
            run.assert_not_called()

    def test_candidate_uses_unchanged_core_and_one_readonly_overlay(self):
        selected="tests/test_work_source_capsule.py"
        original=b"import unittest\nclass A(unittest.TestCase):\n    def test_old(self): pass\n"
        raw=original+b"    def test_new(self): self.assertTrue(True)\n"
        (self.repo/selected).write_bytes(original)
        self.git("add",".");self.git("commit","-qm","candidate baseline")
        head=self.git("rev-parse","HEAD");tree=self.git("rev-parse","HEAD^{tree}")
        archive=self.root/"candidate-source.zip";result=builder.build(self.repo,head,tree,archive)
        candidate=self.root/"candidate.py";candidate.write_bytes(raw);candidate.chmod(0o600)
        argv=["preflight",str(archive),"--sha256",result["archive_sha256"],
              "--head",head,"--tree",tree,"--expected-tests","3","--test-file",selected,
              "--candidate-file",str(candidate),"--candidate-sha256",check.sha(raw),
              "--candidate-tests","4"]
        calls=[]
        def execute(cmd,**kwargs):
            self.assertTrue(kwargs["check"])
            self.assertIn("--unshare-all",cmd)
            self.assertIn("--unshare-pid",cmd)
            self.assertIn("--cap-drop",cmd)
            self.assertIn("--clearenv",cmd)
            root=Path(cmd[cmd.index("/src")-1])
            self.assertEqual((root/selected).read_bytes(),original)
            if calls:
                i=cmd.index("/src/"+selected)
                self.assertEqual(cmd[i-2],"--ro-bind")
                self.assertEqual(Path(cmd[i-1]).read_bytes(),raw)
                self.assertEqual(cmd[-3:],["4",check.LEGACY_REPO,"candidate"])
            else:
                self.assertEqual(cmd[-1],"3")
                self.assertNotIn("/src/"+selected,cmd)
            calls.append(cmd)
        with patch.object(sys,"argv",argv),patch.object(check.subprocess,"run",side_effect=execute):
            check.main()
        self.assertEqual(len(calls),2)
        with patch.object(sys,"argv",argv),patch.object(check.subprocess,"run",
             side_effect=subprocess.CalledProcessError(1,["fixture"])) as run:
            with self.assertRaises(subprocess.CalledProcessError):check.main()
            self.assertEqual(run.call_count,1)
        for changes in (["--verify-only"],["--candidate-tests","5"],
                        ["--test-file",check.CORE_BASELINES[0]]):
            with patch.object(sys,"argv",argv+changes),patch.object(check.subprocess,"run") as run:
                with self.assertRaises(ValueError):check.main()
                run.assert_not_called()

    def test_extra_baseline_exact_selection_passed_to_isolated_driver(self):
        f=self.repo/check.EXTRA_BASELINES[0]
        f.write_text("# synthetic extra baseline")
        self.git("add",".");self.git("commit","-qm","extra")
        head=self.git("rev-parse","HEAD");tree=self.git("rev-parse","HEAD^{tree}")
        archive=self.root/"extra.zip";result=builder.build(self.repo,head,tree,archive)
        argv=["preflight",str(archive),"--sha256",result["archive_sha256"],
              "--head",head,"--tree",tree,"--expected-tests","56",
              "--test-file",check.EXTRA_BASELINES[0]]
        with patch.object(sys,"argv",argv), patch.object(check.subprocess,"run") as run:
            check.main()
        cmd=run.call_args.args[0]
        self.assertEqual(json.loads(cmd[-2]),list(check.CORE_BASELINES)+[check.EXTRA_BASELINES[0]])
        self.assertEqual(cmd[-1],"56")
        self.assertIn("BASELINE_IMPORT_MISMATCH",check.DRIVER)
        self.assertIn("FOREIGN_TEST_DISCOVERED",check.DRIVER)

if __name__=="__main__":
    unittest.main()
