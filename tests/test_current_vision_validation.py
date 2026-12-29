"""Regression cases for evidence boundaries in the original visual learner."""
import math
import unittest
import numpy as np
from JoLight.vision import (FrameAnalyzer, ReferenceFrameAnalyzer, FixtureLocator, FixtureLearner,
                            VisionFrameMetrics, ShowObserver, BeamTargetCandidate, assess_beam_target,
                            assess_gobo_change, motion_centroid_stable)

def metric(b=.2, rgb=(200,200,200), *, t=1., over=0., reference=True, snr=8., x=.5, y=.5):
    return VisionFrameMetrics(t,b,.5,rgb,.08,over,x,y,.01,20,snr,reference)

def learner(*, locked=True, omitted=(), clipped=None):
    l = FixtureLearner("Synthetic","generic",0,(0,0,1,1),camera_locked=locked,expected_color=True)
    l.set_environment(.96)
    rows = (("blackout",0.,(0,0,0)),("white20",.12,(180,180,180)),
            ("white50",.34,(180,180,180)),("white80",.62,(180,180,180)),
            ("red",.25,(230,20,20)),("green",.25,(20,230,20)),("blue",.25,(20,20,230)))
    for label,b,rgb in rows:
        if label not in omitted:
            for n in range(5): l.add(label,metric(b,rgb,t=n+1.,over=.5 if label==clipped else 0.))
    return l

