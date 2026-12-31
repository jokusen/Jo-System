"""Data-only snapshot plus existing managed transaction, scratch only."""
from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import managed_update_intake as intake
import managed_update_policy as policy
from project_signed_review import encode
import test_managed_update_review as review_fixture
import test_managed_update_policy as policy_fixture
import test_managed_upgrade as upgrade_fixture
from test_managed_upgrade import upgrade


def evidence(report):
    return encode(dict(schema="jotasks-managed-release-evidence-v1",
        repository_id=policy.REPO,pr=policy.PR,base=policy.BASE,
        previous_head=report["previous_head"],target_head=report["target_head"],
        package_content_sha256=report["package_content_sha256"],tree_sha="c"*40,
        changed_owner_files=report["changed_owner_files"],
        ci=dict(run_id=71,run_attempt=1,job_ids=[90,91],
                workflow_sha256=policy.WORKFLOW,tested_commit="d"*40,tested_tree="c"*40),
        install_authorized=False,root_private_claims_verified=False,hardware_action="NONE"))


class DataIntakeTests(unittest.TestCase):
    def setUp(self):
        f=review_fixture.PackageReviewTests("test_actual_payload_and_transaction_checked_without_execution")
        f.setUp();self.addCleanup(f.doCleanups);self.f=f
        f.manifest.update(target_pr_number=policy.PR,target_pr_base_sha=policy.BASE)
        f.write()
        self.evidence=evidence(f.review())

    def freeze(self):
        f=self.f
        return intake.freeze_package(f.package,f.owner,f.root,self.evidence,installed_uid=os.getuid())

    def test_snapshot_is_independent_of_original_source_and_no_installer_written(self):
        snap=self.freeze()
        (self.f.package/"payload/owner/chatgpt_plan_responses.py").write_bytes(b"later mutation")
        with intake.scratch_payload(snap) as m:
            path=Path(m["files"]["owner/chatgpt_plan_responses.py"]["source"])
            self.assertEqual(path.read_bytes(),b"new")
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            root=Path(m["files"]["fixture.bundle"]["source"]).parent.parent
            self.assertFalse((root/"transaction.py").exists())
            self.assertEqual(upgrade.ManagedTransaction(m,root).verify_payload(),dict(snap.payload))
        self.assertFalse(root.exists())
        with self.assertRaises(ValueError):self.freeze()

    def current_snapshot(self):
        f=self.f
        f.manifest["target_pr_base_sha"]=f.owner.name
        # Broader owner-only release, not eligible for the old signed scope.
        name="owner/jocontrol_view.py";raw=b"# ordinary new owner source"
        path=f.package/"payload"/name
        path.write_bytes(raw)
        f.manifest["files"][name]={"source":str(path),"size":len(raw),
                                   "sha256":intake.review.digest(raw)}
        f.write()
        # Current managed runners also include the three native modules.
        # All three must be unchanged, not merely present in the new payload.
        release=json.loads((f.root/"release.json").read_bytes())
        for n in sorted(intake.review.NATIVE_ROOT_FILES):
            raw=n.encode();(f.root/n).write_bytes(raw)
            pth=f.package/"payload"/"root"/n;pth.write_bytes(raw)
            meta={"size":len(raw),"sha256":intake.review.digest(raw)}
            release["files"][n]=meta
            f.manifest["files"]["root/"+n]={"source":str(pth),**meta}
        release_raw=encode(release);(f.root/"release.json").write_bytes(release_raw)
        f.manifest["previous_release_sha256"]=intake.review.digest(release_raw)
        f.write()
        e=json.loads(evidence(f.review()))
        e.update(schema="jotasks-current-release-evidence-v1",base=f.owner.name,
                 release_decision="ATTENDED_REVIEW_REQUIRED")
        self.evidence=encode(e)
        return self.freeze()

    def test_current_evidence_remains_data_only_and_incompatible_with_fixture_policy(self):
        snap=self.current_snapshot()
        with intake.scratch_payload(snap) as m:
            self.assertEqual(upgrade.ManagedTransaction(m,Path("/unused")).verify_payload(),dict(snap.payload))
            self.assertNotIn("transaction.py",dict(snap.payload))
        with self.assertRaises(ValueError):policy.canonical(self.evidence,policy.EVIDENCE_FIELDS)
        e=json.loads(self.evidence);e["install_authorized"]=True;self.evidence=encode(e)
        with self.assertRaises(ValueError):self.freeze()

    def test_fixed_handoff_roundtrip_and_predecessor_recheck(self):
        from ops.runner import fixed_update_handoff as handoff
        snap=self.current_snapshot();f=self.f
        raw=handoff.packet(snap)
        self.assertEqual(handoff.decode(raw),snap)
        report=handoff.report_from_snapshot(snap,f.owner,f.root,installed_uid=os.getuid())
        self.assertEqual(report,f.review())
        result=handoff.check_transaction_payload(snap,upgrade)
        self.assertEqual(result["files"],len(snap.payload))
        self.assertFalse(result["install_authorized"])
        (f.owner/"chatgpt_plan_responses.py").write_bytes(b"changed predecessor")
        with self.assertRaisesRegex(ValueError,"UPDATE_PREDECESSOR_TREE"):
            handoff.report_from_snapshot(snap,f.owner,f.root,installed_uid=os.getuid())

    def test_fixed_handoff_rejects_tampered_packet(self):
        from ops.runner import fixed_update_handoff as handoff
        snap=self.current_snapshot()
        raw=handoff.packet(snap)
        obj=json.loads(raw);obj["payload"][0][0]="../escape"
        with self.assertRaises(ValueError):handoff.decode(encode(obj))
        obj=json.loads(raw);obj["payload"][0][1]="YQ=="
        with self.assertRaises(ValueError):handoff.decode(encode(obj))
        with self.assertRaises(ValueError):handoff.decode(raw+b" ")
        with self.assertRaises(ValueError):handoff.decode(b'{"schema":"x","schema":"y"}')

    def test_fixed_handoff_requires_independent_fresh_evidence(self):
        from ops.runner import fixed_update_handoff as handoff
        from ops.runner import review_managed_release as release_review
        snap=self.current_snapshot();f=self.f
        evidence=json.loads(snap.evidence)
        with patch.object(release_review,"check_current_release",return_value=evidence) as check:
            result=handoff.verify_current(snap,f.owner,f.root,None,None,installed_uid=os.getuid())
            self.assertFalse(result["install_authorized"])
            self.assertEqual(result["root_action"],"NONE")
            self.assertEqual(check.call_count,1)
        with patch.object(release_review,"check_current_release",return_value=evidence|{"tree_sha":"f"*40}):
            with self.assertRaisesRegex(ValueError,"UPDATE_EVIDENCE_CHANGED"):
                handoff.verify_current(snap,f.owner,f.root,None,None,installed_uid=os.getuid())

    def test_scratch_directories_private_even_with_permissive_umask(self):
        snap=self.freeze()
        original=os.umask(0)
        try:
            with intake.scratch_payload(snap) as m:
                path=Path(m["files"]["fixture.bundle"]["source"]).parent
                for directory in (path,*[p for p in path.rglob("*") if p.is_dir()]):
                    self.assertEqual(directory.stat().st_mode&0o777,0o700)
        finally:os.umask(original)

    def test_changed_evidence_denied(self):
        e=json.loads(self.evidence);e["package_content_sha256"]="f"*64
        self.evidence=encode(e)
        with self.assertRaises(ValueError):self.freeze()

    def test_tampered_snapshot_denied_before_materialization(self):
        snap=self.freeze()
        files=list(snap.payload);name,raw=files[0]
        for changed in (replace(snap,payload=((name,raw+b"bad"),*files[1:])),
                        replace(snap,payload=(("../outside",raw),*files[1:])),
                        replace(snap,payload=(*files,files[-1])),
                        replace(snap,manifest=snap.manifest+b" ")):
            with self.subTest(changed=changed),self.assertRaises(ValueError):
                with intake.scratch_payload(changed):self.fail("must not stage")

    def test_payload_drift_during_intake_denied(self):
        original=intake.review.review_package
        def drift(*a,**k):
            got=original(*a,**k)
            (self.f.package/"payload/owner/chatgpt_plan_responses.py").write_bytes(b"wrong")
            return got
        with patch.object(intake.review,"review_package",side_effect=drift):
            with self.assertRaises(ValueError):self.freeze()

    def test_no_root_and_no_live_destinations(self):
        snap=self.freeze()
        with patch.object(intake.os,"geteuid",return_value=0):
            with self.assertRaisesRegex(ValueError,"SCRATCH_ONLY_NO_ROOT"):
                with intake.scratch_payload(snap):self.fail("root blocked")


