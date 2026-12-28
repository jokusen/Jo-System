import tempfile
import json
import threading
import unittest
from pathlib import Path

from JoLight.autonomous_learning import AutonomousLearningExecutor
from JoLight.autonomous_learning_planner import plan_learning
from JoLight.camera_observation import CameraObservation
from JoLight.fixture_knowledge import Capability, FixtureIdentity
from JoLight.fixture_research_integration import (
    Acceptance, ResearchProvenance, ResearchSample, ResearchStep,
    evaluate_research,
)
from JoLight.outputs import NullOutput
from JoLight.kicam_transport import UnifiedFrame
from JoLight.vision_observations import Observation, ObservationKind, ObservationStatus


class MemoryProbeOutput:
    def __init__(self): self.applied=[]; self.dark=[]
    def apply_probe(self,state): self.applied.append(state)
    def safe_dark(self,state): self.dark.append(state)


class AutonomousLearningV1Tests(unittest.TestCase):
    def setUp(self):
        self.identity=FixtureIdentity("Purelight","MUVY SpotOne","11ch",11,"spotone_11")
        self.plan=plan_learning(self.identity,None,(ResearchStep("dimmer",8,128,Capability.DIMMER,"Dimmer",True,None),))
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
    def build(self,output=NullOutput(),sink=lambda candidate:None,path=None):
        def observe(probe,session):
            frame=UnifiedFrame("cal-1","calcam","2026-09-27T00:00:00Z",1,2,b"\xff\xd8x\xff\xd9",640,480,1)
            yield CameraObservation.from_frame(frame,observation_id=f"{probe.step.step_id}:calcam",measurement_id=probe.step.step_id,session_id=session,software_provenance="git",features={"brightness_change":True})
        observe.prepare_probe = lambda probe, session: None
        observe.reference_ready = lambda probe, session: True
        return AutonomousLearningExecutor(self.plan,output,observe,
            lambda probe,evidence:{"candidate":{"capability":"dimmer"},"status":"candidate"},sink,
            path or Path(self.tmp.name)/"audit.json",software_provenance="git:test")
    def test_dry_run_completes_camera_evidence_candidate_and_audit(self):
        candidates=[]; run=self.build(sink=candidates.append); run.start(); audit=run.run_next()
        self.assertEqual(run.state,"finished"); self.assertTrue(audit.candidate_only)
        # An arbitrary callback mapping is audited but cannot bypass the
        # evaluate_research validation seal and reach Fixture Knowledge.
        self.assertEqual(candidates,[]); self.assertEqual(audit.knowledge_candidate,{})
        self.assertTrue((Path(self.tmp.name)/"audit.json").exists())
    def test_real_output_default_off_and_explicit_whole_session_authority(self):
        output=MemoryProbeOutput(); run=self.build(output)
        with self.assertRaises(PermissionError): run.start()
        run.authorize_real_output(local_operator_confirmed=True); run.start(); run.run_next()
        self.assertEqual(output.applied,[{8:128}]); self.assertTrue(output.dark)

    def test_authorization_flags_require_literal_confirmations(self):
        output = MemoryProbeOutput()
        run = self.build(output)
        with self.assertRaises(PermissionError):
            run.authorize_real_output(local_operator_confirmed="false")
        self.assertFalse(run.real_output_authorized)
        motion = ResearchStep("pan", 1, 128, Capability.PAN, "Pan")
        run.plan = plan_learning(self.identity, None, (motion,))
        with self.assertRaises(PermissionError):
            run.authorize_real_output(local_operator_confirmed=True, mechanical_clearance_confirmed="false")
        self.assertFalse(run.real_output_authorized)
        self.assertEqual(output.applied, [])

    def test_finished_run_revokes_authority_and_only_reports_unverified_camera_data(self):
        run = self.build(MemoryProbeOutput())
        run.authorize_real_output(local_operator_confirmed=True)
        run.start()
        audit = run.run_next()
        self.assertEqual(run.state, "finished")
        self.assertFalse(run.real_output_authorized)
        self.assertFalse(audit.real_camera_observation)

    def test_zero_budget_never_selects_a_probe(self):
        run = self.build()
        run.max_total_probes = 0
        # The constructor must respect the same explicit zero budget.
        another = AutonomousLearningExecutor(
            run.plan, run.output, run.observation_provider, run.research,
            run.candidate_sink, run.audit_path, max_total_probes=0)
        another.start()
        self.assertIsNone(another.run_next())
        self.assertEqual(another.state, "finished")
        self.assertEqual(another.audits, [])

    def test_changed_prepared_plan_does_not_inherit_adapter_authority(self):
        output = MemoryProbeOutput()
        run = self.build(output)
        run.authorize_real_output(local_operator_confirmed=True)
        run.start()
        changed = ResearchStep("dimmer", 8, 200, Capability.DIMMER, "Dimmer")
        run.plan = plan_learning(self.identity, None, (changed,))
        with self.assertRaises(PermissionError):
            run.run_next()
        self.assertFalse(run.real_output_authorized)
        self.assertEqual(output.applied, [])

    def test_preflight_failure_revokes_authority_without_transmitting(self):
        class BrokenSnapshot(MemoryProbeOutput):
            def fixture_state(self):
                raise OSError("snapshot unavailable")
        output = BrokenSnapshot()
        run = self.build(output)
        run.authorize_real_output(local_operator_confirmed=True)
        run.start()
        with self.assertRaisesRegex(OSError, "snapshot unavailable"):
            run.run_next()
        self.assertEqual(run.state, "error")
        self.assertFalse(run.real_output_authorized)
        self.assertEqual(output.applied, [])

    def test_terminal_session_cannot_be_authorized_again(self):
        run = self.build(MemoryProbeOutput())
        run.authorize_real_output(local_operator_confirmed=True)
        run.start()
        run.run_next()
        with self.assertRaises(RuntimeError):
            run.authorize_real_output(local_operator_confirmed=True)
        self.assertFalse(run.real_output_authorized)

    def test_motion_direction_or_mislabelled_motion_channel_requires_clearance(self):
        for capability in (Capability.MOVEMENT, Capability.DIMMER):
            with self.subTest(capability=capability):
                output = MemoryProbeOutput()
                run = self.build(output)
                step = ResearchStep("axis", 1, 255, capability, "axis")
                run.plan = plan_learning(self.identity, None, (step,))
                self.assertTrue(run.plan.probes)
                with self.assertRaises(PermissionError):
                    run.authorize_real_output(local_operator_confirmed=True)
                self.assertEqual(output.applied, [])

    def test_washq_maximum_color_endpoint_has_distinct_safe_reference(self):
        identity = FixtureIdentity("Purelight", "MUVY WashQ", "14ch", 14, "washq_14")
        for channel, capability in ((7, Capability.RGB), (8, Capability.RGB),
                                    (9, Capability.RGB), (10, Capability.RGBW)):
            with self.subTest(channel=channel):
                run = self.build()
                step = ResearchStep("color", channel, 255, capability, "color")
                run.plan = plan_learning(identity, None, (step,))
                probe = run.next_probe
                reference = run._reference_probe_state(probe)
                test = run._probe_state(probe)
                self.assertNotEqual(reference, test)
                self.assertEqual(reference[6], test[6])
                self.assertNotEqual(reference[channel], test[channel])

    def test_output_replacement_is_rejected_until_transmitting_adapter_is_dark(self):
        output=MemoryProbeOutput(); run=self.build(output); entered=threading.Event(); release=threading.Event()
        original=run.observation_provider
        def blocked(probe, session): entered.set(); release.wait(2); return tuple(original(probe, session))
        blocked.prepare_probe=original.prepare_probe; blocked.reference_ready=original.reference_ready
        run.observation_provider=blocked
        run.authorize_real_output(local_operator_confirmed=True); run.start()
        worker=threading.Thread(target=run.run_next); worker.start(); self.assertTrue(entered.wait(1))
        with self.assertRaisesRegex(RuntimeError, "active probe"):
            run.output=MemoryProbeOutput()
        release.set(); worker.join(2)
        self.assertTrue(output.dark)

    def test_concurrent_run_next_is_rejected_before_duplicate_selection(self):
        run=self.build(); entered=threading.Event(); release=threading.Event()
        original=run.observation_provider
        def blocked(probe, session): entered.set(); release.wait(2); return tuple(original(probe, session))
        blocked.prepare_probe=original.prepare_probe; blocked.reference_ready=original.reference_ready
        run.observation_provider=blocked; run.start()
        worker=threading.Thread(target=run.run_next); worker.start(); self.assertTrue(entered.wait(1))
        with self.assertRaisesRegex(RuntimeError, "already in progress"):
            run.run_next()
        release.set(); worker.join(2)
        self.assertEqual(len(run.audits), 1)

    def test_blackout_during_audit_persist_prevents_candidate_publication(self):
        published=[]; entered=threading.Event(); release=threading.Event(); errors=[]
        run=self.build(MemoryProbeOutput(), sink=published.append)
        run._validated_candidate=lambda probe,evidence,result:{"capability":"dimmer"}
        original_persist=run._persist
        def blocked_persist():
            entered.set(); release.wait(2); original_persist()
        run._persist=blocked_persist
        run.authorize_real_output(local_operator_confirmed=True); run.start()
        worker=threading.Thread(target=lambda: self._capture_error(run.run_next, errors))
        worker.start(); self.assertTrue(entered.wait(1)); run.blackout(); release.set(); worker.join(2)
        self.assertEqual(published, [])
        self.assertEqual(run.state, "blackout")

    def test_candidate_commit_and_cancellation_have_one_linearization_boundary(self):
        for cancel_name in ("blackout", "abort"):
            with self.subTest(cancel=cancel_name):
                published = []
                sink_entered = threading.Event()
                finish_sink = threading.Event()
                cancel_finished = threading.Event()
                worker_errors = []
                cancel_errors = []
                output = MemoryProbeOutput()

                def blocked_sink(candidate):
                    sink_entered.set()
                    finish_sink.wait(2)
                    published.append(candidate)

                run = self.build(output, sink=blocked_sink)
                run._validated_candidate = lambda probe, evidence, result: {
                    "capability": "dimmer"
                }
                run.authorize_real_output(local_operator_confirmed=True)
                run.start()
                worker = threading.Thread(
                    target=lambda: self._capture_error(run.run_next, worker_errors))
                worker.start()
                self.assertTrue(sink_entered.wait(1))
                dark_before_cancel = len(output.dark)

                def cancel():
                    try:
                        getattr(run, cancel_name)()
                    except Exception as exc:
                        cancel_errors.append(exc)
                    finally:
                        cancel_finished.set()

                canceller = threading.Thread(target=cancel)
                canceller.start()
                self.assertTrue(self._wait_for(
                    lambda: len(output.dark) > dark_before_cancel))
                self.assertFalse(
                    cancel_finished.wait(.05),
                    "cancellation must not linearize inside an in-flight commit",
                )
                finish_sink.set()
                worker.join(2)
                canceller.join(2)

                self.assertFalse(worker.is_alive())
                self.assertFalse(canceller.is_alive())
                self.assertEqual(cancel_errors, [])
                self.assertEqual(published, [{"capability": "dimmer"}])
                self.assertEqual(
                    run.state, "blackout" if cancel_name == "blackout" else "aborted")

    @staticmethod
    def _wait_for(predicate, timeout=1.0):
        event = threading.Event()
        deadline_steps = int(timeout / .01)
        for _ in range(deadline_steps):
            if predicate():
                return True
            event.wait(.01)
        return predicate()

    @staticmethod
    def _capture_error(operation, errors):
        try: operation()
        except Exception as exc: errors.append(exc)

    def test_real_pan_tilt_plan_requires_separate_mechanical_clearance(self):
        motion = ResearchStep("pan", 1, 255, Capability.PAN, "Pan", True, None)
        run = self.build(MemoryProbeOutput())
        run.plan = plan_learning(self.identity, None, (motion,))
        with self.assertRaisesRegex(PermissionError, "mechanical clearance"):
            run.authorize_real_output(local_operator_confirmed=True)
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        self.assertTrue(run.real_output_authorized)

    def test_start_rejects_missing_observation_provider(self):
        run = self.build(); run.observation_provider = None
        with self.assertRaisesRegex(RuntimeError, "observation provider"):
            run.start()
        self.assertEqual(run.state, "prepared")

    def test_stale_camera_evidence_from_old_executor_session_is_rejected(self):
        run = self.build()
        def stale(probe, session):
            frame=UnifiedFrame("cal-1","calcam","2026-09-27T00:00:00Z",1,2,
                               b"\xff\xd8x\xff\xd9",640,480,1)
            return (CameraObservation.from_frame(
                frame, observation_id=f"{probe.step.step_id}:calcam",
                measurement_id=probe.step.step_id, session_id="old-session",
                software_provenance="git", features={"fixture_response": True}),)
        run.observation_provider = stale; run.start()
        with self.assertRaisesRegex(ValueError, "executor session"):
            run.run_next()

    def test_stale_measurement_id_aborts_before_research(self):
        run = self.build()
        original = run.observation_provider
        calls = []
        def stale(probe, session):
            from dataclasses import replace
            return tuple(replace(item, measurement_id="another-probe")
                         for item in original(probe, session))
        run.observation_provider = stale
        run.research = lambda probe, evidence: (calls.append(probe) or {})
        run.start()
        with self.assertRaisesRegex(ValueError, "measurement"):
            run.run_next()
        self.assertEqual(calls, [])
        self.assertEqual(run.state, "error")

    def test_candidate_requires_current_research_session_and_exact_wrapper(self):
        def execute_case(stale=False, extra=False):
            run = self.build()
            step = run.plan.probes[0].step
            observation = Observation(
                ObservationKind.BRIGHTNESS, ObservationStatus.OBSERVED, 9000,
                {"delta": .5}, {}, (), (f"{step.step_id}:calcam",),
                "camera-1", "ref-1", "gen-1", "2026-09-27T00:00:00Z",
                {"exposure": 1, "gain": 1, "white_balance": [1, 1, 1], "mode": "fixed"},
            )
            report = evaluate_research(
                self.identity, ResearchProvenance("old-session" if stale else run.session_id,
                                                    "profile", "ref-1", "gen-1", "camera-1"),
                (step,), (ResearchSample("synthetic", step.step_id, 1, Acceptance.ACCEPTED, (observation,)),),
            )
            candidate = {"research_value": {"delta": .5}}
            if extra:
                candidate["physically_confirmed"] = True
            run.research = lambda probe, evidence: {
                "candidate": candidate, "report": report, "report_result": report.results[0]}
            run.start()
            return run.run_next().knowledge_candidate
        self.assertEqual(execute_case(), {"research_value": {"delta": .5}})
        self.assertEqual(execute_case(stale=True), {})
        self.assertEqual(execute_case(extra=True), {})

    def _research_for_current_probe(self, run, probe, *, value=None, kind=ObservationKind.BRIGHTNESS):
        value = {"delta": .5} if value is None else value
        observation = Observation(
            kind, ObservationStatus.OBSERVED, 9000, value, {}, (),
            (f"{probe.step.step_id}:calcam",), "camera-1", "ref-1", "gen-1",
            "2026-09-27T00:00:00Z",
            {"exposure": 1, "gain": 1, "white_balance": [1, 1, 1], "mode": "fixed"},
        )
        report = evaluate_research(
            run.plan.identity, ResearchProvenance(run.session_id, "profile", "ref-1", "gen-1", "camera-1"),
            (probe.step,),
            (ResearchSample("synthetic", probe.step.step_id, 1, Acceptance.ACCEPTED, (observation,)),),
        )
        return {"candidate": report.results[0].value, "report": report, "report_result": report.results[0]}

    def test_corroborating_camera_does_not_become_primary_research_source(self):
        run = self.build()
        original = run.observation_provider
        def observe(probe, session):
            primary = tuple(original(probe, session))
            frame = UnifiedFrame("test-kicam", "kicam_left", "2026-09-27T00:00:00Z", 1, 2,
                                 b"\xff\xd8x\xff\xd9", 640, 480, 1)
            other = CameraObservation.from_frame(
                frame, observation_id=f"{probe.step.step_id}:kicam_left",
                measurement_id=probe.step.step_id, session_id=session,
                software_provenance="git", features={"brightness_change": True})
            return primary + (other,)
        run.observation_provider = observe
        run.research = lambda probe, evidence: self._research_for_current_probe(run, probe)
        run.start()
        self.assertEqual(run.run_next().knowledge_candidate, {"delta": .5})

    def test_nested_validated_candidate_is_plain_json_in_durable_audit(self):
        run = self.build()
        step = ResearchStep("pan", 1, 128, Capability.PAN, "Pan")
        run.plan = plan_learning(self.identity, None, (step,))
        nested = {"centroid": {"x": .2, "y": .3}}
        run.research = lambda probe, evidence: self._research_for_current_probe(
            run, probe, value=nested, kind=ObservationKind.MOVEMENT)
        run.start()
        audit = run.run_next()
        self.assertEqual(audit.knowledge_candidate, nested)
        self.assertEqual(json.loads(run.audit_path.read_text())["probes"][0]["knowledge_candidate"], nested)

    def test_replan_cannot_expand_budget_or_helper_scope(self):
        output = MemoryProbeOutput()
        run = self.build(output)
        steps = (ResearchStep("pan", 1, 128, Capability.PAN, "Pan"),
                 ResearchStep("tilt", 3, 64, Capability.TILT, "Tilt"))
        original_plan = plan_learning(self.identity, None, steps)
        run.plan = original_plan
        run.max_total_probes = 1
        run.dependency_overrides = {8: 128}
        run._validated_candidate = lambda probe, evidence, raw_result: {"capability": "synthetic"}
        def replan():
            run.max_total_probes = 2
            run.dependency_overrides[8] = 191
            return original_plan
        run.replan_provider = replan
        run.authorize_real_output(local_operator_confirmed=True, mechanical_clearance_confirmed=True)
        run.start()
        run.run_next()
        self.assertFalse(run.real_output_authorized)
        self.assertEqual(run.state, "paused")
        with self.assertRaises(RuntimeError):
            run.run_next()
        self.assertTrue(all(state.get(8, 128) == 128 for state in output.applied))

    def test_primary_observation_id_can_be_a_provider_frame_id(self):
        run = self.build()
        original = run.observation_provider
        def observe(probe, session):
            from dataclasses import replace
            return tuple(replace(item, observation_id="synthetic-frame-uuid")
                         for item in original(probe, session))
        run.observation_provider = observe
        def research(probe, evidence):
            observation = Observation(
                ObservationKind.BRIGHTNESS, ObservationStatus.OBSERVED, 9000,
                {"delta": .5}, {}, (), ("synthetic-frame-uuid",),
                "camera-1", "ref-1", "gen-1", "2026-09-27T00:00:00Z",
                {"exposure": 1, "gain": 1, "white_balance": [1, 1, 1], "mode": "fixed"},
            )
            report = evaluate_research(
                self.identity, ResearchProvenance(run.session_id, "profile", "ref-1", "gen-1", "camera-1"),
                (probe.step,), (ResearchSample("synthetic", probe.step.step_id, 1,
                                             Acceptance.ACCEPTED, (observation,)),))
            return {"candidate": {"delta": .5}, "report": report, "report_result": report.results[0]}
        run.research = research
        run.start()
        self.assertEqual(run.run_next().knowledge_candidate, {"delta": .5})

    def test_unsafe_preflight_releases_adapter_and_cleanup_once(self):
        from dataclasses import replace
        released = []
        class Output(MemoryProbeOutput):
            def release(self):
                released.append("adapter")
        output = Output()
        run = self.build(output)
        probe = run.plan.probes[0]
        speed = ResearchStep("speed", 9, 64, Capability.MOVEMENT_SPEED, "Speed")
        run.plan = replace(run.plan, probes=(replace(probe, step=speed),))
        run.cleanup = lambda: released.append("callback")
        run.authorize_real_output(local_operator_confirmed=True, mechanical_clearance_confirmed=True)
        run.start()
        with self.assertRaises(ValueError):
            run.run_next()
        self.assertEqual(released, ["adapter", "callback"])
        self.assertFalse(run.real_output_authorized)
        self.assertEqual(output.applied, [])

    def test_candidate_must_match_current_fixture_probe_and_fused_sources(self):
        run = self.build(); probe = run.plan.probes[0]
        observation = Observation(
            ObservationKind.BRIGHTNESS, ObservationStatus.OBSERVED, 9000,
            {"delta": .5}, {}, (), (f"{probe.step.step_id}:calcam",), "camera-1", "ref-1", "gen-1",
            "2026-09-27T00:00:00Z",
            {"exposure": 1, "gain": 1, "white_balance": [1, 1, 1], "mode": "fixed"},
        )
        report = evaluate_research(
            self.identity,
            ResearchProvenance(run.session_id, "profile", "ref-1", "gen-1", "camera-1"),
            (probe.step,),
            (ResearchSample("sample", probe.step.step_id, 1, Acceptance.ACCEPTED,
                            (observation,)),),
        )
        sealed = report.results[0]
        run.research = lambda current, evidence: {
            "candidate": {"delta": .5}, "report": report, "report_result": sealed,
        }
        accepted = []
        run.candidate_sink = accepted.append
        run.start(); run.run_next()
        self.assertEqual(accepted, [])
        self.assertEqual(run.audits[-1].knowledge_candidate, {"delta": .5})

        for mutation in ("candidate", "source", "fixture", "step"):
            retry = self.build(sink=accepted.append)
            changed_report = evaluate_research(
                self.identity, ResearchProvenance(retry.session_id, "profile", "ref-1", "gen-1", "camera-1"),
                (probe.step,), (ResearchSample("synthetic", probe.step.step_id, 1, Acceptance.ACCEPTED,
                                               (observation,)),))
            changed_result = changed_report.results[0]
            candidate = {"delta": .5}
            if mutation == "candidate": candidate = {"delta": .6}
            elif mutation == "source":
                object.__setattr__(changed_result, "source_ids", ("other",))
            elif mutation == "fixture":
                object.__setattr__(changed_report, "identity",
                                   FixtureIdentity("Other", "Fixture", "11ch", 11, "spotone_11"))
            elif mutation == "step":
                object.__setattr__(changed_result, "step_id", "other-step")
            retry.research = lambda current, evidence, c=candidate, r=changed_report, rr=changed_result: {
                "candidate": c, "report": r, "report_result": rr,
            }
            retry.start(); audit = retry.run_next()
            self.assertEqual(audit.knowledge_candidate, {}, mutation)
    def test_pause_resume_abort_and_blackout_no_auto_resume(self):
        run=self.build(); run.start(); run.pause(); run.resume(); run.blackout()
        with self.assertRaises(RuntimeError): run.start()
        self.assertEqual(run.state,"blackout")
        run2=self.build(); run2.start(); run2.abort(); self.assertEqual(run2.state,"aborted")
    def test_persistence_failure_fails_closed(self):
        path=Path(self.tmp.name)/"directory"; path.mkdir(); run=self.build(path=path); run.start()
        with self.assertRaises(OSError): run.run_next()
        self.assertEqual(run.state,"error"); self.assertFalse(run.real_output_authorized)

    def test_separate_executor_sessions_keep_separate_audits(self):
        path = Path(self.tmp.name) / "autonomous-learning-audit.json"
        for _ in range(2):
            run = self.build(path=path); run.start(); run.run_next()
        sessions = list((path.parent / "autonomous-learning-audits").glob("*.json"))
        self.assertEqual(len(sessions), 2)
        self.assertEqual(len({p.stem for p in sessions}), 2)

    def test_crafted_movement_speed_plan_cannot_execute_or_persist(self):
        run = self.build()
        speed = ResearchStep("speed", 9, 128, Capability.MOVEMENT_SPEED,
                             "Movement speed", True, None)
        from JoLight.autonomous_learning_planner import LearningPlan
        from dataclasses import replace
        run.plan = replace(run.plan, probes=(replace(run.plan.probes[0], step=speed),))
        run.start()
        with self.assertRaisesRegex(ValueError, "timed motion"):
            run.run_next()
        self.assertFalse(run.audit_path.exists())

    def test_blackout_during_observation_discards_in_flight_probe(self):
        run=self.build()
        def observe(probe,session):
            run.blackout()
            return ()
        run.observation_provider=observe; run.start()
        with self.assertRaisesRegex(RuntimeError,"cancelled by blackout"):
            run.run_next()
        self.assertEqual(run.state,"blackout"); self.assertEqual(run.index,0)
        self.assertEqual(run.audits,[])

    def test_manual_abort_during_observation_discards_in_flight_probe(self):
        run=self.build()
        def observe(probe,session):
            run.abort()
            return ()
        run.observation_provider=observe; run.start()
        with self.assertRaisesRegex(RuntimeError,"cancelled by operator abort"):
            run.run_next()
        self.assertEqual(run.state,"aborted"); self.assertEqual(run.index,0)
        self.assertEqual(run.audits,[])

    def test_cleanup_failure_has_already_revoked_authority(self):
        class BrokenDark(MemoryProbeOutput):
            def safe_dark(self,state): raise OSError("dark adapter failed")
        run=self.build(BrokenDark()); run.authorize_real_output(local_operator_confirmed=True)
        run.start()
        with self.assertRaises(OSError): run.run_next()
        self.assertEqual(run.state,"error"); self.assertFalse(run.real_output_authorized)

    def test_safe_dark_failure_does_not_hide_probe_failure(self):
        class BrokenOutput(MemoryProbeOutput):
            def apply_probe(self, state): raise ValueError("original probe failure")
            def safe_dark(self, state): raise OSError("secondary dark failure")
        run = self.build(BrokenOutput())
        run.authorize_real_output(local_operator_confirmed=True); run.start()
        with self.assertRaisesRegex(ValueError, "original probe failure"):
            run.run_next()

    def test_washq_dependency_uses_safe_dimmer_range_not_channel_name(self):
        identity = FixtureIdentity("Purelight", "MUVY WashQ", "14ch", 14, "washq_14")
        red = ResearchStep("red", 7, 255, Capability.RGB, "Red", True, None)
        run = self.build(); run.plan = plan_learning(identity, None, (red,))
        self.assertEqual(run._probe_state(run.next_probe)[6], 50)
        unsafe = ResearchStep("unsafe", 7, 255, Capability.RGB, "Red", True, None)
        probe = run.next_probe
        # Exercise the same mixed-channel range gate with an actual strobe value.
        object.__setattr__(probe, "step", unsafe)
        from JoLight.research_hints import BUILTIN_RESEARCH_HINTS
        hint = next(item for item in BUILTIN_RESEARCH_HINTS["washq_14"] if item.number == 7)
        object.__setattr__(hint, "dependencies", ((6, 150),))
        try:
            self.assertNotIn(6, run._probe_state(probe))
        finally:
            object.__setattr__(hint, "dependencies", ((6, 50), (8, 0), (9, 0), (10, 0)))

    def test_real_output_requires_callable_safe_dark_before_transmission(self):
        class MissingDark:
            def __init__(self): self.applied = []
            def apply_probe(self, state): self.applied.append(state)

        output = MissingDark(); run = self.build(output)
        with self.assertRaisesRegex(TypeError, "safe_dark"):
            run.authorize_real_output(local_operator_confirmed=True)
        self.assertEqual(output.applied, [])

    def test_replacing_output_revokes_authority_before_next_probe(self):
        first, replacement = MemoryProbeOutput(), MemoryProbeOutput()
        run = self.build(first)
        run.authorize_real_output(local_operator_confirmed=True); run.start()
        run.output = replacement
        with self.assertRaisesRegex(PermissionError, "REAL FIXTURE CONTROL is OFF"):
            run.run_next()
        self.assertEqual(first.applied, []); self.assertEqual(replacement.applied, [])

    def test_blackout_dark_cannot_be_overtaken_by_in_flight_probe(self):
        entered = threading.Event(); release = threading.Event(); events = []

        class BlockingOutput(MemoryProbeOutput):
            def apply_probe(self, state):
                events.append("probe-start"); entered.set(); release.wait(2)
                events.append("probe-end")
            def safe_dark(self, state): events.append("dark")

        run = self.build(BlockingOutput())
        run.authorize_real_output(local_operator_confirmed=True); run.start()
        probe_thread = threading.Thread(target=lambda: self.assertRaises(
            RuntimeError, run.run_next))
        probe_thread.start(); self.assertTrue(entered.wait(1))
        blackout_thread = threading.Thread(target=run.blackout)
        blackout_thread.start()
        self.assertEqual(events, ["probe-start"])
        release.set(); probe_thread.join(2); blackout_thread.join(2)
        self.assertFalse(probe_thread.is_alive()); self.assertFalse(blackout_thread.is_alive())
        self.assertEqual(events[:3], ["probe-start", "probe-end", "dark"])
        self.assertNotIn("probe-start", events[3:])
        self.assertEqual(run.state, "blackout")

    def test_real_dependent_probe_establishes_visible_reference_before_measurement(self):
        pan = ResearchStep("pan", 1, 255, Capability.PAN, "Pan", True, None)
        output = MemoryProbeOutput(); events = []
        run = self.build(output); run.plan = plan_learning(self.identity, None, (pan,))
        original = run.observation_provider
        def observe(probe, session):
            events.append(("observe", list(output.applied)))
            return tuple(original(probe, session))
        def prepare(probe, session):
            events.append(("prepare", list(output.applied)))
        observe.prepare_probe = prepare
        observe.reference_ready = lambda probe, session: True
        run.observation_provider = observe
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start(); audit = run.run_next()
        self.assertEqual(output.applied[0], {1: 127, 3: 64, 8: 128})
        self.assertEqual(output.applied[1], {1: 255, 3: 64, 8: 128})
        self.assertEqual(events[0][0], "prepare")
        self.assertEqual(events[0][1], [{1: 127, 3: 64, 8: 128}])
        self.assertEqual(audit.dmx_reference_state, {1: 127, 3: 64, 8: 128})

    def test_dependency_override_raises_only_helper_dimmer_for_visible_probe(self):
        pan = ResearchStep("pan", 1, 255, Capability.PAN, "Pan", True, None)
        run = self.build(); run.plan = plan_learning(self.identity, None, (pan,))
        run.dependency_overrides = {8: 191}
        self.assertEqual(run._probe_state(run.next_probe), {1: 255, 3: 64, 8: 191})
        self.assertEqual(run._reference_probe_state(run.next_probe),
                         {1: 127, 3: 64, 8: 191})

    def test_dependency_override_cannot_bypass_unsafe_helper_range(self):
        identity = FixtureIdentity("Purelight", "MUVY WashQ", "14ch", 14, "washq_14")
        red = ResearchStep("red", 7, 255, Capability.RGB, "Red", True, None)
        run = self.build(); run.plan = plan_learning(identity, None, (red,))
        run.dependency_overrides = {6: 150}
        self.assertNotIn(6, run._probe_state(run.next_probe))


    def test_spotone_motion_no_response_retries_once_with_brighter_helper(self):
        pan = ResearchStep("pan-retry", 1, 255, Capability.PAN, "Pan", True, None)
        output = MemoryProbeOutput(); calls = []
        run = self.build(output); run.plan = plan_learning(self.identity, None, (pan,))
        def research(probe, evidence):
            calls.append(probe.step.step_id)
            return {"status": "no_response" if len(calls) == 1 else "candidate", "candidate": {}}
        run.research = research
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start(); audit = run.run_next()
        self.assertEqual(calls, ["pan-retry", "pan-retry"])
        self.assertEqual(output.applied, [
            {1: 127, 3: 64, 8: 128}, {1: 255, 3: 64, 8: 128},
            {1: 127, 3: 64, 8: 191}, {1: 255, 3: 64, 8: 191},
        ])
        self.assertEqual(audit.research_result["status"], "candidate")
        self.assertEqual(audit.visibility_retry["helper_channel"], 8)
        self.assertEqual(audit.visibility_retry["helper_from"], 128)
        self.assertEqual(audit.visibility_retry["helper_to"], 191)
        self.assertEqual(audit.visibility_retry["initial_status"], "no_response")
        self.assertEqual(audit.visibility_retry["retry_status"], "candidate")
        self.assertEqual(len(run.audits), 1)
        self.assertEqual(len(run.executed_probe_ids), 1)

    def test_spotone_visibility_retry_preserves_complete_initial_attempt(self):
        pan = ResearchStep("pan-audit", 1, 255, Capability.PAN, "Pan", True, None)
        output = MemoryProbeOutput(); calls = []
        run = self.build(output); run.plan = plan_learning(self.identity, None, (pan,))
        def research(probe, evidence):
            calls.append(probe.step.step_id)
            if len(calls) == 1:
                return {"status": "no_response", "candidate": {},
                        "attempt_marker": "initial"}
            return {"status": "candidate", "candidate": {},
                    "attempt_marker": "retry"}
        run.research = research
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start(); audit = run.run_next()
        retry = audit.visibility_retry
        self.assertEqual(retry["initial_status"], "no_response")
        self.assertEqual(retry["retry_status"], "candidate")
        self.assertEqual(retry["initial_research_result"]["status"], "no_response")
        self.assertEqual(retry["initial_research_result"]["attempt_marker"], "initial")
        self.assertEqual(len(retry["initial_camera_observations"]), 1)
        self.assertEqual(retry["initial_evidence"]["measurement_id"], "pan-audit")
        self.assertEqual(audit.research_result["attempt_marker"], "retry")

    def test_spotone_visibility_retry_failure_keeps_initial_attempt_durable(self):
        pan = ResearchStep("pan-retry-fails", 1, 255, Capability.PAN, "Pan", True, None)
        output = MemoryProbeOutput(); run = self.build(output)
        run.plan = plan_learning(self.identity, None, (pan,))
        run.research = lambda probe, evidence: {"status": "no_response", "candidate": {},
                                                "attempt_marker": "initial"}
        prepare_calls = []
        def prepare(probe, session):
            prepare_calls.append(probe.step.step_id)
            if len(prepare_calls) == 2:
                raise RuntimeError("retry reference failed")
        run.observation_provider.prepare_probe = prepare
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start()
        with self.assertRaisesRegex(RuntimeError, "retry reference failed"):
            run.run_next()
        self.assertEqual(run.state, "error")
        self.assertEqual(len(run.audits), 1)
        saved = run.audits[0]
        self.assertEqual(saved.research_result["status"], "no_response")
        self.assertEqual(saved.research_result["attempt_marker"], "initial")
        self.assertEqual(saved.visibility_retry["retry_status"], "error")
        self.assertIn("retry reference failed", saved.visibility_retry["retry_error"])
        payload = json.loads((Path(self.tmp.name) / "audit.json").read_text(encoding="utf-8"))
        self.assertEqual(len(payload["probes"]), 1)
        self.assertEqual(payload["probes"][0]["research_result"]["status"], "no_response")
        self.assertEqual(payload["probes"][0]["visibility_retry"]["retry_status"], "error")

    def test_pause_after_no_response_skips_retry_and_preserves_paused_state(self):
        pan = ResearchStep("pan-pause", 1, 255, Capability.PAN, "Pan", True, None)
        output = MemoryProbeOutput(); calls = []
        run = self.build(output); run.plan = plan_learning(self.identity, None, (pan,))
        def research(probe, evidence):
            calls.append(probe.step.step_id)
            run.pause()
            return {"status": "no_response", "candidate": {}}
        run.research = research
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start(); audit = run.run_next()
        self.assertEqual(calls, ["pan-pause"])
        self.assertEqual(output.applied, [
            {1: 127, 3: 64, 8: 128}, {1: 255, 3: 64, 8: 128},
        ])
        self.assertEqual(run.state, "paused")
        self.assertEqual(audit.research_result["status"], "no_response")
        self.assertEqual(audit.visibility_retry["retry_status"], "skipped_paused")
        self.assertEqual(audit.dmx_reference_state[8], 128)

    def test_pause_during_retry_prepare_blocks_191_test_send(self):
        pan = ResearchStep("pan-pause-prepare", 1, 255, Capability.PAN, "Pan", True, None)
        output = MemoryProbeOutput(); run = self.build(output)
        run.plan = plan_learning(self.identity, None, (pan,))
        calls = []
        def research(probe, evidence):
            calls.append(probe.step.step_id)
            return {"status": "no_response", "candidate": {}}
        run.research = research
        original_prepare = run.observation_provider.prepare_probe
        prepare_calls = []
        def prepare(probe, session):
            prepare_calls.append(probe.step.step_id)
            original_prepare(probe, session)
            if len(prepare_calls) == 2:
                run.pause()
        run.observation_provider.prepare_probe = prepare
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start(); audit = run.run_next()
        self.assertEqual(run.state, "paused")
        self.assertEqual(calls, ["pan-pause-prepare"])
        self.assertIn({1: 127, 3: 64, 8: 191}, output.applied)
        self.assertNotIn({1: 255, 3: 64, 8: 191}, output.applied)
        self.assertEqual(audit.visibility_retry["retry_status"], "skipped_paused")

    def test_retry_validation_failure_is_persisted_as_error(self):
        pan = ResearchStep("pan-validation-error", 1, 255, Capability.PAN, "Pan", True, None)
        output = MemoryProbeOutput(); run = self.build(output)
        run.plan = plan_learning(self.identity, None, (pan,))
        research_calls = []
        def research(probe, evidence):
            research_calls.append(probe.step.step_id)
            if len(research_calls) == 1:
                return {"status": "no_response", "candidate": {}}
            return {"status": "candidate", "candidate": {"research_value": {"moved": True}}}
        run.research = research
        original_validate = run._validated_candidate
        validate_calls = []
        def validate(probe, evidence, result):
            validate_calls.append(result.get("status"))
            if len(validate_calls) == 2:
                raise RuntimeError("retry validation failed")
            return original_validate(probe, evidence, result)
        run._validated_candidate = validate
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start()
        with self.assertRaisesRegex(RuntimeError, "retry validation failed"):
            run.run_next()
        self.assertEqual(len(run.audits), 1)
        saved = run.audits[0]
        self.assertEqual(saved.visibility_retry["retry_status"], "error")
        self.assertIn("retry validation failed", saved.visibility_retry["retry_error"])
        payload = json.loads((Path(self.tmp.name) / "audit.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["probes"][0]["visibility_retry"]["retry_status"], "error")

    def test_atomic_audit_write_retries_transient_windows_sharing_violation(self):
        import JoLight.autonomous_learning as learning
        target = Path(self.tmp.name) / "atomic-audit.json"
        original = learning.os.replace
        calls = {"count": 0}

        def flaky(source, destination):
            calls["count"] += 1
            if calls["count"] == 1:
                raise PermissionError(13, "sharing violation")
            return original(source, destination)

        learning.os.replace = flaky
        try:
            AutonomousLearningExecutor._atomic_json(target, {"ok": True})
        finally:
            learning.os.replace = original
        self.assertEqual(calls["count"], 2)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})


    def test_cancellation_during_initial_retry_persist_finalizes_audit(self):
        for cancel_name, expected_status, expected_state in (
                ("blackout", "cancelled_blackout", "blackout"),
                ("abort", "cancelled_abort", "aborted")):
            with self.subTest(cancel=cancel_name):
                path = Path(self.tmp.name) / f"{cancel_name}-audit.json"
                pan = ResearchStep(f"pan-{cancel_name}", 1, 255, Capability.PAN,
                                   "Pan", True, None)
                output = MemoryProbeOutput(); run = self.build(output, path=path)
                run.plan = plan_learning(self.identity, None, (pan,))
                run.research = lambda probe, evidence: {
                    "status": "no_response", "candidate": {}}
                original_persist = run._persist
                entered = threading.Event(); release = threading.Event(); persist_calls = []
                def blocked_persist():
                    persist_calls.append(1)
                    if len(persist_calls) == 1:
                        entered.set(); release.wait(2)
                    original_persist()
                run._persist = blocked_persist
                errors = []
                run.authorize_real_output(local_operator_confirmed=True,
                                          mechanical_clearance_confirmed=True)
                run.start()
                worker = threading.Thread(
                    target=lambda: self._capture_error(run.run_next, errors))
                worker.start(); self.assertTrue(entered.wait(1))
                getattr(run, cancel_name)(); release.set(); worker.join(2)
                self.assertFalse(worker.is_alive())
                self.assertEqual(run.state, expected_state)
                self.assertEqual(len(run.audits), 1)
                retry = run.audits[0].visibility_retry
                self.assertEqual(retry["retry_status"], expected_status)
                payload = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(
                    payload["probes"][0]["visibility_retry"]["retry_status"],
                    expected_status)

    def test_spotone_motion_candidate_does_not_visibility_retry(self):
        pan = ResearchStep("pan-visible", 1, 255, Capability.PAN, "Pan", True, None)
        output = MemoryProbeOutput(); calls = []
        run = self.build(output); run.plan = plan_learning(self.identity, None, (pan,))
        run.research = lambda probe, evidence: (calls.append(probe.step.step_id) or
            {"status": "candidate", "candidate": {}})
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start(); audit = run.run_next()
        self.assertEqual(calls, ["pan-visible"])
        self.assertEqual(output.applied, [
            {1: 127, 3: 64, 8: 128}, {1: 255, 3: 64, 8: 128},
        ])
        self.assertIsNone(audit.visibility_retry)

    def test_spotone_visibility_retry_respects_blackout_before_retry(self):
        pan = ResearchStep("pan-blackout", 1, 255, Capability.PAN, "Pan", True, None)
        output = MemoryProbeOutput(); run = self.build(output)
        run.plan = plan_learning(self.identity, None, (pan,))
        def research(probe, evidence):
            run.blackout()
            return {"status": "no_response", "candidate": {}}
        run.research = research
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start()
        with self.assertRaisesRegex(RuntimeError, "cancelled by blackout"):
            run.run_next()
        self.assertEqual(output.applied, [
            {1: 127, 3: 64, 8: 128}, {1: 255, 3: 64, 8: 128},
        ])
        self.assertEqual(run.audits, [])

    def test_spotone_tilt_uses_empirically_separated_reference_positions(self):
        expected = {0: 127, 64: 192, 128: 0, 192: 127, 255: 127}
        for value, reference_value in expected.items():
            with self.subTest(value=value):
                tilt = ResearchStep(f"tilt-{value}", 3, value, Capability.TILT,
                                    "Tilt", True, None)
                run = self.build(); run.plan = plan_learning(self.identity, None, (tilt,))
                self.assertEqual(run._probe_state(run.next_probe),
                                 {3: value, 1: 127, 8: 128})
                self.assertEqual(run._reference_probe_state(run.next_probe),
                                 {3: reference_value, 1: 127, 8: 128})

    def test_spotone_pan_uses_empirically_separated_reference_for_128(self):
        expected = {0: 127, 64: 127, 128: 0, 192: 127, 255: 127}
        for value, reference_value in expected.items():
            with self.subTest(value=value):
                pan = ResearchStep(f"pan-{value}", 1, value, Capability.PAN,
                                   "Pan", True, None)
                run = self.build(); run.plan = plan_learning(self.identity, None, (pan,))
                self.assertEqual(run._reference_probe_state(run.next_probe),
                                 {1: reference_value, 3: 64, 8: 128})

    def test_spotone_pan128_visibility_retry_keeps_separated_reference(self):
        pan = ResearchStep("pan128-wide-retry", 1, 128, Capability.PAN,
                           "Pan", True, None)
        output = MemoryProbeOutput(); calls = []
        run = self.build(output); run.plan = plan_learning(self.identity, None, (pan,))
        def research(probe, evidence):
            calls.append(probe.step.step_id)
            return {"status": "no_response" if len(calls) == 1 else "candidate",
                    "candidate": {}}
        run.research = research
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start(); audit = run.run_next()
        self.assertEqual(output.applied, [
            {1: 0, 3: 64, 8: 128}, {1: 128, 3: 64, 8: 128},
            {1: 0, 3: 64, 8: 191}, {1: 128, 3: 64, 8: 191},
        ])
        self.assertEqual(audit.visibility_retry["retry_status"], "candidate")
        self.assertEqual(audit.dmx_reference_state, {1: 0, 3: 64, 8: 191})

    def test_spotone_tilt_visibility_retry_keeps_separated_reference(self):
        tilt = ResearchStep("tilt-wide-retry", 3, 64, Capability.TILT,
                            "Tilt", True, None)
        output = MemoryProbeOutput(); calls = []
        run = self.build(output); run.plan = plan_learning(self.identity, None, (tilt,))
        def research(probe, evidence):
            calls.append(probe.step.step_id)
            return {"status": "no_response" if len(calls) == 1 else "candidate",
                    "candidate": {}}
        run.research = research
        run.authorize_real_output(local_operator_confirmed=True,
                                  mechanical_clearance_confirmed=True)
        run.start(); audit = run.run_next()
        self.assertEqual(output.applied, [
            {3: 192, 1: 127, 8: 128}, {3: 64, 1: 127, 8: 128},
            {3: 192, 1: 127, 8: 191}, {3: 64, 1: 127, 8: 191},
        ])
        self.assertEqual(audit.visibility_retry["retry_status"], "candidate")
        self.assertEqual(audit.dmx_reference_state, {3: 192, 1: 127, 8: 191})

    def test_spotone_pan_uses_empirically_visible_tilt_helper(self):
        pan = ResearchStep("pan-visible", 1, 0, Capability.PAN, "Pan", True, None)
        run = self.build(); run.plan = plan_learning(self.identity, None, (pan,))
        self.assertEqual(run._probe_state(run.next_probe)[3], 64)
        self.assertEqual(run._reference_probe_state(run.next_probe)[3], 64)
