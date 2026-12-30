# SPDX-License-Identifier: EUPL-1.2
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from JoTasks import project_jodiag_profile as profile
from JoTasks import project_source_tree as source

REQ="a"*32
STATE="b"*64


def plan(seeds=(128,129)):
    return {"schema":profile.SCHEMA,"profile":profile.PROFILE,"request":REQ,
            "revision":profile.SOURCE_FINGERPRINT,"state":STATE,"seeds":list(seeds)}


def sample_reply(p):
    rows=[]
    for seed in p["seeds"]:
        case=profile.expected_case(seed)
        checks={k:True for k in profile.CHECKS}
        rows.append({"scenario":f"explore_seed_{seed:08d}","kind":"simulation",
                     "hardware_access":False,"passed":True,"configuration":case,
                     "configuration_sha256":profile.digest(case),"checks":checks})
    return {"schema":profile.SCHEMA,"plan_sha256":profile.digest(p),"request":REQ,
            "revision":profile.SOURCE_FINGERPRINT,"rows":rows,"kind":"simulation",
            "hardware_access":False}


@unittest.skipUnless(os.name=="posix", "POSIX read-only source custody")
class SourceTreeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()/"source"
        self.root.mkdir()
        (self.root/"sub").mkdir()
        (self.root/"sub"/"second").write_bytes(b"second")
        (self.root/"first").write_bytes(b"first")

    def test_exact_original_digest_format(self):
        expected={name:hashlib.sha256(data).hexdigest() for name,data in
                  (("first",b"first"),("sub/second",b"second"))}
        digest=hashlib.sha256(json.dumps(expected,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        self.assertEqual(source.tree_digest(self.root,2,100),digest)

    def test_count_bytes_and_type_are_bounded(self):
        for count,limit in ((1,100),(3,100),(2,10),(True,100),(2,False)):
            with self.subTest(count=count,limit=limit),self.assertRaises((ValueError,OSError)):
                source.tree_digest(self.root,count,limit)

    def test_link_and_untrusted_metadata_rejected(self):
        original=self.root/"first"
        original.chmod(0o666)
        with self.assertRaises((ValueError,OSError)):
            source.tree_digest(self.root,2,100)
        original.chmod(0o600)
        os.link(original,self.root/"hardlink")
        with self.assertRaises((ValueError,OSError)):
            source.tree_digest(self.root,3,100)
        (self.root/"hardlink").unlink()
        (self.root/"link").symlink_to(original)
        with self.assertRaises((ValueError,OSError)):
            source.tree_digest(self.root,3,100)

    def test_directory_symlink_and_relative_root_rejected(self):
        outside=Path(self.temp.name)/"outside"
        outside.mkdir()
        (outside/"unrelated").write_bytes(b"not in selected source")
        (self.root/"linked_dir").symlink_to(outside,target_is_directory=True)
        with self.assertRaises((ValueError,OSError)):
            source.tree_digest(self.root,3,100)
        with self.assertRaises((ValueError,OSError)):
            source.tree_digest(Path("relative"),2,100)

    def test_previously_hashed_file_changed_during_inventory(self):
        real_sha=hashlib.sha256
        changed=False
        def change(data=b"",*args,**kwargs):
            nonlocal changed
            if data==b"second":
                changed=True
                (self.root/"first").write_bytes(b"later")
            return real_sha(data,*args,**kwargs)
        with patch.object(source.hashlib,"sha256",side_effect=change):
            with self.assertRaises((ValueError,OSError)):
                source.tree_digest(self.root,2,100)
        self.assertTrue(changed)

    def test_directory_swapped_during_walk_is_rejected(self):
        outside=Path(self.temp.name)/"outside"
        outside.mkdir()
        (outside/"second").write_bytes(b"second")
        real_open=os.open
        swapped=False
        def race(path,flags,*args,**kwargs):
            nonlocal swapped
            if path=="sub" and kwargs.get("dir_fd") is not None and not swapped:
                swapped=True
                (self.root/"sub").rename(self.root/"moved")
                (self.root/"sub").symlink_to(outside,target_is_directory=True)
            return real_open(path,flags,*args,**kwargs)
        with patch.object(source.os,"open",side_effect=race):
            with self.assertRaises((ValueError,OSError)):
                source.tree_digest(self.root,2,100)
        self.assertTrue(swapped)


@unittest.skipUnless(os.name=="posix", "POSIX read-only source custody")
class ReceiptReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        (self.root/"source.py").write_text("fixture\n")
        digest=source.tree_digest(self.root,1,100)
        self.patches=[patch.object(profile,"FILE_COUNT",1),patch.object(profile,"SOURCE_DIGEST",digest)]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.snapshot=profile.Snapshot.inspect(self.root)
        self.policy=self.snapshot.policy()

    def review(self,p,r,policy=None):
        return profile.review_reply(self.snapshot,profile.encode(p),profile.encode(r),REQ,
                                    self.policy if policy is None else policy)

    def test_success_is_structural_only(self):
        p=plan()
        result=self.review(p,sample_reply(p))
        self.assertEqual(result["reported_cases"],2)
        self.assertEqual(result["reported_passed"],2)
        for key in ("authorizes_execution","execution_verified","import_performed",
                    "hardware_access_verified","functional_correctness_verified"):
            self.assertIs(result[key],False)

    def test_changed_source_and_wrong_policy_fail(self):
        p=plan()
        r=sample_reply(p)
        with self.assertRaises(ValueError):
            self.review(p,r,"0"*64)
        (self.root/"source.py").write_text("changed\n")
        with self.assertRaises(ValueError):
            self.review(p,r)

    def test_source_change_during_receipt_review_is_rejected(self):
        p=plan()
        r=sample_reply(p)
        original=profile.expected_case
        def change(seed):
            (self.root/"source.py").write_text("changed during review\n")
            return original(seed)
        with patch.object(profile,"expected_case",side_effect=change):
            with self.assertRaises(ValueError):
                self.review(p,r)

    def test_plan_must_be_exact_request_and_unique_seed(self):
        for p in (plan((128,128)),plan((127,)),plan((True,)),dict(plan(),request="c"*32),
                  dict(plan(),revision="c"*64),dict(plan(),extra="private")):
            with self.subTest(plan=p),self.assertRaises(ValueError):
                profile.plan(profile.encode(p),REQ)
        raw=profile.encode(plan())
        with self.assertRaises(ValueError):
            profile.plan(raw[:-1]+b',"state":"duplicate"}',REQ)
        with self.assertRaises(ValueError):
            profile.plan(b'{"x":NaN}',REQ)

    def test_tampered_receipt_fields_and_cases_rejected(self):
        p=plan()
        good=sample_reply(p)
        mutations=(
            lambda r:r.update(hardware_access=True),
            lambda r:r.update(plan_sha256="0"*64),
            lambda r:r["rows"].reverse(),
            lambda r:r["rows"][0]["configuration"].update(seed=999),
            lambda r:r["rows"][0]["checks"].pop(next(iter(profile.CHECKS))),
            lambda r:r["rows"][0].update(passed=1),
            lambda r:r["rows"][0].update(error="unexpected"),
        )
        for mutate in mutations:
            r=copy.deepcopy(good)
            mutate(r)
            with self.assertRaises(ValueError):
                self.review(p,r)

    def test_reported_error_is_not_a_pass(self):
        p=plan()
        r=sample_reply(p)
        r["rows"][0].update(passed=False,checks={},error="synthetic failure")
        result=self.review(p,r)
        self.assertEqual(result["reported_passed"],1)
        self.assertIs(result["functional_correctness_verified"],False)

    def test_cli_inspect_and_review(self):
        p=plan()
        r=sample_reply(p)
        # Input files are deliberately outside the exact source inventory.
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            (directory/"plan.json").write_bytes(profile.encode(p))
            (directory/"reply.json").write_bytes(profile.encode(r))
            from contextlib import redirect_stdout
            import io
            output=io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(profile.main(["inspect",str(self.root)]),0)
            self.assertEqual(json.loads(output.getvalue())["policy"],self.policy)
            output=io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(profile.main(["review",str(self.root),"--plan",str(directory/"plan.json"),
                    "--reply",str(directory/"reply.json"),"--request",REQ,"--expected-policy",self.policy]),0)
            self.assertEqual(json.loads(output.getvalue())["reported_cases"],2)


@unittest.skipUnless(os.environ.get("JO_DIAG_PUBLIC_SOURCE"),"requires exact public JoDiag archive")
class ActualPublicJoDiagTests(unittest.TestCase):
    def test_real_pinned_simulation_and_independent_review(self):
        root=Path(os.environ["JO_DIAG_PUBLIC_SOURCE"]).resolve(strict=True)
        snapshot=profile.Snapshot.inspect(root)
        policy=snapshot.policy()
        p=plan(range(128,192))
        # Actual public JoDiag source, synthetic case seeds only. No DB,
        # vehicle operations, provider calls, or production worker start.
        worker=("import json,sys; from pathlib import Path; "
                "sys.path.insert(0,str(Path.cwd())); "
                "from jodiag.development_handoff import execute; "
                "print(json.dumps(execute(json.load(sys.stdin)),sort_keys=True,separators=(',',':'),allow_nan=False))")
        with tempfile.TemporaryDirectory() as home:
            output=subprocess.run([sys.executable,"-I","-B","-c",worker],cwd=root,
                env=dict(os.environ,HOME=home,TMPDIR=home),input=profile.encode(p),
                capture_output=True,check=True,timeout=60).stdout
        result=profile.review_reply(snapshot,profile.encode(p),output,REQ,policy)
        self.assertEqual(result["reported_cases"],64)
        self.assertEqual(result["reported_passed"],64)
        self.assertIs(result["execution_verified"],False)
        self.assertEqual(snapshot.policy(),policy)
