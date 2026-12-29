"""Current source capsule contracts using only synthetic local Git data."""
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
import zipfile

try:
    from JoTasks import work_source_preflight as check, build_source_capsule as builder
except ImportError:
    check=builder=None


ORIGINAL=b"""import unittest
class ExampleTests(unittest.TestCase):
    def test_existing(self):
        self.assertTrue(True)
"""
CANDIDATE=ORIGINAL+b"""
    def test_new(self):
        self.assertEqual(1,1)
"""
LAUNCHER=b"# synthetic launcher; never executed\n"


def entry(path,raw,mode="100644"):
    return {"path":path,"mode":mode,"blob":check.git_hash("blob",raw),
            "size":len(raw),"sha256":check.sha(raw)}


def package(scope,files,head,*,launcher=LAUNCHER,manifest_override=None,extra=None):
    rows=[entry(p,raw) for p,raw in sorted(files.items())]
    tree=check.tree_hash(rows)
    manifest={**scope.fields(),"head":head,"tree":tree,"files":rows}
    if manifest_override is not None:
        manifest=manifest_override(manifest)
    stream=BytesIO()
    with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_DEFLATED) as z:
        def add(name,raw,mode=stat.S_IFREG|0o644):
            info=zipfile.ZipInfo(name,date_time=(2026,1,1,0,0,0))
            info.create_system=3
            info.external_attr=mode<<16
            info.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(info,raw)
        add("manifest.json",manifest if isinstance(manifest,bytes) else json.dumps(manifest).encode())
        add("work_source_preflight.py",launcher)
        for p,raw in sorted(files.items()):
            add("source/"+p,raw)
        if extra:
            add(*extra)
    return stream.getvalue(),tree


class SourceCapsuleTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(check,"public source capsule components missing")
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.scope=check.CapsuleScope("example/fixture",required_paths=("tests/test_demo.py",))
        self.head="a"*40
        self.files={"tests/test_demo.py":ORIGINAL,"docs/readme.md":b"synthetic documentation\n"}
        self.archive,self.tree=package(self.scope,self.files,self.head)
        self.path=self.root/"source.zip"
        self.path.write_bytes(self.archive)

    def verify(self,**changes):
        args=dict(expected_sha=check.sha(self.archive),head=self.head,tree=self.tree,
                  scope=self.scope,launcher_sha256=check.sha(LAUNCHER))
        args.update(changes)
        return check.verify(self.path,**args)

    def replace_archive(self,raw):
        self.archive=raw
        self.path.write_bytes(raw)

    def test_exact_source_metadata_and_selected_bytes(self):
        result=self.verify()
        self.assertEqual(result["files"],2)
        self.assertEqual(result["tree"],self.tree)
        self.assertEqual(result["launcher_sha256"],check.sha(LAUNCHER))
        self.assertFalse(result["execution_authorized"])
        self.assertNotIn("synthetic documentation",json.dumps(result))
        selected=check.read_verified_files(self.path,check.sha(self.archive),self.head,self.tree,
                   scope=self.scope,launcher_sha256=check.sha(LAUNCHER),paths=("tests/test_demo.py",))
        self.assertEqual(selected,{"tests/test_demo.py":ORIGINAL})

    def test_exact_pins_required(self):
        for bad in ({"expected_sha":"0"*64},{"head":"0"*40},{"tree":"0"*40},
                    {"launcher_sha256":"0"*64},{"scope":check.CapsuleScope("other/fixture")}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.verify(**bad)

    def test_launcher_not_trusted_just_because_zip_digest_matches(self):
        raw,_=package(self.scope,self.files,self.head,launcher=b"modified launcher")
        self.replace_archive(raw)
        with self.assertRaises(ValueError):
            self.verify()

    def test_manifest_duplicate_or_extra_path_rejected(self):
        for mutate in (lambda m: json.dumps(m).encode().replace(b'{',b'{"head":"wrong",',1),
                       lambda m: dict(m,extra=True),
                       lambda m: dict(m,files=[dict(m["files"][0],sha256="0"*64)]+m["files"][1:])):
            raw,_=package(self.scope,self.files,self.head,manifest_override=mutate)
            self.replace_archive(raw)
            with self.assertRaises(ValueError):
                self.verify()

    def test_zip_extra_traversal_and_symlink_rejected(self):
        for extra in (("unexpected.txt",b"x",stat.S_IFREG|0o644),
                      ("source/../outside",b"x",stat.S_IFREG|0o644),
                      ("source/symlink",b"/tmp/elsewhere",stat.S_IFLNK|0o777)):
            raw,_=package(self.scope,self.files,self.head,extra=extra)
            self.replace_archive(raw)
            with self.assertRaises(ValueError):
                self.verify()

    def test_required_source_missing_is_rejected(self):
        raw,tree=package(self.scope,{"docs/readme.md":b"only docs"},self.head)
        self.replace_archive(raw)
        with self.assertRaises(ValueError):
            self.verify(tree=tree)

    def test_tree_file_directory_conflict_and_case_alias(self):
        for rows in ([entry("file",b"x"),entry("file/child",b"y")],
                     [entry("A/file",b"x"),entry("a/other",b"y")],
                     [entry("docs/.GIT/config",b"x")]):
            with self.assertRaises(ValueError):
                check.tree_hash(rows)

    def test_verified_extraction_only_to_existing_empty_private_directory(self):
        out=self.root/"extract"
        out.mkdir(mode=0o700)
        self.verify(out=out)
        self.assertEqual((out/"tests/test_demo.py").read_bytes(),ORIGINAL)
        with self.assertRaises(ValueError):
            self.verify(out=out)
        self.assertFalse((out/"work_source_preflight.py").exists())

    def test_project_scope_marker_exact_base_tree(self):
        base_tree=check.tree_hash([entry(p,raw) for p,raw in self.files.items()])
        scope=check.CapsuleScope("example/project",repository_id=42,issue=7,
                    required_paths=("tests/test_demo.py",),base_head="b"*40,base_tree=base_tree)
        files=self.files|{"docs/work-pilot/issue-7.md":b"synthetic scoped task"}
        raw,tree=package(scope,files,self.head)
        self.replace_archive(raw)
        self.assertEqual(self.verify(scope=scope,tree=tree)["files"],3)
        changed=files|{"docs/readme.md":b"unexpected edit"}
        raw,tree=package(scope,changed,self.head)
        self.replace_archive(raw)
        with self.assertRaises(ValueError):
            self.verify(scope=scope,tree=tree)

    def test_candidate_policy_preserves_original_test_and_never_executes(self):
        result=check.candidate_policy(ORIGINAL,CANDIDATE,2,baseline_count=1)
        self.assertEqual(result["added_tests"],["ExampleTests.test_new"])
        self.assertEqual(result["candidate_sha256"],check.sha(CANDIDATE))
        self.assertFalse(result["execution_authorized"])
        for bad in (CANDIDATE.replace(b"self.assertTrue(True)",b"self.assertFalse(False)"),
                    CANDIDATE.replace(b"def test_new(self)",b"def test_new(self, x=1)"),
                    CANDIDATE+b"\nprint('outside')\n"):
            with self.assertRaises(ValueError):
                check.candidate_policy(ORIGINAL,bad,2,baseline_count=1)


@unittest.skipUnless(shutil.which("git"),"git required for synthetic source tree")
class BuilderTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(builder,"public source capsule builder missing")
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.repo=self.root/"repo"; self.repo.mkdir()
        self.git("init","-q")
        (self.repo/"tests").mkdir()
        (self.repo/"tests/test_demo.py").write_bytes(ORIGINAL)
        (self.repo/"readme.md").write_text("synthetic\n")
        self.git("add",".")
        self.git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm","fixture")
        self.head=self.git("rev-parse","HEAD").decode().strip()
        self.tree=self.git("rev-parse","HEAD^{tree}").decode().strip()
        self.launcher=self.root/"launcher.py"
        self.launcher.write_bytes(LAUNCHER)
        self.scope=check.CapsuleScope("example/fixture",required_paths=("tests/test_demo.py",))

    def git(self,*args):
        env={k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.check_output(["git","-C",str(self.repo),*args],env=env,stderr=subprocess.DEVNULL)

    def build(self,target,**changes):
        args=dict(scope=self.scope,launcher=self.launcher,launcher_sha256=check.sha(LAUNCHER))
        args.update(changes)
        return builder.build(self.repo,self.head,self.tree,target,**args)

    def test_deterministic_exact_git_capsule(self):
        first=self.root/"first.zip"; second=self.root/"second.zip"
        one=self.build(first); two=self.build(second)
        self.assertEqual(one["archive_sha256"],two["archive_sha256"])
        self.assertEqual(first.read_bytes(),second.read_bytes())
        result=check.verify(first,one["archive_sha256"],self.head,self.tree,
                            scope=self.scope,launcher_sha256=check.sha(LAUNCHER))
        self.assertEqual(result["files"],2)
        self.assertNotIn(".git/",zipfile.ZipFile(first).namelist())
        self.assertEqual(self.git("status","--porcelain"),b"")

    def test_dirty_source_or_existing_output_refused(self):
        output=self.root/"copy.zip"; output.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            self.build(output)
        self.assertEqual(output.read_bytes(),b"keep")
        (self.repo/"readme.md").write_text("dirty")
        with self.assertRaises(ValueError):
            self.build(self.root/"dirty.zip")
        self.assertFalse((self.root/"dirty.zip").exists())

    def test_checkout_with_external_filter_is_refused_without_running_filter(self):
        self.git("config","--local","filter.synthetic.clean","echo synthetic")
        with self.assertRaises(ValueError):
            self.build(self.root/"filter.zip")
        self.assertFalse((self.root/"filter.zip").exists())

    def test_output_inside_source_and_unreviewed_launcher_refused(self):
        with self.assertRaises(ValueError):
            self.build(self.repo/"inside.zip")
        with self.assertRaises(ValueError):
            self.build(self.root/"wrong-launcher.zip",launcher_sha256="b"*64)
        self.assertFalse((self.repo/"inside.zip").exists())

if __name__=="__main__":
    unittest.main()
