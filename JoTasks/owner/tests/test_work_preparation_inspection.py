"""Read-only checkpoint inspection, independent of any execution or repair."""
import copy
import json
import unittest
from unittest.mock import patch
import test_work_handoff_plan as fixtures

p = fixtures.planner


class PreparationInspectionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.HandoffPlanTests("test_full_two_phase_configuration_never_grants")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def inspect(self, evidence=True, snapshots=None):
        f = self.f
        kwargs = dict(metadata=f.metadata, readback=f.readback) if evidence else {}
        patch_args = ({"side_effect":snapshots} if snapshots is not None
                      else {"return_value":f.snap})
        with patch.object(p,"snapshot",**patch_args), patch.object(p,"write_json") as writer, \
                patch.object(p.builder,"build") as build:
            r = p.inspect_preparation(None,fixtures.REQ,f.out,fixtures.PARENT,
                automation_id=fixtures.AUTO,previous_run=fixtures.RUN,gh=f.gh,**kwargs)
            writer.assert_not_called()
            build.assert_not_called()
        self.assertFalse(r["execution_authorized"])
        self.assertFalse(r["retry_authorized"])
        self.assertFalse(r["repair_performed"])
        self.assertEqual(r["provider_dispatch"],"NONE")
        self.assertEqual(r["baseline_status"],"NOT_EXECUTED")
        self.assertEqual(r["native"],"NOT_CHECKED")
        return r

    def test_absent_local_checkpoint_is_not_an_instruction_to_create(self):
        r=self.inspect(False)
        self.assertEqual(r["state"],"LOCAL_PREPARATION_NOT_OBSERVED")
        self.assertFalse(self.f.out.exists())

    def test_interrupted_after_transfer_reuses_existing_evidence(self):
        f=self.f
        f.prepare()
        f.endpoints[f.trigger_ref]=[]
        before={x.name:x.read_bytes() for x in f.out.iterdir()}
        r=self.inspect()
        self.assertEqual(r["state"],"INCOMPLETE_PREPARATION_NO_AUTHORITY")
        self.assertEqual(r["source"],"BYTES_AND_PLAN_VERIFIED")
        self.assertEqual(r["drive"],"METADATA_AND_BYTES_VERIFIED")
        self.assertEqual(r["trigger"],"NO_REF_OBSERVED")
        self.assertEqual(r["configuration"],"NOT_OBSERVED")
        self.assertEqual(r["expected_tests"],3)
        self.assertEqual({x.name:x.read_bytes() for x in f.out.iterdir()},before)

    def test_partial_checkpoint_is_blocked_and_preserved(self):
        f=self.f
        f.prepare()
        (f.out/"PREPARATION.json").unlink()
        r=self.inspect()
        self.assertEqual(r["state"],"BLOCKED")
        self.assertEqual(r["reason"],"PARTIAL_LOCAL_PREPARATION")
        self.assertTrue((f.out/"source.zip").is_file())
        self.assertFalse((f.out/"PREPARATION.json").exists())

    def test_complete_draft_reverified_without_writing(self):
        f=self.f
        f.prepare()
        f.bind()
        before={x.name:x.read_bytes() for x in f.out.iterdir()}
        r=self.inspect()
        self.assertEqual(r["state"],"DRAFT_VERIFIED_NO_AUTHORITY")
        self.assertEqual(r["configuration"],"EXACT_DRAFT_VERIFIED")
        self.assertEqual({x.name:x.read_bytes() for x in f.out.iterdir()},before)

    def test_complete_draft_without_fresh_drive_evidence_is_blocked(self):
        self.f.prepare()
        self.f.bind()
        r=self.inspect(False)
        self.assertEqual(r["state"],"BLOCKED")
        self.assertEqual(r["reason"],"CONFIGURATION_EVIDENCE_INCOMPLETE")

    def test_edited_draft_never_verified(self):
        f=self.f
        f.prepare()
        f.bind()
        path=f.out/"CONFIGURATION.json"
        value=json.loads(path.read_text())
        value["execution_authorized"]=True
        path.write_text(json.dumps(value))
        r=self.inspect()
        self.assertEqual(r["state"],"BLOCKED")
        self.assertEqual(r["reason"],"CONFIGURATION_CHANGED")
        self.assertTrue(json.loads(path.read_text())["execution_authorized"])

    def test_bad_drive_and_ambiguous_ref_block(self):
        f=self.f
        f.prepare()
        original=copy.deepcopy(f.metadata)
        f.metadata["shared"]=True
        self.assertEqual(self.inspect()["reason"],"DRIVE_BINDING_MISMATCH")
        f.metadata=original
        f.endpoints[f.trigger_ref]*=2
        self.assertEqual(self.inspect()["reason"],"TRIGGER_REF_AMBIGUOUS")

    def test_opened_event_or_owner_drift_not_resume(self):
        f=self.f
        f.prepare()
        f.endpoints[f.query]=[{"number":42,"state":"closed"}]
        self.assertEqual(self.inspect()["reason"],"TRIGGER_ALREADY_OPENED")
        f.endpoints[f.query]=[]
        r=self.inspect(snapshots=[f.snap,f.snap|{"tree":"f"*40}])
        self.assertEqual(r["state"],"BLOCKED")
        self.assertEqual(r["reason"],"PREPARATION_CHANGED")

    def test_owner_block_not_reported_as_missing(self):
        r=self.inspect(False,snapshots=[p.pilot.PreparationBlocked("OWNER_NOT_ELIGIBLE")])
        self.assertEqual(r["state"],"BLOCKED")
        self.assertEqual(r["failed_phase"],"OWNER")
        self.assertEqual(r["reason"],"OWNER_NOT_ELIGIBLE")

    def test_missing_trigger_evidence_does_not_infer_authority(self):
        self.f.prepare()
        r=self.inspect(False)
        self.assertEqual(r["state"],"INCOMPLETE_PREPARATION_NO_AUTHORITY")
        self.assertEqual(r["drive"],"NOT_VERIFIED")
        self.assertEqual(r["trigger"],"UNOPENED_REF_VERIFIED")


if __name__=="__main__":
    unittest.main()
