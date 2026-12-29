import unittest, time
import numpy as np
from unittest.mock import patch
from JoLight.vision import (FrameAnalyzer, ReferenceFrameAnalyzer, FixtureLearner,
                            FixtureLocator, FixtureLocatorBank,
                            FixtureLocationResult, ShowObserver,
                            VisionFrameMetrics, VisionCalibrationResult,
                            plan_fixture_locator_action, plan_autolearn_retry,
                            plan_movement_probes, motion_centroid_stable,
                            update_movement_probe_learning,
                            plan_beam_target_candidates, assess_beam_target,
                            assess_gobo_change)

class VisionTests(unittest.TestCase):
    @staticmethod
    def _autolearn_result(**changes):
        base=dict(fixture='Spot',profile='spotone_11',created_at=time.time(),camera_index=0,
                  roi=(0,0,1,1),confidence=.45,camera_locked=True,reference_used=True,
                  background_stability=.95,signal_to_noise=6.0,overexposed_fraction=0.0,
                  brightness_monotonic=True,color_accuracy=1.0,accepted_for_learning=False)
        base.update(changes)
        return VisionCalibrationResult(**base)

    def test_autolearn_retry_reduces_clipped_exposure(self):
        plan=plan_autolearn_retry(self._autolearn_result(overexposed_fraction=.32),1,3)
        self.assertTrue(plan.retry)
        self.assertLess(plan.exposure_scale,1.0)
        self.assertLess(plan.gain_delta,0)

    def test_autolearn_retry_increases_weak_signal(self):
        plan=plan_autolearn_retry(self._autolearn_result(signal_to_noise=1.4),1,3)
        self.assertTrue(plan.retry)
        self.assertGreater(plan.exposure_scale,1.0)

    def test_autolearn_never_retries_accepted_or_past_limit(self):
        self.assertFalse(plan_autolearn_retry(self._autolearn_result(accepted_for_learning=True),1,3).retry)
        self.assertFalse(plan_autolearn_retry(self._autolearn_result(overexposed_fraction=.4),3,3).retry)

    def test_motion_probe_plan_uses_physical_angles_and_adaptive_light(self):
        first=plan_movement_probes(540,230,attempt=1)
        second=plan_movement_probes(540,230,attempt=2)
        pan=[p for p in first if p.axis=='pan']
        tilt=[p for p in first if p.axis=='tilt']
        self.assertEqual(len(pan),2)
        self.assertEqual(len(tilt),3)
        self.assertAlmostEqual(pan[0].intensity,.10)
        self.assertAlmostEqual(second[0].intensity,.18)
        angular=(pan[0].high_position-pan[0].low_position)*540
        self.assertGreaterEqual(angular,80)
        self.assertLessEqual(angular,140)
        self.assertNotAlmostEqual(pan[0].high_position-pan[0].low_position,.60)
        offsets=sorted(abs((p.orthogonal_position-.5)*230) for p in pan)
        self.assertGreaterEqual(offsets[0],80)
        tilt_pan_offsets=sorted(round((p.orthogonal_position-.5)*540) for p in tilt)
        self.assertEqual(tilt_pan_offsets,[-90,0,90])
        self.assertTrue(all(.08<=p.low_position<p.high_position<=.92 for p in first))

    def test_beam_target_search_uses_learned_pose_then_bounded_grid(self):
        candidates=plan_beam_target_candidates({"pan":.62,"tilt":.31})
        self.assertEqual((candidates[0].pan,candidates[0].tilt),(.62,.31))
        self.assertTrue(all(.12<=item.pan<=.88 and .12<=item.tilt<=.88 for item in candidates))
        self.assertEqual(len({(item.pan,item.tilt) for item in candidates}),len(candidates))

    def test_beam_target_accepts_visible_non_clipped_first_surface(self):
        candidate=plan_beam_target_candidates()[0]
        metrics=[VisionFrameMetrics(time.time(),.08,.2,(220,220,220),.01,.02,.55,.42,
                                    signal_to_noise=7.0,reference_used=True) for _ in range(5)]
        result=assess_beam_target(candidate,metrics)
        self.assertTrue(result.accepted)
        self.assertIsNotNone(result.suggested_roi)
        clipped=[VisionFrameMetrics(time.time(),.2,.1,(255,255,255),.02,.5,.5,.5,
                                    signal_to_noise=20,reference_used=True)]
        self.assertFalse(assess_beam_target(candidate,clipped).accepted)

    def test_gobo_assessment_detects_local_pattern_change(self):
        opened=np.full((100,140,3),30,dtype=np.uint8)
        opened[20:80,30:110]=150
        pattern=opened.copy(); pattern[20:80:8,30:110]=35
        result=assess_gobo_change([opened]*4,[pattern]*4)
        self.assertTrue(result["tested"])
        self.assertTrue(result["visible"])

    def test_motion_stability_waits_for_settled_centroid(self):
        moving=[(.00,.20,.30),(.15,.28,.34),(.30,.36,.39),(.45,.43,.43)]
        settled=[(.20,.501,.399),(.32,.499,.401),(.44,.502,.400),(.56,.500,.398)]
        self.assertFalse(motion_centroid_stable(moving,.45))
        self.assertTrue(motion_centroid_stable(settled,.56))
        self.assertFalse(motion_centroid_stable(settled,.32))

    def test_motion_probe_order_learns_successes_and_skips_chronic_failures(self):
        learning={
            "pan_tilt_minus90":{"observations":3,"visible_successes":3,"selected":3,"span_sum_px":750},
            "pan_tilt_plus90":{"observations":3,"failures":3,"timeouts":3},
            "tilt_pan_center":{"observations":4,"failures":4,"timeouts":2},
        }
        probes=plan_movement_probes(540,230,learning=learning)
        strategies=[probe.strategy for probe in probes]
        self.assertEqual(strategies[0],"pan_tilt_minus90")
        self.assertNotIn("pan_tilt_plus90",strategies)
        self.assertNotIn("tilt_pan_center",strategies)
        self.assertTrue(any(probe.axis=="pan" for probe in probes))
        self.assertTrue(any(probe.axis=="tilt" for probe in probes))

    def test_motion_probe_learning_records_visibility_span_and_timeout(self):
        learned=update_movement_probe_learning({}, {
            "pan_probe_candidates":[{
                "strategy":"pan_tilt_minus90","visible":True,"selected":True,
                "span_px":220,"overexposed_fraction":.02,
            }],
            "tilt_probe_candidates":[],
        },["pan_tilt_minus90_right"])
        row=learned["pan_tilt_minus90"]
        self.assertEqual(row["visible_successes"],1)
        self.assertEqual(row["selected"],1); self.assertEqual(row["timeouts"],1)
        self.assertEqual(row["span_sum_px"],220)

    def test_frame_analyzer_finds_bright_colored_region(self):
        img=np.zeros((120,200,3),dtype=np.uint8)
        # OpenCV-style BGR red rectangle on the right.
        img[30:90,120:180]=(0,0,230)
        a=FrameAnalyzer(); m=a.analyze(img)
        self.assertGreater(m.brightness,0.02)
        self.assertIsNotNone(m.centroid_x)
        self.assertGreater(m.centroid_x,0.5)
        self.assertGreater(m.dominant_rgb[0],m.dominant_rgb[1]+100)
        self.assertGreater(m.bright_fraction,0.05)

    def test_frame_analyzer_motion(self):
        a=FrameAnalyzer()
        x=np.zeros((100,100,3),np.uint8); y=x.copy()
        x[20:40,20:40]=255; y[20:40,60:80]=255
        a.analyze(x); m=a.analyze(y)
        self.assertGreater(m.motion,0.005)

    def test_reference_analyzer_removes_bright_room_and_global_exposure_shift(self):
        h,w=240,320
        off=np.full((h,w,3),(150,145,140),dtype=np.uint8)
        off[120:230,180:315]=(225,225,225)
        on=np.clip(off.astype(np.int16)-5,0,255).astype(np.uint8)
        on[55:95,65:115]=(20,25,245)  # BGR: red projected response
        a=ReferenceFrameAnalyzer(); m=a.analyze(on,off)
        self.assertTrue(m.reference_used)
        self.assertGreater(m.signal_to_noise,3.0)
        self.assertIsNotNone(m.centroid_x)
        self.assertAlmostEqual(m.centroid_x,90/(w-1),delta=.10)
        self.assertGreater(m.dominant_rgb[0],m.dominant_rgb[1]+80)
        self.assertGreater(m.brightness,.05)

    def test_reference_analyzer_keeps_broad_wash_when_camera_is_locked(self):
        h,w=180,240
        off=np.full((h,w,3),(28,31,34),dtype=np.uint8)
        dark_frames=[]
        yy,xx=np.indices((h,w))
        for i in range(7):
            noise=((xx*3+yy*5+i*7)%5-2).astype(np.int16)
            dark_frames.append(np.clip(off.astype(np.int16)+noise[...,None],0,255).astype(np.uint8))
        a=ReferenceFrameAnalyzer(); ref=a.median_reference(dark_frames)
        noise=a.background_noise(dark_frames,ref)
        on=ref.copy().astype(np.int16)
        on[...,1]+=105  # broad green wash over the complete measuring area
        on=np.clip(on,0,255).astype(np.uint8)
        m=a.analyze(on,ref,noise_floor=noise,compensate_global_shift=False)
        self.assertGreater(m.signal_to_noise,8.0)
        self.assertGreater(m.brightness,.20)
        self.assertGreater(m.bright_fraction,.80)
        self.assertGreater(m.dominant_rgb[1],m.dominant_rgb[0]+70)

    def test_reference_analyzer_flags_tiny_clipped_spot(self):
        off=np.full((160,220,3),20,dtype=np.uint8)
        on=off.copy(); on[72:82,101:111]=255
        m=ReferenceFrameAnalyzer().analyze(
            on,off,noise_floor=.003,compensate_global_shift=False,
        )
        self.assertGreater(m.signal_to_noise,8.0)
        self.assertGreater(m.overexposed_fraction,.90)

    def test_fixture_locator_finds_tiny_floor_fixture_against_bright_room(self):
        h,w=240,320
        # Bright room with a large white table region: absolute brightest-pixel
        # detection would tend to pick the table instead of the fixture.
        off=np.zeros((h,w,3),dtype=np.uint8)
        off[:]=(125,135,145)
        off[145:235,205:319]=(225,225,225)
        # Add deterministic floor texture.
        yy,xx=np.indices((h,w)); tex=((xx*7+yy*3)%17).astype(np.uint8)
        off=np.clip(off.astype(np.int16)+tex[...,None]-8,0,255).astype(np.uint8)
        on=off.copy()
        # Small amber luminous aperture roughly where a floor-standing head would be.
        cy,cx=92,101
        for y in range(cy-7,cy+8):
            for x in range(cx-9,cx+10):
                if ((x-cx)/9)**2+((y-cy)/7)**2 <= 1:
                    on[y,x]=(20,175,255)  # BGR amber/yellow
        # Simulate a small global auto-exposure shift when the lamp turns on.
        on=np.clip(on.astype(np.int16)-4,0,255).astype(np.uint8)
        loc=FixtureLocator((0,0,1,1))
        for i in range(6):
            loc.add_off(off); loc.add_on(on)
        r=loc.result()
        self.assertIsNotNone(r.centroid_x, r)
        self.assertAlmostEqual(r.centroid_x,cx/(w-1),delta=.07)
        self.assertAlmostEqual(r.centroid_y,cy/(h-1),delta=.07)
        self.assertGreater(r.confidence,.18)
        roi=loc.suggested_roi()
        self.assertIsNotNone(roi)
        self.assertLess(roi[0],cx/w); self.assertGreater(roi[2],cx/w)

    def test_locator_bank_recovers_tiny_signal_with_known_roi_from_same_frames(self):
        h,w=240,320
        off=np.full((h,w,3),35,dtype=np.uint8)
        on=off.copy(); on[84:94,102:112]=(20,180,255)
        bank=FixtureLocatorBank([
            ("full_frame",(0,0,1,1)),
            ("known_roi",(.20,.18,.55,.58)),
        ])
        for _ in range(6):
            bank.add_off(off); bank.add_on(on)
        candidates=bank.evaluate(); best=bank.best(candidates)
        self.assertEqual(bank.candidate_count,2)
        self.assertEqual(best.strategy,"known_roi")
        self.assertGreaterEqual(best.result.confidence,.18)
        sx,sy=best.screen_centroid
        self.assertAlmostEqual(sx,107/(w-1),delta=.04)
        self.assertAlmostEqual(sy,89/(h-1),delta=.04)

    def test_locator_near_miss_gets_only_one_targeted_third_attempt(self):
        near=FixtureLocationResult(.4,.5,(.35,.45,.45,.55),.165,.003,.026,"near")
        weak=FixtureLocationResult(.4,.5,(.35,.45,.45,.55),.10,.003,.026,"weak")
        good=FixtureLocationResult(.4,.5,(.35,.45,.45,.55),.18,.003,.026,"good")
        self.assertEqual(plan_fixture_locator_action(near,1),"retry_full")
        self.assertEqual(plan_fixture_locator_action(near,2),"retry_target")
        self.assertEqual(plan_fixture_locator_action(near,3),"reject")
        self.assertEqual(plan_fixture_locator_action(weak,2),"reject")
        self.assertEqual(plan_fixture_locator_action(good,2),"accept")

    def test_fixture_learner_directions_and_gamma(self):
        l=FixtureLearner('Spot','spotone_11',0,(0,0,1,1))
        def add(label,b=.2,rgb=(200,200,200),cx=.5,cy=.5):
            for i in range(4):
                l.add(label,VisionFrameMetrics(time.time(),b,.4,rgb,.1,0,cx,cy,.01,10))
        add('white20',.15); add('white50',.38); add('white80',.65)
        add('red',.3,(240,20,20)); add('green',.3,(20,240,20)); add('blue',.3,(20,20,240)); add('white50',.38,(210,210,210))
        add('pan_left',.3,cx=.3); add('pan_right',.3,cx=.7)
        add('tilt_low',.3,cy=.35); add('tilt_high',.3,cy=.7)
        r=l.result()
        self.assertEqual(r.pan_screen_direction,'right')
        self.assertEqual(r.tilt_screen_direction,'down')
        self.assertIsNotNone(r.brightness_gamma)
        self.assertGreater(r.confidence,.7)

    def test_fixture_learner_selects_best_2d_pan_pose(self):
        l=FixtureLearner('Spot','spotone_11',0,(0,0,1,1),camera_locked=True,
                         expected_color=True,expected_pan=True,expected_tilt=True)
        l.set_environment(.98)
        probes=plan_movement_probes(540,230,attempt=1)
        for probe in probes:l.register_movement_probe(probe)
        def add(label,b=.2,rgb=(200,200,200),cx=.5,cy=.5):
            for _ in range(4):
                l.add(label,VisionFrameMetrics(time.time(),b,.4,rgb,.1,0,cx,cy,.01,10,12.0,True))
        add('blackout',0,(0,0,0)); add('white20',.12); add('white50',.34); add('white80',.62)
        add('red',.25,(230,10,5)); add('green',.25,(5,230,10)); add('blue',.25,(5,10,230))
        pan=[p for p in probes if p.axis=='pan']; tilt=next(p for p in probes if p.axis=='tilt')
        # First pose barely changes; second pose moves mainly vertically in the
        # camera image.  A Pan detector that only checks x would miss it.
        add(pan[0].low_label,cx=.40,cy=.40); add(pan[0].high_label,cx=.404,cy=.403)
        add(pan[1].low_label,cx=.46,cy=.25); add(pan[1].high_label,cx=.47,cy=.56)
        add(tilt.low_label,cx=.30,cy=.34); add(tilt.high_label,cx=.42,cy=.66)
        r=l.result()
        self.assertTrue(r.accepted_for_learning,r.rejection_reasons)
        self.assertEqual(r.pan_probe_strategy,pan[1].strategy)
        self.assertEqual(r.pan_screen_direction,'down')
        self.assertGreater(r.pan_span_px,300)
        self.assertTrue(r.quality_checks['pan_motion_visible'])
        self.assertTrue(r.movement_quality_complete)

    def test_fixture_learner_selects_tilt_pose_visible_away_from_pan_center(self):
        l=FixtureLearner('Spot','spotone_11',0,(0,0,1,1),camera_locked=True,
                         expected_color=False,expected_tilt=True)
        l.set_environment(.98)
        probes=[p for p in plan_movement_probes(540,230,attempt=2,include_pan=False) if p.axis=='tilt']
        for probe in probes:l.register_movement_probe(probe)
        def add(label,b=.2,cx=.5,cy=.5,snr=12.0):
            for _ in range(4):
                l.add(label,VisionFrameMetrics(time.time(),b,.2,(180,180,180),.08,0,cx,cy,0,10,snr,True))
        add('blackout',0); add('white20',.10); add('white50',.31); add('white80',.60)
        center=next(p for p in probes if p.strategy=='tilt_pan_center')
        side=next(p for p in probes if p.strategy=='tilt_pan_minus90')
        add(center.low_label,cx=.50,cy=.50,snr=.8); add(center.high_label,cx=.50,cy=.50,snr=.8)
        add(side.low_label,cx=.28,cy=.31); add(side.high_label,cx=.44,cy=.67)
        r=l.result()
        self.assertTrue(r.accepted_for_learning,r.rejection_reasons)
        self.assertEqual(r.tilt_probe_strategy,'tilt_pan_minus90')
        self.assertGreater(r.tilt_span_px,390)
        self.assertTrue(r.quality_checks['tilt_motion_visible'])

    def test_missing_expected_pan_is_rejected_and_retried_automatically(self):
        l=FixtureLearner('Spot','spotone_11',0,(0,0,1,1),camera_locked=True,
                         expected_color=False,expected_pan=True)
        l.set_environment(.98)
        def add(label,b):
            for _ in range(4):
                l.add(label,VisionFrameMetrics(time.time(),b,.2,(180,180,180),.08,0,.5,.5,0,10,9.0,True))
        add('blackout',0); add('white20',.10); add('white50',.31); add('white80',.60)
        r=l.result()
        self.assertFalse(r.accepted_for_learning)
        self.assertFalse(r.quality_checks['pan_motion_visible'])
        self.assertIn('Pan-Bewegung nicht sicher im Kamerabild erkannt',r.rejection_reasons)
        retry=plan_autolearn_retry(r,1,3)
        self.assertTrue(retry.retry)
        self.assertEqual(retry.exposure_scale,1.0)
        self.assertIn('Pan-Achse',retry.reason)

    def test_open_fixture_learner_accepts_stable_reference_run(self):
        l=FixtureLearner('Wash','wash_rgbw',0,(0,0,1,1),learning_mode='open',camera_locked=True)
        l.set_environment(.96)
        def add(label,b=.2,rgb=(200,200,200)):
            for _ in range(5):
                l.add(label,VisionFrameMetrics(time.time(),b,.5,rgb,.08,0,.5,.5,.01,20,8.0,True))
        add('blackout',0,(0,0,0)); add('white20',.12); add('white50',.34); add('white80',.62)
        add('red',.25,(230,20,20)); add('green',.25,(20,230,20)); add('blue',.25,(20,20,230))
        r=l.result()
        self.assertTrue(r.reference_used)
        self.assertTrue(r.accepted_for_learning,r.notes)
        self.assertGreater(r.confidence,.7)

    def test_open_fixture_learner_rejects_flat_brightness_and_wrong_colors(self):
        l=FixtureLearner('Bad','rgb',0,(0,0,1,1),learning_mode='open',camera_locked=True,expected_color=True)
        l.set_environment(.95)
        def add(label,b,rgb):
            for _ in range(4): l.add(label,VisionFrameMetrics(time.time(),b,.2,rgb,.08,0,.5,.5,0,10,9.0,True))
        add('blackout',0,(0,0,0)); add('white20',.3,(180,180,180)); add('white50',.3,(180,180,180)); add('white80',.3,(180,180,180))
        add('red',.3,(160,160,160)); add('green',.3,(160,160,160)); add('blue',.3,(160,160,160))
        r=l.result()
        self.assertFalse(r.brightness_monotonic)
        self.assertEqual(r.color_accuracy,0.0)
        self.assertFalse(r.accepted_for_learning)
        self.assertFalse(r.quality_checks["brightness_progression_plausible"])
        self.assertFalse(r.quality_checks["colors_distinguishable"])
        self.assertTrue(any("Helligkeitsstufen" in x for x in r.rejection_reasons))
        self.assertTrue(any("Rot, Grün und Blau" in x for x in r.rejection_reasons))

    def test_fixture_learner_accepts_sony_source_metadata(self):
        source="Sony A6000 (WLAN / automatisch)"
        learner=FixtureLearner('Spot','spotone_11',source,(0,0,1,1))
        self.assertEqual(learner.result().camera_index,source)

    def test_show_observer_summary(self):
        o=ShowObserver(); t=time.time()
        for i in range(100):
            b=.2 + (.2 if i%10==0 else 0)
            o.add(VisionFrameMetrics(t+i*.05,b,.5,(100,50,180),.08,0,.5,.5,.02,10),beat=(i%10==0),scene='Party')
        s=o.summary()
        self.assertEqual(s['frames'],100)
        self.assertGreater(s['score'],80)
        self.assertIn('Party',s['scenes'])
        self.assertIsNotNone(s['beat_alignment'])
