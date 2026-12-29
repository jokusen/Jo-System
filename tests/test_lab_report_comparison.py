import json
import tempfile
import unittest
from pathlib import Path
from JoLight.lab_control import compare_sessions, configuration_digest, report_session, repeatability_snapshot
from JoLight.test_reporting import TestReportStore


class LabReportComparisonTests(unittest.TestCase):
    def _seed_repeatability_session(
            self, store, session_id, *, status="pass", confidence=0.5,
            reference_health="healthy", learning_status="simulated",
            learning_runner="shared_autonomous_learning_executor",
            group_status="simulated", knowledge_fact="same",
            include_brightness=True, include_audit_provenance=False,
            audit_status="candidate"):
        folder = store.create(session_id, {
            "schema": "jolight.test-session/v1",
            "session_id": session_id,
            "profile_id": "synthetic-rig",
            "profile_version": 1,
            "started_at": "2020-01-01T00:00:00Z",
            "ended_at": "2020-01-01T00:00:01Z",
            "state": "complete",
            "result": "pass" if status == "pass" else "fail",
            "errors": [],
            "history": ["idle", "complete"],
            "build": {"version": "test", "commit_sha": "a" * 40, "dirty": False},
            "cameras": [{
                "role": "calcam", "state": "CAMERA_READY", "ready": True,
                "details": {"device_id": "synthetic-calcam"},
            }],
        })
        configuration = {
            "schema": "jolight.lab-control/v1",
            "mode": "dry-run",
            "profile": {
                "profile_id": "synthetic-rig",
                "tests": {"groups": True, "autonomous_learning": True},
            },
            "patch_snapshot": [{"fixture_id": "fixture-1"}],
        }
        store.write_json(session_id, "run-config.json", {
            "schema": "jolight.lab-run-config/v1",
            "run_id": session_id,
            "configuration_digest": configuration_digest(configuration),
            "configuration": configuration,
            "repeat": {"group_id": "repeat-x", "index": 1, "count": 2},
        })
        features = {"sharpness": 100.0}
        if include_brightness:
            features["brightness"] = confidence
        store.write_json(session_id, "fixtures.json", {
            "fixtures": [{
                "fixture_id": "fixture-1",
                "status": status,
                "patch_status": "verified" if status == "pass" else "suspect",
                "confidence": confidence,
                "probe_count": 2,
                "retry_count": 1,
                "errors": [],
                "contributor_roles": ["calcam"],
                "observations": [{
                    "measurement_id": "dimmer:reference",
                    "camera_role": "calcam",
                    "camera_device_id": "synthetic-calcam",
                    "source_type": "calcam",
                    "result_state": "captured",
                    "health_state": reference_health,
                    "recovered": False,
                    "features": features,
                }],
            }],
        })
        store.write_json(session_id, "groups.json", {
            "status": group_status,
            "fixture_count": 1,
            "run_id": session_id,
        })
        store.write_json(session_id, "learning.json", {
            "status": learning_status,
            "runner": learning_runner,
            "fixtures": [{
                "fixture_id": "fixture-1", "profile": "spotone_11",
                "planned_probes": 3, "executed_probes": 1,
                "state": "complete", "simulation_output": True,
            }],
        })
        knowledge = folder / "learning-artifacts"
        knowledge.mkdir()
        (knowledge / "01-knowledge.json").write_text(
            json.dumps({
                "schema": "fixture-knowledge/v1",
                "run_id": session_id,
                "fact": knowledge_fact,
            }) + "\n",
            encoding="utf-8",
        )
        if include_audit_provenance:
            (knowledge / "01-latest-audit.json").write_text(
                json.dumps({
                    "schema_version": 1,
                    "session_id": session_id,
                    "probes": [{
                        "status": audit_status,
                        "request_time": "2020-01-01T00:00:00Z",
                        "receive_time": "2020-01-01T00:00:01Z",
                        "evidence_id": f"evidence-{session_id}",
                        "research_source_ids": [
                            f"{session_id}:dimmer:sample:calcam:{session_id}:frame"
                        ],
                    }],
                }) + "\n",
                encoding="utf-8",
            )
        store.finalize(session_id, store.read_session(session_id))
        return folder

    def test_comparison_rejects_tampered_knowledge_artifact(self):
        with tempfile.TemporaryDirectory() as td:
            store=TestReportStore(td)
            folder=self._seed_repeatability_session(store,"run-a")
            self._seed_repeatability_session(store,"run-b")
            (folder/"learning-artifacts"/"01-knowledge.json").write_text('{"fact":"different"}')
            with self.assertRaisesRegex(ValueError,"ARTIFACT_DIGEST_MISMATCH"):
                compare_sessions(store,["run-a","run-b"])

    def test_manifest_cannot_point_outside_session_even_with_matching_hash(self):
        import hashlib
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);store=TestReportStore(root/"reports")
            folder=self._seed_repeatability_session(store,"run-a")
            outside=store.root/"outside.json";outside.write_text('{"synthetic":true}')
            path=folder/"manifest.json";manifest=json.loads(path.read_text())
            manifest["files"]["../outside.json"]=hashlib.sha256(outside.read_bytes()).hexdigest()
            path.write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                report_session(store,"run-a")

    def test_build_identity_changes_make_completed_runs_inconsistent(self):
        with tempfile.TemporaryDirectory() as td:
            store=TestReportStore(td)
            self._seed_repeatability_session(store,"run-a")
            self._seed_repeatability_session(store,"run-b")
            store.finalize("run-b",{"build":{"version":"new","commit_sha":"b"*40,"dirty":False}})
            self.assertFalse(compare_sessions(store,["run-a","run-b"])["consistent"])

    def test_duplicate_run_ids_do_not_count_as_repeatability(self):
        with tempfile.TemporaryDirectory() as td:
            store=TestReportStore(td)
            self._seed_repeatability_session(store,"run-a")
            with self.assertRaises(ValueError):
                compare_sessions(store,["run-a","run-a"])

    def test_completed_run_with_unknown_build_is_not_comparable(self):
        with tempfile.TemporaryDirectory() as td:
            store=TestReportStore(td)
            self._seed_repeatability_session(store,"run-a")
            self._seed_repeatability_session(store,"run-b")
            store.finalize("run-b",{"build":{"version":"test","commit_sha":"a"*40,"dirty":True}})
            with self.assertRaisesRegex(ValueError,"BUILD_IDENTITY_UNVERIFIABLE"):
                compare_sessions(store,["run-a","run-b"])

    def test_comparison_artifact_never_overwrites_same_id(self):
        from JoLight.lab_control import write_comparison_artifact
        with tempfile.TemporaryDirectory() as td:
            path=write_comparison_artifact(td,{"comparison_id":"synthetic","result":"first"})
            before=path.read_bytes()
            with self.assertRaises(FileExistsError):
                write_comparison_artifact(td,{"comparison_id":"synthetic","result":"second"})
            self.assertEqual(before,path.read_bytes())

    def test_report_refuses_configuration_from_another_run(self):
        with tempfile.TemporaryDirectory() as td:
            store=TestReportStore(td)
            folder=self._seed_repeatability_session(store,"run-a")
            cfg=json.loads((folder/"run-config.json").read_text())
            cfg["run_id"]="other"
            store.write_json("run-a","run-config.json",cfg)
            store.finalize("run-a",store.read_session("run-a"))
            with self.assertRaises(ValueError):
                report_session(store,"run-a")

    def test_run_config_digest_binds_motion_and_role_parameters(self):
        from JoLight.test_models import (TestProfile,FixtureSelection,CameraRequirements,
            OutputRequirements,SafetyRequirements,TestSelection)
        from JoLight.fixtures import FixturePatch
        from JoLight.lab_control import normalized_run_configuration
        profile=TestProfile("jolight.test-profile/v1","synthetic",1,FixtureSelection(),
                            CameraRequirements(("calcam",)),OutputRequirements("null",1),
                            SafetyRequirements(5,1),"none",TestSelection())
        first=FixturePatch("synthetic","spotone_11",1,invert_pan=False)
        second=FixturePatch("synthetic","spotone_11",1,invert_pan=True)
        a=configuration_digest(normalized_run_configuration(profile,[first]))
        b=configuration_digest(normalized_run_configuration(profile,[second]))
        self.assertNotEqual(a,b)

    def test_missing_field_does_not_equal_literal_missing_marker(self):
        from JoLight.lab_control import _diff_values
        differences=[]
        _diff_values("",{},{"field":"<missing>"},baseline_run_id="a",run_id="b",result=differences)
        self.assertEqual(len(differences),1)

    def test_changed_sample_acquisition_health_is_not_repeatable(self):
        with tempfile.TemporaryDirectory() as td:
            store=TestReportStore(td)
            for run,health,recovered in (("run-a","healthy",False),("run-b","degraded",True)):
                folder=self._seed_repeatability_session(store,run)
                row=json.loads((folder/"fixtures.json").read_text())
                sample=dict(row["fixtures"][0]["observations"][0],
                            measurement_id="dimmer:sample",health_state=health,recovered=recovered)
                row["fixtures"][0]["observations"].append(sample)
                store.write_json(run,"fixtures.json",row)
                store.finalize(run,store.read_session(run))
            result=compare_sessions(store,["run-a","run-b"])
            self.assertFalse(result["consistent"])
            self.assertTrue(any("sample_observations" in d["field"] for d in result["differences"]))

    def test_stable_device_uuid_is_not_normalized_away(self):
        with tempfile.TemporaryDirectory() as td:
            store=TestReportStore(td)
            for run,identity in (("run-a","11111111-1111-4111-8111-111111111111"),
                                 ("run-b","22222222-2222-4222-8222-222222222222")):
                folder=self._seed_repeatability_session(store,run)
                path=folder/"learning-artifacts"/"01-knowledge.json"
                path.write_text(json.dumps({"identity":{"device_instance_id":identity},"fact":"same"}))
                store.finalize(run,store.read_session(run))
            self.assertFalse(compare_sessions(store,["run-a","run-b"])["consistent"])

    def test_report_inventory_and_numeric_spread_do_not_create_semantic_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            self._seed_repeatability_session(store, "run-a", confidence=0.25)
            self._seed_repeatability_session(store, "run-b", confidence=0.75)
            report = report_session(store, "run-a")
            paths = {item["path"] for item in report["artifacts"]}
            self.assertIn("run-config.json", paths)
            self.assertIn("manifest.json", paths)
            self.assertEqual(report["devices"][0]["device_id"], "synthetic-calcam")

            comparison = compare_sessions(store, ["run-a", "run-b"])
            self.assertTrue(comparison["consistent"], comparison["differences"])
            metric = comparison["numeric_spread"]["fixture:fixture-1:confidence"]
            self.assertEqual(metric["spread"], 0.5)
            self.assertFalse(metric["semantic_failure"])

    def test_report_rejects_unfinalized_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            store.create("run-a", {
                "session_id": "run-a", "state": "fixture_tests",
                "result": None, "errors": [],
            })
            with self.assertRaisesRegex(ValueError, "REPORT_NOT_FINALIZED"):
                report_session(store, "run-a")

    def test_compare_rejects_manifested_artifact_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            first = self._seed_repeatability_session(store, "run-a")
            self._seed_repeatability_session(store, "run-b")
            (first / "fixtures.json").write_text("{truncated", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "ARTIFACT_DIGEST_MISMATCH:fixtures.json"):
                compare_sessions(store, ["run-a", "run-b"])

    def test_compare_surfaces_categorical_fixture_difference(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            self._seed_repeatability_session(store, "run-a", status="pass")
            self._seed_repeatability_session(store, "run-b", status="fail")
            comparison = compare_sessions(store, ["run-a", "run-b"])
            self.assertFalse(comparison["consistent"])
            self.assertTrue(any(
                "fixtures" in item["field"] and "status" in item["field"]
                for item in comparison["differences"]
            ))

    def test_compare_surfaces_reference_health_learning_and_group_semantics(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            self._seed_repeatability_session(store, "run-a")
            self._seed_repeatability_session(
                store, "run-b", reference_health="degraded",
                learning_status="failed", group_status="warn",
            )
            comparison = compare_sessions(store, ["run-a", "run-b"])
            fields = {item["field"] for item in comparison["differences"]}
            self.assertFalse(comparison["consistent"])
            self.assertTrue(any(
                "reference_selection" in field and "health_state" in field
                for field in fields
            ))
            self.assertTrue(any(field.startswith("learning.status") for field in fields))
            self.assertTrue(any(field.startswith("groups.result.status") for field in fields))

    def test_knowledge_digest_ignores_run_id_but_detects_changed_fact(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            self._seed_repeatability_session(store, "run-a", knowledge_fact="same")
            self._seed_repeatability_session(store, "run-b", knowledge_fact="same")
            self.assertTrue(compare_sessions(store, ["run-a", "run-b"])["consistent"])

        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            self._seed_repeatability_session(store, "run-a", knowledge_fact="alpha")
            self._seed_repeatability_session(store, "run-b", knowledge_fact="beta")
            comparison = compare_sessions(store, ["run-a", "run-b"])
            self.assertFalse(comparison["consistent"])
            self.assertTrue(any(
                item["field"].endswith("semantic_sha256")
                for item in comparison["differences"]
            ))

    def test_audit_digest_normalizes_per_run_provenance(self):
        run_a = "test-" + ("a" * 32)
        run_b = "test-" + ("b" * 32)
        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            self._seed_repeatability_session(
                store, run_a, include_audit_provenance=True, audit_status="candidate")
            self._seed_repeatability_session(
                store, run_b, include_audit_provenance=True, audit_status="candidate")
            comparison = compare_sessions(store, [run_a, run_b])
            self.assertTrue(comparison["consistent"], comparison["differences"])

        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            self._seed_repeatability_session(
                store, run_a, include_audit_provenance=True, audit_status="candidate")
            self._seed_repeatability_session(
                store, run_b, include_audit_provenance=True, audit_status="rejected")
            comparison = compare_sessions(store, [run_a, run_b])
            self.assertFalse(comparison["consistent"])
            self.assertTrue(any(
                item["field"].endswith("semantic_sha256")
                for item in comparison["differences"]
            ))

    def _seed_early_terminal_session(self, store, session_id, *, state="blocked"):
        store.create(session_id, {
            "schema": "jolight.test-session/v1",
            "session_id": session_id,
            "profile_id": "synthetic-rig",
            "state": state,
            "result": "fail" if state == "blocked" else "safety_abort",
            "errors": [state.upper()],
            "history": ["idle", state],
        })
        configuration = {
            "schema": "jolight.lab-control/v1",
            "mode": "dry-run",
            "profile": {
                "profile_id": "synthetic-rig",
                "tests": {"groups": True, "autonomous_learning": True},
            },
            "patch_snapshot": [{"fixture_id": "fixture-1"}],
        }
        store.write_json(session_id, "run-config.json", {
            "schema": "jolight.lab-run-config/v1",
            "run_id": session_id,
            "configuration_digest": configuration_digest(configuration),
            "configuration": configuration,
            "repeat": {"group_id": "repeat-x", "index": 1, "count": 2},
        })
        store.finalize(session_id, store.read_session(session_id))

    def test_compare_accepts_early_terminal_runs_without_fixture_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            self._seed_early_terminal_session(store, "blocked-a", state="blocked")
            self._seed_early_terminal_session(store, "blocked-b", state="blocked")
            comparison = compare_sessions(store, ["blocked-a", "blocked-b"])
            self.assertTrue(comparison["consistent"], comparison["differences"])
            snapshot = repeatability_snapshot(store, "blocked-a")
            self.assertFalse(
                snapshot["categorical"]["artifact_presence"]["fixtures"]
            )

        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            self._seed_early_terminal_session(store, "blocked-a", state="blocked")
            self._seed_early_terminal_session(store, "failed-b", state="failed_safe")
            comparison = compare_sessions(store, ["blocked-a", "failed-b"])
            self.assertFalse(comparison["consistent"])
            self.assertTrue(any(
                item["field"] == "state" for item in comparison["differences"]
            ))

    def test_missing_numeric_measurement_is_semantic_difference(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TestReportStore(Path(tmp))
            self._seed_repeatability_session(store, "run-a", include_brightness=True)
            self._seed_repeatability_session(store, "run-b", include_brightness=False)
            comparison = compare_sessions(store, ["run-a", "run-b"])
            self.assertFalse(comparison["consistent"])
            metric = "observation:fixture-1:dimmer:reference:calcam:brightness"
            self.assertTrue(comparison["numeric_spread"][metric]["semantic_failure"])
            self.assertIn("run-b", comparison["numeric_spread"][metric]["missing_runs"])
            self.assertTrue(any(
                "numeric_presence" in item["field"]
                for item in comparison["differences"]
            ))

