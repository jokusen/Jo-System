import unittest


from JoLight.fixture_research import (
    MODE_FULL, MODE_FULL_INTERACTIONS, aggregate_metric_samples, apply_beam_target,
    build_candidate_profile, build_research_plan, choose_visible_beam_target,
    research_completion_state, beam_roi_from_metrics, analyze_color_response,
    resolve_research_beam_target,
    BeamResearchState, BEAM_AWAITING_VALIDATION, BEAM_FULL_FRAME_FALLBACK,
    BEAM_MECHANICAL_SCAN, BEAM_VALIDATED,
    research_validation_resume_indices,
    measurement_roi_for_hint, research_hints, research_baseline,
)
from JoLight.fixtures import PROFILES


class FixtureResearchTests(unittest.TestCase):
    def test_beam_state_machine_completes_scan_validation_and_resume_flow(self):
        state=BeamResearchState.with_hint({"pan":.271234,"tilt":.358765,"score":.61})
        self.assertEqual(state.phase,BEAM_MECHANICAL_SCAN)
        self.assertFalse(state.axis_scan_finished(.7,.3,.04))
        self.assertEqual(state.phase,BEAM_AWAITING_VALIDATION)
        for _ in range(2):
            roi,_=state.validate({})
            self.assertIsNone(roi); self.assertEqual(state.phase,BEAM_AWAITING_VALIDATION)
        roi,_=state.validate({"centroid_x":.2,"centroid_y":.1,"brightness":.08,
                              "bright_fraction":.02,"overexposed_fraction":0,"local_contrast":.2})
        self.assertIsNotNone(roi); self.assertEqual(state.phase,BEAM_VALIDATED)
        restored=BeamResearchState.from_snapshot(state.snapshot())
        restored.require_fresh_validation()
        self.assertEqual(restored.phase,BEAM_AWAITING_VALIDATION)
        self.assertIsNone(restored.roi); self.assertEqual(restored.validation_attempts,0)

    def test_beam_state_machine_ends_in_full_frame_after_bounded_failures(self):
        state=BeamResearchState()
        self.assertFalse(state.axis_scan_finished(.5,.5,.01))
        self.assertEqual(state.phase,BEAM_FULL_FRAME_FALLBACK)
        state=BeamResearchState.with_hint({"pan":.2,"tilt":.3})
        state.axis_scan_finished(.5,.5,.01)
        for _ in range(3):state.validate({})
        self.assertEqual(state.phase,BEAM_FULL_FRAME_FALLBACK)
        self.assertFalse(state.needs_validation); self.assertIsNone(state.roi)
        state.require_fresh_validation()
        self.assertEqual(state.phase,BEAM_FULL_FRAME_FALLBACK)
        self.assertEqual(state.validation_attempts,3)

    def test_resume_does_not_reset_an_incomplete_validation_retry_budget(self):
        state=BeamResearchState.with_hint({"pan":.2,"tilt":.3})
        state.axis_scan_finished(.5,.5,.01); state.validate({})
        restored=BeamResearchState.from_snapshot(state.snapshot())
        restored.require_fresh_validation()
        self.assertEqual(restored.phase,BEAM_AWAITING_VALIDATION)
        self.assertEqual(restored.validation_attempts,1)

    def test_resume_inside_optical_scan_runs_validation_baseline_then_returns(self):
        plan=build_research_plan("spotone_11",11,MODE_FULL)
        scan=next(item for item in plan.steps if item.channel==5 and item.phase=="scan" and item.value==93)
        start,resume=research_validation_resume_indices(plan,scan.index,True)
        self.assertEqual(plan.steps[start].channel,5)
        self.assertEqual(plan.steps[start].phase,"baseline")
        self.assertEqual(resume,scan.index)
        aimed=apply_beam_target(plan,.271234,.358765,from_index=start)
        baseline=aimed.steps[start]
        self.assertAlmostEqual((baseline.values[0]*256+baseline.values[1])/65535,.271234,places=3)
        self.assertAlmostEqual((baseline.values[2]*256+baseline.values[3])/65535,.358765,places=3)
        self.assertEqual(research_validation_resume_indices(plan,scan.index,False),(scan.index,None))

    def test_failed_fresh_scan_keeps_stored_target_for_visual_validation(self):
        target,source,accepted=resolve_research_beam_target([.271234,.358765],"stored_hint",.5,.5,.04)
        self.assertEqual(target,[.271234,.358765]); self.assertEqual(source,"stored_hint")
        self.assertFalse(accepted)
        target,source,accepted=resolve_research_beam_target(target,source,.7,.3,.2)
        self.assertEqual(target,[.7,.3]); self.assertEqual(source,"fixture_research_axis_scan")
        self.assertTrue(accepted)

    def test_beam_roi_is_clamped_at_every_image_edge(self):
        for cx,cy in ((0,0),(1,0),(0,1),(1,1)):
            roi,reason=beam_roi_from_metrics({"centroid_x":cx,"centroid_y":cy,"brightness":.08,
                                             "bright_fraction":.02,"overexposed_fraction":0,
                                             "local_contrast":.2})
            self.assertIsNotNone(roi,reason)
            self.assertTrue(all(0<=value<=1 for value in roi))
            self.assertGreater(roi[2],roi[0]); self.assertGreater(roi[3],roi[1])
            self.assertAlmostEqual(roi[2]-roi[0],.36)
            self.assertAlmostEqual(roi[3]-roi[1],.36)

    def test_invalid_or_invisible_target_falls_back_to_full_frame(self):
        for metrics in ({}, {"centroid_x":.4,"centroid_y":.5,"brightness":.001,
                             "bright_fraction":0,"overexposed_fraction":0},
                        {"centroid_x":.4,"centroid_y":.5,"brightness":.2,
                         "bright_fraction":.1,"overexposed_fraction":.8},
                        {"centroid_x":1.2,"centroid_y":.5,"brightness":.2,
                         "bright_fraction":.1,"overexposed_fraction":0}):
            roi,reason=beam_roi_from_metrics(metrics)
            self.assertIsNone(roi); self.assertIn("Vollbild",reason)

    def test_beam_roi_rejects_uniform_ambient_and_compact_clipped_light(self):
        ambient={"centroid_x":.55,"centroid_y":.42,"brightness":.35,"bright_fraction":.8,
                 "overexposed_fraction":0,"local_contrast":.01}
        clipped={"centroid_x":.55,"centroid_y":.42,"brightness":.08,"bright_fraction":.02,
                 "overexposed_fraction":.018,"local_contrast":.3}
        self.assertIsNone(beam_roi_from_metrics(ambient)[0])
        self.assertIsNone(beam_roi_from_metrics(clipped)[0])

    def test_measurement_roi_follows_channel_kind_for_spot_and_wash(self):
        beam=(.2,.2,.6,.6); full=(0.0,0.0,1.0,1.0)
        spot=research_hints("spotone_11",11)
        expected={1:full,2:full,3:full,4:full,5:beam,6:beam,7:beam,8:beam,
                  9:full,10:full,11:full}
        self.assertEqual({hint.number:measurement_roi_for_hint(hint,beam) for hint in spot},expected)
        wash=research_hints("washq_14",14)
        self.assertEqual(measurement_roi_for_hint(wash[4],beam),full)

    def test_spotone_learning_uses_visible_half_power_beam(self):
        hints={hint.number:hint for hint in research_hints("spotone_11",11)}
        self.assertEqual(hints[1].dependencies,((3,64),(8,128)))
        for channel in (2,3,4,5,6):
            self.assertIn((8,128),hints[channel].dependencies)
        self.assertEqual(research_baseline("spotone_11",11)[7],128)

    def test_small_constant_brightness_beam_color_change_is_detected(self):
        colors=([235,20,20],[20,225,30],[25,30,230],[225,225,225])
        rows=[]
        for value in range(256):
            rgb=colors[min(3,value//64)]
            rows.append({"channel":5,"value":value,"phase":"scan","roi":[.1,.1,.45,.45],
                         "metrics":{"brightness":.082,"dominant_rgb":rgb,"saturation":.72,
                                    "centroid_x":.5,"centroid_y":.5,"motion_peak":0}})
        candidate=build_candidate_profile("Spot","spotone_11",11,rows)
        color=candidate["candidate_channels"][4]
        self.assertAlmostEqual(color["correlations"]["brightness"],0)
        self.assertTrue(color["camera_effect_detected"])
        self.assertTrue(color["color_analysis"]["detected"])
        self.assertGreaterEqual(len(color["observed_color_segments"]),3)

    def test_background_rgb_noise_does_not_create_color_segments(self):
        rows=[]
        for value in range(256):
            noise=(value%3)-1
            rows.append({"value":value,"phase":"scan","metrics":{"dominant_rgb":[100+noise,101,99-noise],
                                                                      "saturation":.02}})
        result=analyze_color_response(rows)
        self.assertFalse(result["detected"]); self.assertEqual(result["segments"],[])

    def test_partial_finish_keeps_actual_next_index(self):
        partial=research_completion_state(178,2835,False)
        self.assertEqual(partial["next_index"],178)
        self.assertFalse(partial["completed"])
        self.assertEqual(partial["completion_kind"],"partial")
        complete=research_completion_state(2835,2835,True)
        self.assertTrue(complete["completed"])
        self.assertEqual(complete["completion_kind"],"complete")

    def test_complete_plan_really_scans_every_value_of_every_channel(self):
        for profile in ("spotone_11","washq_14","crownfx_22","superfly_5"):
            channels=PROFILES[profile].channels
            plan=build_research_plan(profile,channels,MODE_FULL)
            for channel in range(1,channels+1):
                values={step.value for step in plan.steps if step.channel==channel and step.phase=="scan"}
                self.assertEqual(values,set(range(256)),(profile,channel))

    def test_hazer_requires_separate_physical_output_authorization(self):
        blocked=build_research_plan("hz200_2",2,MODE_FULL,allow_physical_output=False)
        allowed=build_research_plan("hz200_2",2,MODE_FULL,allow_physical_output=True)
        self.assertEqual(blocked.steps,[])
        self.assertEqual(build_research_plan("hz200_2",2,MODE_FULL_INTERACTIONS).steps,[])
        self.assertTrue(any(s.phase=="interaction" for s in build_research_plan("hz200_2",2,MODE_FULL_INTERACTIONS, allow_physical_output=True).steps))
        self.assertEqual(len([s for s in allowed.steps if s.phase=="scan"]),512)

    def test_interaction_mode_adds_targeted_combinations_not_cartesian_explosion(self):
        full=build_research_plan("spotone_11",11,MODE_FULL)
        combined=build_research_plan("spotone_11",11,MODE_FULL_INTERACTIONS)
        self.assertGreater(len(combined.steps),len(full.steps))
        self.assertLess(len(combined.steps)-len(full.steps),100)
        self.assertTrue(any(step.phase=="interaction" for step in combined.steps))

    def test_metric_aggregation_keeps_temporal_span_and_peak(self):
        result=aggregate_metric_samples([
            {"brightness":.1,"motion":.01,"dominant_rgb":[10,20,30]},
            {"brightness":.5,"motion":.40,"dominant_rgb":[30,40,50]},
            {"brightness":.2,"motion":.05,"dominant_rgb":[20,30,40]},
        ])
        self.assertAlmostEqual(result["brightness"],.2)
        self.assertAlmostEqual(result["brightness_span"],.4)
        self.assertAlmostEqual(result["motion_peak"],.4)
        self.assertEqual(result["dominant_rgb"],[20,30,40])

    def test_candidate_detects_monotonic_brightness_channel(self):
        rows=[]
        for value in range(256):
            rows.append({"channel":8,"value":value,"phase":"scan","metrics":{
                "brightness":value/255.0,"centroid_x":.5,"centroid_y":.5,
                "motion_peak":0,"dominant_rgb":[value,value,value],
            }})
        candidate=build_candidate_profile("Spot","spotone_11",11,rows)
        dimmer=candidate["candidate_channels"][7]
        self.assertEqual(dimmer["tested_values"],256)
        self.assertGreater(dimmer["correlations"]["brightness"],.99)
        self.assertTrue(dimmer["camera_effect_detected"])

    def test_axis_scan_selects_visible_surface_and_retargets_color_tests(self):
        rows=[]
        for channel,best in ((1,200),(3,70)):
            for value in range(256):
                strength=.20 if value==best else .002
                rows.append({"channel":channel,"value":value,"phase":"scan","metrics":{
                    "brightness":strength,"bright_fraction":.04 if value==best else 0,
                    "overexposed_fraction":0,"centroid_x":.4,"centroid_y":.6,
                }})
        pan,tilt,confidence=choose_visible_beam_target(rows)
        self.assertAlmostEqual(pan,200/255)
        self.assertAlmostEqual(tilt,70/255)
        self.assertGreater(confidence,.1)
        plan=apply_beam_target(build_research_plan("spotone_11",11,MODE_FULL),pan,tilt)
        color=next(step for step in plan.steps if step.channel==5 and step.phase=="scan")
        self.assertAlmostEqual((color.values[0]*256+color.values[1])/65535,pan,places=2)
        self.assertAlmostEqual((color.values[2]*256+color.values[3])/65535,tilt,places=2)



if __name__ == "__main__":
    unittest.main()