class SignedRehearsalTests(unittest.TestCase):
    """The actual managed transaction only under its existing scratch guards."""
    def setUp(self):
        f=upgrade_fixture.ManagedFlowTests("test_rehearsal_rollback_and_final_switch_never_create_grants")
        f.setUp();self.addCleanup(f.doCleanups);self.flow=f
        g=f.f
        # Construct a narrow synthetic package from the existing isolated
        # predecessor and fixture profile. Never copy real host state.
        (f.oldowner/"ops/runner").mkdir(parents=True)
        trusted=b"# synthetic installer, never executed\n"
        (f.oldowner/"ops/runner/upgrade.py").write_bytes(trusted)
        (f.oldowner/"chatgpt_plan_responses.py").write_bytes(b"old")
        roots={}
        for name in sorted(intake.review.ROOT_FILES):
            path=g.install/name
            if not path.exists():path.write_bytes(name.encode())
            roots[name]=path.read_bytes()
        release=encode(dict(owner_head=f.oldowner.name,hardware_action="NONE",
            files={name:dict(size=len(raw),sha256=intake.review.digest(raw)) for name,raw in roots.items()}))
        (g.install/"release.json").write_bytes(release)
        f.old_root=release
        package=g.root/("delivery-"+g.head);package.mkdir()
        payload={"owner/"+p.relative_to(f.oldowner).as_posix():p.read_bytes()
                 for p in f.oldowner.rglob("*") if p.is_file()}
        payload["owner/chatgpt_plan_responses.py"]=b"new"
        payload.update({"root/"+n:raw for n,raw in roots.items()})
        payload["fixture.bundle"]=b"synthetic bundle"
        files={}
        for name,raw in payload.items():
            path=package/"payload"/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(raw)
            files[name]=dict(source=str(path),size=len(raw),sha256=intake.review.digest(raw))
        manifest=dict(schema="jotasks-managed-upgrade-v1",head=g.head,
            upgrade_from_managed=True,previous_owner_head=f.oldowner.name,
            previous_owner_tree_sha256=intake.review.tree(f.oldowner,os.getuid())[1],
            previous_release_sha256=intake.review.digest(release),target_pr_number=policy.PR,
            target_pr_base_sha=policy.BASE,profile=g.m["profile"],profile_sha256=g.m["profile_sha256"],
            files=files,hardware_action="NONE")
        (package/"manifest.json").write_text(json.dumps(manifest))
        (package/"transaction.py").write_bytes(trusted+
            ('\nif __name__=="__main__":main('+repr(manifest)+')\n').encode())
        report=intake.review.review_package(package,f.oldowner,g.install,installed_uid=os.getuid())
        self.snapshot=intake.freeze_package(package,f.oldowner,g.install,evidence(report),installed_uid=os.getuid())
        sig=policy_fixture.PolicyTests("test_exact_signed_policy_retired_without_authority")
        sig.setUp();self.addCleanup(sig.doCleanups);self.sig=sig
        sig.pred=f.oldowner.name;sig.evidence=json.loads(self.snapshot.evidence)
        self.records=sig.records()
        self.assertEqual(self.records[1],self.snapshot.evidence)

    def tx(self,m):
        f=self.flow
        tx=upgrade.ManagedTransaction(m,f.f.stage)
        tx.idle=lambda **kw:upgrade.idle_claims(f.f.state,os.getuid())
        return tx

    def test_signed_fixture_rehearsal_rollback_and_no_replay(self):
        f=self.flow
        # Only the test joins review-only retirement to a mocked-host rehearsal.
        result=self.sig.claim(self.records)
        self.assertFalse(result["install_authorized"])
        with intake.scratch_payload(self.snapshot) as m:
            tx=self.tx(m);tx.install()
            self.assertEqual(tx.alias.readlink(),tx.owner)
            self.assertEqual((tx.owner/"chatgpt_plan_responses.py").read_bytes(),b"new")
            self.assertEqual((f.f.cfg/"ci-approvals.json").read_bytes(),f.original_grants)
            tx.restore_managed("fixture")
            self.assertEqual(tx.alias.readlink(),f.oldowner)
            self.assertEqual((f.f.install/"release.json").read_bytes(),f.old_root)
            self.assertEqual((f.f.cfg/"ci-approvals.json").read_bytes(),f.original_grants)
        with self.assertRaises(sqlite3.IntegrityError):self.sig.claim(self.records)

    def test_rejected_policy_never_enters_transaction(self):
        raw=self.records
        with self.assertRaises(ValueError):
            self.sig.claim(raw,current=lambda:(encode(self.sig.policy|{"revoked":True}),
                            raw[1],self.sig.boot,self.sig.pred))
        self.assertEqual(self.flow.f.events,[])
        self.assertEqual(self.flow.f.opt.joinpath("owner").readlink(),self.flow.oldowner)

    def test_failure_after_switch_rolls_back_but_does_not_unretire(self):
        f=self.flow
        self.sig.claim(self.records)
        with intake.scratch_payload(self.snapshot) as m:
            tx=self.tx(m);original=tx.activate_managed
            def fail(cycle):
                original(cycle)
                raise RuntimeError("synthetic failure after switch")
            with patch.object(tx,"activate_managed",side_effect=fail):
                with self.assertRaisesRegex(RuntimeError,"synthetic failure"):tx.install()
            self.assertEqual(tx.alias.readlink(),f.oldowner)
            self.assertEqual((f.f.install/"release.json").read_bytes(),f.old_root)
            self.assertEqual((f.f.cfg/"ci-approvals.json").read_bytes(),f.original_grants)
            self.assertEqual(json.loads(tx.record.read_text())["phase"],"FAILED_RESTORED_WITH_AUDIT_RETAINED")
        with self.assertRaises(sqlite3.IntegrityError):self.sig.claim(self.records)