class VisionEvidenceValidation(unittest.TestCase):
    def test_bad_roi_rejected_not_silently_substituted(self):
        image=np.zeros((20,20,3),np.uint8)
        for roi in ((.8,.1,.2,.9),(-.1,0,1,1),(0.,float("nan"),1.,1.),(.5,.5,.5,.5)):
            with self.subTest(roi=roi),self.assertRaises(ValueError):
                FrameAnalyzer().analyze(image,roi)

    def test_non_bgr_or_non_uint8_frames_rejected(self):
        for image in (np.zeros((20,20),np.uint8),np.zeros((20,20,4),np.uint8),np.ones((20,20,3),np.float32)*999):
            with self.subTest(shape=image.shape),self.assertRaises(ValueError):
                FrameAnalyzer().analyze(image)

    def test_motion_does_not_compare_two_distinct_rois(self):
        image=np.zeros((20,40,3),np.uint8)
        image[:,20:]=220
        analyzer=FrameAnalyzer()
        analyzer.analyze(image,(0.,0.,.5,1.))
        self.assertEqual(analyzer.analyze(image,(.5,0.,1.,1.)).motion,0.)

    def test_background_format_change_is_not_stable_reference(self):
        blank=np.zeros((20,20,3),np.uint8)
        other=np.zeros((21,21,3),np.uint8)
        for func in (ReferenceFrameAnalyzer.background_stability, ReferenceFrameAnalyzer.background_noise):
            with self.assertRaises(ValueError):
                func([blank,other],blank)

    def test_out_of_bounds_centroids_cannot_prove_settling(self):
        self.assertFalse(motion_centroid_stable([(1.,1.5,.5),(1.15,1.5,.5),(1.3,1.5,.5)],1.3))

    def test_reference_stack_shape_change_fails(self):
        with self.assertRaises(ValueError):
            ReferenceFrameAnalyzer.median_reference([np.zeros((20,20,3),np.uint8),np.zeros((21,21,3),np.uint8)])

    def test_locator_cannot_mix_source_dimensions(self):
        locator=FixtureLocator()
        locator.add_off(np.zeros((40,60,3),np.uint8))
        locator.add_off(np.zeros((40,60,3),np.uint8))
        with self.assertRaises(ValueError):
            locator.add_on(np.zeros((41,60,3),np.uint8))
        self.assertIsNone(locator.result().centroid_x)

    def test_unlocked_camera_does_not_authorize_learning(self):
        self.assertTrue(learner().result().accepted_for_learning)
        self.assertFalse(learner(locked=False).result().accepted_for_learning)

    def test_missing_required_samples_do_not_authorize_learning(self):
        for stage in ("blackout","white80","green"):
            with self.subTest(stage=stage):
                self.assertFalse(learner(omitted=(stage,)).result().accepted_for_learning)

    def test_one_clipped_stage_not_diluted_by_other_labels(self):
        self.assertFalse(learner(clipped="red").result().accepted_for_learning)

    def test_invalid_metric_does_not_accept_target_or_learning(self):
        bad=metric(x=1.5)
        with self.assertRaises(ValueError):
            assess_beam_target(BeamTargetCandidate("center",.5,.5),[bad])
        with self.assertRaises(ValueError):
            learner().add("white50",bad)

    def test_nonfinite_timestamp_and_metric_rejected(self):
        with self.assertRaises(ValueError):
            FrameAnalyzer().analyze(np.zeros((20,20,3),np.uint8),timestamp=float("nan"))
        with self.assertRaises(ValueError):
            learner().add("white50",metric(snr=float("nan")))

    def test_show_rejects_replayed_or_reversed_timestamps(self):
        observer=ShowObserver()
        observer.add(metric(t=2.))
        for t in (2.,1.):
            with self.assertRaises(ValueError):
                observer.add(metric(t=t))
        self.assertEqual(observer.summary()["frames"],1)

    def test_gobo_result_does_not_claim_hardware_was_switched(self):
        frame=np.zeros((20,20,3),np.uint8)
        result=assess_gobo_change([frame],[frame])
        self.assertFalse(result["visible"])
        self.assertNotIn("sicher geschaltet",result["reason"])

    def test_duplicate_timestamps_cannot_prove_settling(self):
        self.assertFalse(motion_centroid_stable([(1.,.5,.5),(1.,.5,.5),(1.3,.5,.5)],1.3))

    def test_complete_visual_pipeline_with_generated_frames(self):
        from JoLight.examples.vision_offline import sample
        result=sample()
        self.assertEqual(result["mode"],"synthetic_only")
        self.assertTrue(result["accepted_for_learning"])
        self.assertTrue(result["target_visible"])
        self.assertGreater(result["locator_confidence"],.18)
        self.assertAlmostEqual(result["centroid"][0],.5,delta=.03)
        self.assertAlmostEqual(result["centroid"][1],.5,delta=.03)
        self.assertEqual(result["show_frames"],28)

    def test_saturated_single_color_channel_counts_as_clipping(self):
        dark=np.zeros((80,80,3),np.uint8)
        for channel in range(3):
            frame=dark.copy()
            frame[20:60,20:60,channel]=255
            result=ReferenceFrameAnalyzer().analyze(frame,dark,compensate_global_shift=False)
            self.assertGreater(result.overexposed_fraction,.95)
            self.assertGreater(FrameAnalyzer().analyze(frame).overexposed_fraction,.95)

    def test_gamma_matches_linear_and_quadratic_response(self):
        for exponent in (1.,2.):
            l=FixtureLearner("Synthetic","generic",0,(0,0,1,1))
            l.add("blackout",metric(0.))
            for stage,x in (("white20",.2),("white50",.5),("white80",.8)):
                l.add(stage,metric(.7*x**exponent))
            self.assertAlmostEqual(l.result().brightness_gamma,exponent,places=3)

    def test_weak_required_stage_not_hidden_by_other_stages(self):
        l=learner()
        for row in l.samples["white20"]:
            row.signal_to_noise=.5
        result=l.result()
        self.assertFalse(result.accepted_for_learning)
        self.assertAlmostEqual(result.signal_to_noise,.5)
        from JoLight.vision import plan_autolearn_retry
        retry=plan_autolearn_retry(result,1,3)
        self.assertTrue(retry.retry)
        self.assertGreater(retry.exposure_scale,1.)

    def test_selected_movement_needs_reliable_signal_at_both_endpoints(self):
        for weak in ("pan_left","pan_right"):
            with self.subTest(weak=weak):
                l=learner()
                l.expected_pan=True
                for label,x in (("pan_left",.2),("pan_right",.7)):
                    for n in range(4):
                        l.add(label,metric(t=n+1.,x=x,snr=0. if label==weak else 8.))
                result=l.result()
                self.assertFalse(result.accepted_for_learning)
                self.assertFalse(result.quality_checks["pan_motion_visible"])
                self.assertFalse(result.pan_probe_candidates[0]["visible"])

    def test_localized_background_flicker_is_not_stable(self):
        dark=np.zeros((100,100,3),np.uint8)
        altered=dark.copy()
        altered[40:60,40:60]=200
        frames=[dark,altered,dark,altered,dark]
        reference=ReferenceFrameAnalyzer.median_reference(frames)
        self.assertLess(ReferenceFrameAnalyzer.background_stability(frames,reference),.60)

    def test_global_shift_and_one_hot_pixel_do_not_fake_large_movement(self):
        dark=np.full((100,100,3),20,np.uint8)
        shifted=np.full_like(dark,32)
        hot=shifted.copy()
        hot[50,50]=255
        self.assertGreater(ReferenceFrameAnalyzer.background_stability([shifted,hot],dark),.90)

    def test_string_camera_lock_is_not_a_valid_boolean(self):
        with self.assertRaises(ValueError):
            FixtureLearner("Synthetic","generic",0,(0,0,1,1),camera_locked="false")
        l=learner()
        with self.assertRaises(ValueError):
            l.set_camera_locked("false")
