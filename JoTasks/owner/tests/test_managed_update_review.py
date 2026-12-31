import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("review_managed_update",
    Path(__file__).resolve().parents[1] / "ops/runner/review_managed_update.py")
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


class UpdateClassificationTests(unittest.TestCase):
    def setUp(self):
        self.before = {"chatgpt_plan_responses.py":"a"*64,"jotasks.py":"b"*64}
        self.after = self.before | {"chatgpt_plan_responses.py":"c"*64}
        self.roots = {name:"d"*64 for name in r.ROOT_FILES}

    def classify(self, after=None, roots=None, same=True):
        return r.classify(self.before, self.after if after is None else after,
            self.roots, self.roots if roots is None else roots, transaction_matches=same)

    def test_narrow_scope_is_only_candidate(self):
        got = self.classify()
        self.assertEqual(got["status"],"PROVIDER_PATCH_CANDIDATE")
        self.assertFalse(got["install_authorized"])
        self.assertEqual(got["root_action"],"NONE")

    def test_fixed_native_root_extension_requires_privileged_review(self):
        after=self.roots|{name:"a"*64 for name in r.NATIVE_ROOT_FILES}
        result=r.classify({}, {}, self.roots, after, transaction_matches=True)
        self.assertEqual(result["status"],"PRIVILEGED_CHANGE_REVIEW")
        self.assertEqual(set(result["changed_root_files"]),r.NATIVE_ROOT_FILES)
        self.assertFalse(result["install_authorized"])
        with self.assertRaises(ValueError):
            r.classify({}, {},self.roots,after|{"arbitrary.py":"b"*64},transaction_matches=True)

    def test_root_or_transaction_change_requires_review(self):
        self.assertEqual(self.classify(roots=self.roots|{"daemon.py":"e"*64})["status"],
                         "PRIVILEGED_CHANGE_REVIEW")
        self.assertEqual(self.classify(same=False)["status"],"PRIVILEGED_CHANGE_REVIEW")

    def test_wider_change_and_added_or_deleted_file(self):
        self.assertEqual(self.classify(self.after|{"jotasks.py":"e"*64})["status"],
                         "WIDER_APPLICATION_REVIEW")
        self.assertEqual(self.classify(self.after|{"new.py":"e"*64})["status"],
                         "SOURCE_LAYOUT_REVIEW")
        self.assertEqual(self.classify({"jotasks.py":"b"*64})["status"],"SOURCE_LAYOUT_REVIEW")
        self.assertEqual(self.classify(self.before)["status"],"NO_CHANGE")

    def test_traversal_and_root_set_rejected(self):
        for path in ("../secret","/tmp/x","x//y","x/./y","x/../y"):
            with self.subTest(path=path),self.assertRaises(ValueError):
                self.classify(self.after|{path:"a"*64})
        with self.assertRaises(ValueError):
            self.classify(roots={"daemon.py":"a"*64})


class PackageReviewTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        base=Path(d.name)
        self.owner=base/("a"*40);self.root=base/"root"
        self.package=base/("delivery-"+"b"*40)
        for p in (self.owner,self.root,self.package):p.mkdir()
        (self.owner/"ops/runner").mkdir(parents=True)
        self.trusted=b"# fixed installer source\n"
        (self.owner/"ops/runner/upgrade.py").write_bytes(self.trusted)
        (self.owner/"chatgpt_plan_responses.py").write_bytes(b"old")
        roots={}
        for name in r.ROOT_FILES:
            raw=name.encode();(self.root/name).write_bytes(raw)
            roots[name]={"size":len(raw),"sha256":r.digest(raw)}
        release=json.dumps({"owner_head":"a"*40,"files":roots,"hardware_action":"NONE"}).encode()
        (self.root/"release.json").write_bytes(release)
        files={}
        for name,raw in {"owner/ops/runner/upgrade.py":self.trusted,
             "owner/chatgpt_plan_responses.py":b"new", "fixture.bundle":b"fixture",
             **{"root/"+n:n.encode() for n in r.ROOT_FILES}}.items():
            p=self.package/"payload"/name;p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(raw)
            files[name]={"source":str(p),"sha256":r.digest(raw),"size":len(raw)}
        self.manifest=dict(schema="jotasks-managed-upgrade-v1",head="b"*40,
            upgrade_from_managed=True,previous_owner_head="a"*40,
            previous_owner_tree_sha256=r.tree(self.owner,os.getuid())[1],previous_release_sha256=r.digest(release),
            target_pr_number=1,target_pr_base_sha="c"*40,profile={},profile_sha256="d"*64,
            files=files,hardware_action="NONE")
        self.write()

    def write(self):
        (self.package/"manifest.json").write_text(json.dumps(self.manifest))
        (self.package/"transaction.py").write_bytes(self.trusted+
            ('\nif __name__=="__main__":main('+repr(self.manifest)+')\n').encode())

    def review(self):
        return r.review_package(self.package,self.owner,self.root,installed_uid=os.getuid())

    def test_actual_payload_and_transaction_checked_without_execution(self):
        got=self.review()
        self.assertEqual(got["status"],"PROVIDER_PATCH_CANDIDATE")
        self.assertFalse(got["install_authorized"])
        self.assertFalse(got["remote_ci_verified"])
        (self.package/"transaction.py").write_text("raise RuntimeError('must never execute')")
        self.assertEqual(self.review()["status"],"PRIVILEGED_CHANGE_REVIEW")

    def test_payload_and_predecessor_drift(self):
        (self.package/"payload/owner/chatgpt_plan_responses.py").write_bytes(b"bad")
        with self.assertRaises(ValueError):self.review()
        (self.package/"payload/owner/chatgpt_plan_responses.py").write_bytes(b"new")
        self.manifest["previous_owner_head"]="f"*40;self.write()
        with self.assertRaises(ValueError):self.review()

    def test_no_external_source_or_symlink(self):
        p=self.package/"payload/owner/chatgpt_plan_responses.py"
        self.manifest["files"]["owner/chatgpt_plan_responses.py"]["source"]=str(self.owner/"chatgpt_plan_responses.py")
        self.write()
        with self.assertRaises(ValueError):self.review()
        self.manifest["files"]["owner/chatgpt_plan_responses.py"]["source"]=str(p);self.write()
        p.unlink();p.symlink_to(self.owner/"chatgpt_plan_responses.py")
        with self.assertRaises((OSError,ValueError)):self.review()

    def test_duplicate_manifest_key_rejected(self):
        p=self.package/"manifest.json"
        p.write_text(p.read_text()[:-1]+',"head":"b"}')
        with self.assertRaises(ValueError):self.review()


    def test_extra_payload_and_changed_installed_tree_reject(self):
        p=self.package/"payload/extra"
        p.write_bytes(b"unexpected")
        with self.assertRaises(ValueError):self.review()
        p.unlink()
        (self.owner/"chatgpt_plan_responses.py").write_bytes(b"changed")
        with self.assertRaises(ValueError):self.review()
