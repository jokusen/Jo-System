"""Original VisionLab UI wiring; actual device APIs are replaced at boundary."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    import tkinter as tk
except ImportError:
    tk=None
if tk is not None:
    from JoLight.vision_ui import VisionLabWindow, camera_source_record, responsive_vision_geometry


@unittest.skipUnless(tk is not None, "Tk unavailable; mandatory desktop CI runs this suite")
class VisionLabImport(unittest.TestCase):
    def test_original_window_importable(self):
        self.assertIsNotNone(VisionLabWindow,"original VisionLab window not ported")

    def test_camera_id_and_geometry(self):
        if VisionLabWindow is None:
            self.fail("camera selection helpers missing")
        self.assertEqual(camera_source_record("USB/Webcam 2"),2)
        self.assertEqual(camera_source_record("CalCam local"),"CalCam local")
        with self.assertRaises(ValueError):
            camera_source_record("")
        w,h,x,y,mw,mh=responsive_vision_geometry(1280,720)
        self.assertLessEqual(x+w,1280);self.assertLessEqual(y+h,720)
        self.assertLessEqual(mw,w);self.assertLessEqual(mh,h)

    def test_overlapping_short_tests_and_operator_actions_during_autopilot_rejected(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        fake=SimpleNamespace(_research=None,_long_plan=None,_cal=None,_loc_active=True,
            _rig_active=False,_autolearn_active=False,
            fixture_var=SimpleNamespace(get=lambda:"virtual"),
            _autolearn_fixture="virtual",_claim_owned_test=Mock(return_value=True))
        fake._automatic_fixture_name=lambda:VisionLabWindow._automatic_fixture_name(fake)
        with patch("JoLight.vision_ui.messagebox.showwarning"):
            self.assertFalse(VisionLabWindow._active_test_guard(fake,"Lampenlernen"))
            self.assertFalse(VisionLabWindow._active_test_guard(fake,"Lampe finden"))
            fake._loc_active=False;fake._autolearn_active=True
            self.assertFalse(VisionLabWindow._active_test_guard(fake,"Lampe finden"))
            self.assertFalse(VisionLabWindow._active_test_guard(fake,"Lampenlernen",internal=False))
            fake._claim_owned_test.assert_not_called()
            self.assertTrue(VisionLabWindow._active_test_guard(fake,"Lampenlernen",internal=True))
            fake._autolearn_active=False
            self.assertFalse(VisionLabWindow._active_test_guard(fake,"Lampenlernen",internal=True))

    def test_network_identity_distinct_for_endpoints_and_streams(self):
        from JoLight.vision_ui import local_camera_identity
        a=local_camera_identity("calcam",("192.168.10.2",80))
        b=local_camera_identity("calcam",("192.168.10.3",80))
        self.assertNotEqual(a,b)
        self.assertEqual(a,local_camera_identity("calcam",("192.168.10.2",80)))
        self.assertNotEqual(local_camera_identity("sony",("192.168.10.2",10000,"/sony/camera")),
                            local_camera_identity("sony",("192.168.10.3",10000,"/sony/camera")))
        self.assertNotEqual(local_camera_identity("rtsp",("192.168.10.2",554,"/one","")),
                            local_camera_identity("rtsp",("192.168.10.2",554,"/two","")))
        self.assertNotIn("192.168",a)

    def test_network_preview_adapters_bind_distinct_routes(self):
        from JoLight.calcam_capture import CalCamStream, CalCamController
        from JoLight.sony_preview import SonyWifiCapture
        from JoLight.network_capture import NetworkCameraCapture
        with patch("JoLight.calcam_capture.camera_available",return_value=True), \
             patch.object(CalCamController,"read_status",return_value={"fresh_lock_required":True}), \
             patch("JoLight.calcam_capture.threading.Thread"), \
             patch("JoLight.sony_preview.camera_available",return_value=True):
            c1=CalCamStream("192.168.10.2")
            c2=CalCamStream("192.168.10.3")
            s1=SonyWifiCapture("http://192.168.10.2:10000/sony/camera")
            s2=SonyWifiCapture("http://192.168.10.3:10000/sony/camera")
            self.assertEqual(c1.network_summary,c2.network_summary)
            self.assertNotEqual(c1.camera_identity,c2.camera_identity)
            self.assertEqual(s1.network_summary,s2.network_summary)
            self.assertNotEqual(s1.camera_identity,s2.camera_identity)
        with patch("JoLight.network_capture.cv2",object()), \
             patch("JoLight.network_capture.threading.Thread"):
            r1=NetworkCameraCapture("rtsp://user:pass@192.168.10.2:554/one")
            r2=NetworkCameraCapture("rtsp://other:secret@192.168.10.2:554/one")
            r3=NetworkCameraCapture("rtsp://user:pass@192.168.10.2:554/two")
            self.assertEqual(r1.network_summary,r3.network_summary)
            self.assertEqual(r1.camera_identity,r2.camera_identity)
            self.assertNotEqual(r1.camera_identity,r3.camera_identity)
            self.assertNotIn("pass",r1.camera_identity)

    def test_scope_snapshot_precedes_operator_modal(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from JoLight.simulator import example_setup
        fixtures,_=example_setup()
        old=[("old",)]
        engine=SimpleNamespace(patches=fixtures,patch_fingerprint=lambda:tuple(old),
            state=SimpleNamespace(blackout=False,show_active=False,output_enabled=True),
            show_stop_transition_active=False,acquire_test_override=Mock())
        fake=SimpleNamespace(engine=engine,_test_owned=False,_fresh_camera=lambda:True,
            _camera_source_record=lambda:"camera-A",ambient_enabled_var=SimpleNamespace(get=lambda:False),
            cap=object(),fixture_var=SimpleNamespace(get=lambda:fixtures[0].name),_hue_config=None)
        def approve_changed(*a,**kw):
            old[0]=("new",)
            return True
        with patch("JoLight.vision_ui.messagebox.askyesno",side_effect=approve_changed):
            self.assertFalse(VisionLabWindow._claim_owned_test(fake,"test",(fixtures[0].name,)))
            engine.acquire_test_override.assert_not_called()

    def test_passive_observer_cannot_start_during_fixture_test(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        fake=SimpleNamespace(_observer_active=False,_long_plan=None,_loc_active=True,
            _cal=None,_rig_active=False,_autolearn_active=False,_research=None,
            _test_owned=True,cap=object(),observe_btn=Mock(),observe_status=Mock())
        with patch("JoLight.vision_ui.messagebox.showinfo"):
            VisionLabWindow._toggle_observer(fake)
        self.assertFalse(fake._observer_active)

    def test_rig_saved_roi_is_the_frozen_run_roi(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        fake=SimpleNamespace(_rig_active=True,_rig_results=[],_cancel_owned_override=Mock(),
            store=Mock(),_camera_source_record=lambda:"camera",_roi=(.5,0,1,1),
            _rig_roi=(0,0,.5,1),rig_prog={},_set_text=Mock(),rig_text=None,
            rig_status=Mock(),log=Mock())
        VisionLabWindow._finish_rig_mapping(fake)
        fake.store.save_rig_map.assert_called_once_with([],"camera",(0,0,.5,1))

    def test_sony_remote_cleanup_failure_cannot_release_owner(self):
        from JoLight.sony_preview import SonyWifiCapture
        from JoLight.sony_camera_client import SonyCameraError
        from contextlib import contextmanager
        from types import SimpleNamespace
        # Raise explicitly on context exit even upon a frame-read exception.
        @contextmanager
        def owned():
            try:yield lambda: (_ for _ in ()).throw(SonyCameraError("read failed"))
            finally:raise SonyCameraError("cleanup unconfirmed")
        with patch("JoLight.sony_preview.SonyClient",return_value=SimpleNamespace(preview_exclusive=owned)), \
             patch("JoLight.sony_preview.camera_available",return_value=True):
            cam=SonyWifiCapture("http://192.168.10.2:10000/sony/camera")
            cam._thread.join(1)
            self.assertFalse(cam._thread.is_alive())
            self.assertFalse(cam.release())

    def test_locked_calcam_retry_schedules_adjustment_before_new_dark_reference(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from JoLight.simulator import example_setup
        fixtures,_=example_setup()
        cap=SimpleNamespace(enable_auto=Mock(),lock_measurement=Mock(),set_control=Mock(),
                            device_status=Mock(return_value={"agc_gain":3,"aec_value":412}))
        fake=SimpleNamespace(cap=cap,engine=SimpleNamespace(patches=fixtures),
            fixture_var=SimpleNamespace(get=lambda:fixtures[0].name),
            learning_mode_var=SimpleNamespace(get=lambda:"open"),_measurement_lock=True,
            _autolearn_active=True,_autolearn_manual_controls={"agc_gain":3,"aec_value":412},
            _autolearn_attempt=2,_roi=(0.,0.,1.,1.),motion_safe=SimpleNamespace(get=lambda:False),
            _camera_source_record=lambda:"camera",_active_test_guard=Mock(return_value=True),
            _moving_test_policy=Mock(return_value=(True,True)),_next_cal_step=Mock(),
            cal_status=Mock(),cam_status=Mock(),log=Mock(),_record_long_error=Mock())
        # Avoid a synthetic moving-head permission question: the fixture is
        # deliberately already known. No output is actually generated.
        fake.engine.has_position_reference=True
        with patch("JoLight.vision_ui.messagebox.askyesno",return_value=False):
            VisionLabWindow._start_calibration(fake,internal=True)
        self.assertEqual([x[0] for x in fake._cal_steps[:4]],["prepare_auto","blackout","latency_dark","white20"])
        cap.enable_auto.assert_not_called()
        fake._apply_autolearn_camera_controls=lambda:VisionLabWindow._apply_autolearn_camera_controls(fake)
        self.assertTrue(VisionLabWindow._lock_camera_after_prepare(fake))
        self.assertTrue(fake._cal_camera_locked)
        self.assertTrue(fake._measurement_lock)
        self.assertEqual(cap.set_control.call_args_list,[unittest.mock.call("agc_gain",3),unittest.mock.call("aec_value",412)])

    def test_passive_camera_startup_budget_is_distinct_from_test_freshness(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        fake=SimpleNamespace(_closed=False,_tick_id=None,_loc_active=False,_cal=None,
            _rig_active=False,_autolearn_active=False,_long_plan=None,_research=None,
            _test_owned=False,cap=SimpleNamespace(startup_timeout_s=8.5),_camera_releasing=False,
            _read_next_frame=lambda:(False,None),_last_frame_arrival=None,_camera_open_time=10.,
            _stop_camera=Mock(),cam_status=Mock(),_record_long_error=Mock(),after=Mock(),_tick=Mock())
        with patch("JoLight.vision_ui.time.monotonic",return_value=14.):
            VisionLabWindow._tick(fake)
        fake._stop_camera.assert_not_called()
        with patch("JoLight.vision_ui.time.monotonic",return_value=19.):
            VisionLabWindow._tick(fake)
        fake._stop_camera.assert_called_once()
        fake._stop_camera.reset_mock()
        fake._last_frame_arrival=17.
        with patch("JoLight.vision_ui.time.monotonic",return_value=19.01):
            VisionLabWindow._tick(fake)
        fake._stop_camera.assert_called_once()

    def test_old_locator_transition_cannot_run_after_autopilot_restarts(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from JoLight.simulator import example_setup
        fixtures,_=example_setup()
        callback=[]
        def after(delay,action):
            callback.append(action);return str(len(callback))
        candidate=SimpleNamespace(result=SimpleNamespace(confidence=.95),
            suggested_roi=(.1,.1,.4,.4),screen_centroid=(.25,.25),
            screen_bbox=(.1,.1,.4,.4),source_roi=(0.,0.,1.,1.),strategy="full_frame")
        fake=SimpleNamespace(_locator=SimpleNamespace(evaluate=lambda:[candidate],
                dataset_images=lambda *_:None),_loc_active=True,
            _cancel_owned_override=Mock(),fixture_var=SimpleNamespace(get=lambda:fixtures[0].name),
            engine=SimpleNamespace(patches=fixtures),
            _autolearn_locator_attempt=1,_expanded_roi=lambda roi,_a,_b:roi,
            loc_status=Mock(),cal_status=Mock(),_long_plan=None,_autolearn_active=True,
            _autolearn_begin_attempt=Mock(),_autolearn_generation=object(),
            _autolearn_after_id=None,_autolearn_after_token=None,_long_after_id=None,_long_after_token=None,
            _closed=False,after=after,after_cancel=Mock())
        fake._autolearn_fixture=fixtures[0].name
        fake._automatic_fixture_name=lambda:VisionLabWindow._automatic_fixture_name(fake)
        fake._schedule_autolearn_step=lambda delay,action:VisionLabWindow._schedule_autolearn_step(fake,delay,action)
        fake._invalidate_autolearn_callbacks=lambda:VisionLabWindow._invalidate_autolearn_callbacks(fake)
        with patch("JoLight.vision_ui.FixtureLocatorBank.best",return_value=candidate), \
             patch("JoLight.vision_ui.plan_fixture_locator_action",return_value="accept"):
            VisionLabWindow._finish_fixture_locator(fake)
        self.assertEqual(len(callback),1)
        VisionLabWindow._end_autolearn(fake,"old run stopped")
        fake._autolearn_active=True
        # Simulate a callback already dispatched before Tk cancellation.
        callback[0]()
        fake._autolearn_begin_attempt.assert_not_called()

    def test_stale_long_pump_cannot_affect_replacement_plan(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        callback=[]
        def after(delay,action):
            callback.append(action);return str(len(callback))
        fake=SimpleNamespace(_long_plan=object(),_long_after_id=None,_long_after_token=None,
            _autolearn_generation=object(),_autolearn_active=True,_closed=False,
            _autolearn_after_id=None,_autolearn_after_token=None,after=after,after_cancel=Mock(),
            _long_learning_pump=Mock())
        VisionLabWindow._long_schedule(fake,.2)
        fake._long_plan=object()
        VisionLabWindow._long_schedule(fake,.2)
        callback[0]()
        fake._long_learning_pump.assert_not_called()
        callback[1]()
        fake._long_learning_pump.assert_called_once()

    def test_white20_does_not_time_already_lit_frames_without_dark_transition(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        bright=SimpleNamespace(brightness=.2,signal_to_noise=8.,reference_used=True)
        dark=SimpleNamespace(brightness=.001,signal_to_noise=.2,reference_used=True)
        fake=SimpleNamespace(_cal=Mock(),_cal_index=0,
            _cal_steps=[("white20","test",None,.7,.5)],_cal_step_started=10.,
            _override_confirmed_at=9.95,_cal_reference=object(),_cal_photometric_roi=(0,0,1,1),
            _roi=(0,0,1,1),_cal_full_noise_floor=0,_cal_noise_floor=0,_cal_camera_locked=True,
            _cal_response_seen=False,_cal_latency_dark_confirmed=False,_cal_latency_observed_dark=False,
            _cal_latency_probe_invalid=False,_last_frame_arrival=10.1,
            response_analyzer=SimpleNamespace(analyze=Mock(return_value=bright)),
            _record_long_error=Mock(),log=Mock())
        with patch("JoLight.vision_ui.time.monotonic",return_value=10.1):
            VisionLabWindow._calibration_tick(fake,None,object())
        fake._cal.add_response_time.assert_not_called()
        fake._cal_latency_dark_confirmed=True
        with patch("JoLight.vision_ui.time.monotonic",return_value=10.15):
            VisionLabWindow._calibration_tick(fake,None,object())
        fake._cal.add_response_time.assert_not_called()
        self.assertTrue(fake._cal_latency_probe_invalid)
        # A separate new timing probe, after a newly verified dark interval.
        fake._cal_latency_probe_invalid=False;fake._cal_latency_observed_dark=False
        fake.response_analyzer.analyze.return_value=dark
        fake._last_frame_arrival=10.2
        with patch("JoLight.vision_ui.time.monotonic",return_value=10.2):
            VisionLabWindow._calibration_tick(fake,None,object())
        fake.response_analyzer.analyze.return_value=bright
        fake._last_frame_arrival=10.3
        with patch("JoLight.vision_ui.time.monotonic",return_value=10.3):
            VisionLabWindow._calibration_tick(fake,None,object())
        fake._cal.add_response_time.assert_called_once()
        self.assertAlmostEqual(fake._cal.add_response_time.call_args.args[0],350.)

    def test_latency_dark_confirmation_requires_end_of_interval_to_be_dark(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        dark=SimpleNamespace(brightness=.001,signal_to_noise=.2,reference_used=True)
        bright=SimpleNamespace(brightness=.2,signal_to_noise=8.,reference_used=True)
        for end_metric,confirmed in ((dark,True),(bright,False)):
            fake=SimpleNamespace(_cal=Mock(),_cal_index=0,
                _cal_steps=[("latency_dark","test",None,.55,.65)],_cal_step_started=10.,
                _cal_reference=object(),_cal_photometric_roi=(0,0,1,1),
                _roi=(0,0,1,1),_cal_full_noise_floor=0,_cal_noise_floor=0,_cal_camera_locked=True,
                _cal_latency_dark_frames=0,_cal_latency_dark_confirmed=False,_next_cal_step=Mock(),
                response_analyzer=SimpleNamespace(analyze=Mock(return_value=dark)),
                _record_long_error=Mock(),log=Mock())
            for now in (10.6,10.8):
                with patch("JoLight.vision_ui.time.monotonic",return_value=now):
                    VisionLabWindow._calibration_tick(fake,None,object())
            fake.response_analyzer.analyze.return_value=end_metric
            with patch("JoLight.vision_ui.time.monotonic",return_value=11.21):
                VisionLabWindow._calibration_tick(fake,None,object())
            self.assertEqual(fake._cal_latency_dark_confirmed,confirmed)
            fake._next_cal_step.assert_called_once()

    def test_rig_abort_leaves_non_rig_calibration_owner_intact(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        fake=SimpleNamespace(_long_plan=None,_rig_active=False,_cal=object(),
            _cancel_owned_override=Mock(),rig_status=Mock())
        VisionLabWindow._abort_rig_mapping(fake)
        fake._cancel_owned_override.assert_not_called()

    def test_camera_stop_finalizes_observer_before_releasing_camera(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        events=[]
        fake=SimpleNamespace(_observer_active=True,_observer=object(),_research=None,_long_plan=None,
            _loc_active=False,_cal=None,_rig_active=False,_autolearn_active=False,_test_owned=False,
            _release_owned_test=Mock(),vision_dmx_status=Mock(),_release_camera=lambda:events.append("release") or True,
            log=Mock(),observe_status=Mock())
        def finalize():
            events.append("finalize");fake._observer_active=False
        fake._toggle_observer=finalize
        self.assertTrue(VisionLabWindow._stop_camera(fake))
        self.assertEqual(events,["finalize","release"])
        self.assertFalse(fake._observer_active)

    def test_general_learning_abort_routes_to_actual_active_owner(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        fake=SimpleNamespace(_long_plan=None,_rig_active=True,_research=None,
            _abort_calibration=Mock(),_cancel_active_fixture_tests=Mock())
        VisionLabWindow._abort_all_learning(fake)
        fake._cancel_active_fixture_tests.assert_called_once()
        fake._abort_calibration.assert_not_called()

    def test_main_setup_reload_and_existing_window_refresh_selectors(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from JoLight.app_ui import JoLightApp
        window=SimpleNamespace(winfo_exists=lambda:1,refresh_patch_selectors=Mock(),lift=Mock())
        fake=SimpleNamespace(session=SimpleNamespace(apply_document=Mock()),
            engine=SimpleNamespace(patches=[],room=object()),_refresh_patch_tree=Mock(),
            _vision_window=window,log=Mock())
        self.assertTrue(JoLightApp.reload_setup(fake,object()))
        window.refresh_patch_selectors.assert_called_once()
        self.assertIs(JoLightApp.open_vision_lab(fake),window)
        self.assertEqual(window.refresh_patch_selectors.call_count,2)

    def test_patch_refresh_preserves_only_still_selected_names(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        class Box:
            def __init__(self):self.names=["old","keep"];self.selected=[0,1]
            def get(self,_a,_b):return tuple(self.names)
            def curselection(self):return tuple(self.selected)
            def delete(self,*a):self.names=[];self.selected=[]
            def insert(self,_a,name):self.names.append(name)
            def selection_set(self,index):self.selected.append(index)
            def configure(self,**kw):pass
        value=["old"]
        fake=SimpleNamespace(engine=SimpleNamespace(patches=[
              SimpleNamespace(name="new",enabled=True),SimpleNamespace(name="keep",enabled=True)]),
            fixture_var=SimpleNamespace(get=lambda:value[0],set=lambda x:value.__setitem__(0,x)),
            fixture_combo=Mock(),_eligible_learning_fixtures=lambda:["new","keep"],
            rig_fixture_list=Box(),dataset_fixture_list=Box())
        VisionLabWindow.refresh_patch_selectors(fake)
        self.assertEqual(value,["new"])
        fake.fixture_combo.configure.assert_called_once_with(values=("new","keep"))
        for box in (fake.rig_fixture_list,fake.dataset_fixture_list):
            self.assertEqual(box.names,["new","keep"])
            self.assertEqual(box.selected,[1])

    def test_research_clipping_is_frame_relative_even_for_saturated_blue(self):
        import numpy as np
        from JoLight.vision import FrameAnalyzer
        from JoLight.fixture_research import beam_roi_from_metrics
        frame=np.zeros((100,100,3),dtype=np.uint8)
        frame[40:60,45:55]=[180,180,180]  # 2% bright support
        frame[40,45:49]=[255,255,255]    # 4 clipped pixels
        metric=FrameAnalyzer().analyze(frame)
        record=VisionLabWindow._research_metric_record(metric)
        self.assertAlmostEqual(metric.overexposed_fraction,.02)
        self.assertAlmostEqual(record["overexposed_fraction"],.0004)
        self.assertIsNotNone(beam_roi_from_metrics(record,min_signal=.001)[0])
        frame[20,20]=[255,0,0]   # clipping outside the luma bright mask
        metric=FrameAnalyzer().analyze(frame)
        self.assertAlmostEqual(VisionLabWindow._research_metric_record(metric)["overexposed_fraction"],.0005)

    def test_manual_roi_does_not_change_frozen_research_measurement(self):
        from types import SimpleNamespace
        original=(.1,.2,.3,.4)
        fake=SimpleNamespace(_roi=original,_roi_drag=(.2,.2,.8,.8),
            _research={"paused":False},_test_owned=True,_loc_active=False,_cal=None,
            _rig_active=False,_autolearn_active=False,_long_plan=None,_observer_active=False,
            _canvas_to_frame=lambda *_:(.9,.9))
        fake._manual_roi_available=lambda:VisionLabWindow._manual_roi_available(fake)
        VisionLabWindow._roi_end(fake,SimpleNamespace(x=1,y=1))
        self.assertEqual(fake._roi,original)
        VisionLabWindow._roi_full(fake)
        self.assertEqual(fake._roi,original)
        fake._research=None;fake._test_owned=False
        VisionLabWindow._roi_full(fake)
        self.assertEqual(fake._roi,(0,0,1,1))

    def test_automatic_transition_restores_exact_plan_fixture_not_other_authorized_fixture(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        selected=["A"];callbacks=[]
        fake=SimpleNamespace(_research=None,_loc_active=False,_cal=None,_rig_active=False,
            _autolearn_active=True,_long_plan=SimpleNamespace(active_fixture="A",settings=SimpleNamespace(fixtures=("A","B"))),
            fixture_var=SimpleNamespace(get=lambda:selected[0],set=lambda x:selected.__setitem__(0,x)),
            _claim_owned_test=Mock(return_value=True),_autolearn_generation=object(),
            _autolearn_after_id=None,_autolearn_after_token=None,_closed=False,
            after=lambda _,cb:callbacks.append(cb) or "1",after_cancel=Mock())
        fake._automatic_fixture_name=lambda:VisionLabWindow._automatic_fixture_name(fake)
        actual=[]
        VisionLabWindow._schedule_autolearn_step(fake,700,lambda:actual.append(fake.fixture_var.get()))
        selected[0]="B"
        with patch("JoLight.vision_ui.messagebox.showwarning"):
            self.assertFalse(VisionLabWindow._active_test_guard(fake,"Lampe finden",internal=True))
        fake._claim_owned_test.assert_not_called()
        callbacks[0]()
        self.assertEqual(actual,["A"])
        self.assertTrue(VisionLabWindow._active_test_guard(fake,"Lampe finden",internal=True))

    def test_long_hue_config_is_not_mutated_before_consent_and_successful_save(self):
        from dataclasses import replace
        from types import SimpleNamespace
        from unittest.mock import Mock
        from JoLight.hue_bridge import HueConfig
        previous=HueConfig(host="192.168.10.2",username="test",bridge_id="demo",
                          enabled=True,selected_light_ids=("1","2"))
        proposed=replace(previous,selected_light_ids=("3",))
        for accepted,save_fails in ((False,False),(True,True),(True,False)):
            fake=SimpleNamespace(_research=None,_hue_config=previous,_hue_consent=None,
                ambient_enabled_var=SimpleNamespace(get=lambda:True),
                _hue_store=SimpleNamespace(load_pending_restore=lambda:None,
                    save=Mock(side_effect=OSError("save failed") if save_fails else None)),
                _ambient_config_for_ui=lambda **kw:proposed,
                _release_owned_test=Mock())
            def consent(*args,**kw):
                self.assertEqual(fake._hue_config,previous)
                self.assertEqual(kw.get("hue_candidate"),proposed)
                return accepted
            fake._claim_owned_test=consent
            with patch("JoLight.vision_ui.messagebox.showwarning"):
                result=VisionLabWindow._prepare_long_learning_safety(fake,("Lamp1",))
            self.assertEqual(result,accepted and not save_fails)
            self.assertEqual(fake._hue_config,proposed if result else previous)
            self.assertEqual(fake._hue_consent,proposed if result else None)
            if accepted and save_fails:fake._release_owned_test.assert_called_once()

    def test_rtsp_unconfirmed_native_release_retains_camera_owner(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from JoLight.network_capture import NetworkCameraCapture
        handle=Mock()
        handle.isOpened.return_value=True
        handle.read.return_value=(False,None)
        handle.release.side_effect=RuntimeError("native release failed")
        backend=SimpleNamespace(CAP_PROP_OPEN_TIMEOUT_MSEC=1,CAP_PROP_READ_TIMEOUT_MSEC=2,
            CAP_FFMPEG=3,CAP_PROP_BUFFERSIZE=4,VideoCapture=Mock(return_value=handle))
        with patch("JoLight.network_capture.cv2",backend):
            cap=NetworkCameraCapture("rtsp://192.168.10.2:554/demo")
            cap._thread.join(1)
            self.assertFalse(cap._thread.is_alive())
            self.assertFalse(cap.release())
            self.assertIn("cleanup unconfirmed",cap.last_error)

    def test_rig_map_uses_full_frame_centroid_for_sub_roi(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        fake=SimpleNamespace(_rig_locator=SimpleNamespace(result=lambda:
                    SimpleNamespace(centroid_x=.5,centroid_y=.5,peak_change=.3,changed_fraction=.1,confidence=.9)),
            _rig_step_started=10.,_rig_steps=[("A",False)],_rig_index=0,
            _rig_phase="on",_rig_roi=(0.,0.,.5,1.),_rig_results=[],_next_rig_step=Mock())
        with patch("JoLight.vision_ui.time.monotonic",return_value=11.):
            VisionLabWindow._rig_mapping_tick(fake,object())
        self.assertAlmostEqual(fake._rig_results[0]["screen_x"],.25)
        self.assertAlmostEqual(fake._rig_results[0]["screen_y"],.5)
        self.assertEqual(fake._rig_results[0]["coordinate_space"],"full_frame_v2")

    def test_new_beam_roi_rebuilds_dark_noise_and_stability_from_same_frames(self):
        import numpy as np
        from types import SimpleNamespace
        from unittest.mock import Mock
        from JoLight.vision import FixtureLearner,ReferenceFrameAnalyzer
        first=(0.,0.,.25,.25);target=(.5,.5,1.,1.)
        frames=[]
        for value in (0,20,40,5,50):
            frame=np.zeros((32,32,3),dtype=np.uint8);frame[16:24,16:24]=value;frames.append(frame)
        cal=FixtureLearner("A","spotone_11","camera",first)
        analyzer=ReferenceFrameAnalyzer()
        fake=SimpleNamespace(_cal=cal,response_analyzer=analyzer,_cal_reference_frames=frames,
            _cal_reference_roi=first,_cal_photometric_roi=first,_cal_reference=None,
            _cal_target_by_label={"target_search_01":object()},_cal_target_metrics=[],
            _cal_target_observations=[],_cal_index=0,_cal_steps=[("target_search_01",),( "white20",)],
            _ambient_sample=Mock(),fixture_var=SimpleNamespace(get=lambda:"A"),engine=SimpleNamespace(patches=[]),
            _long_plan=None,store=Mock(),cal_status=Mock(),_record_long_error=Mock(),log=Mock(),
            _abort_calibration=Mock())
        fake._rebuild_cal_dark_reference=lambda roi:VisionLabWindow._rebuild_cal_dark_reference(fake,roi)
        self.assertTrue(VisionLabWindow._prepare_dark_reference(fake))
        old_noise=fake._cal_noise_floor
        expected_noise=analyzer.background_noise(frames,fake._cal_reference,target)
        expected_stability=analyzer.background_stability(frames,fake._cal_reference,target)
        self.assertNotEqual(old_noise,expected_noise)
        assessment=SimpleNamespace(accepted=True,pan=.7,tilt=.7,suggested_roi=target,to_dict=lambda:{"score":.9})
        with patch("JoLight.vision_ui.assess_beam_target",return_value=assessment):
            VisionLabWindow._finish_beam_target_step(fake,"target_search_01")
        self.assertEqual(fake._cal_reference_roi,target)
        self.assertEqual(fake._cal_photometric_roi,target)
        self.assertEqual(fake._cal_noise_floor,expected_noise)
        self.assertEqual(cal.background_stability,expected_stability)
        self.assertEqual(len(cal.samples["blackout"]),len(frames))

    def test_rejected_hue_enable_toggle_restores_saved_value(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from JoLight.hue_bridge import HueConfig
        for busy,pending,save_fails in ((True,False,False),(False,True,False),(False,False,True)):
            old=HueConfig(host="192.168.10.2",username="test",bridge_id="demo",enabled=False)
            proposed=HueConfig(host=old.host,username=old.username,bridge_id=old.bridge_id,enabled=True)
            selected=[True]
            fake=SimpleNamespace(_long_plan=object() if busy else None,_ambient_original_state={},
                _hue_config=old,ambient_enabled_var=SimpleNamespace(get=lambda:selected[0],set=lambda x:selected.__setitem__(0,x)),
                ambient_status_var=Mock(),_ambient_config_for_ui=lambda **kwargs:proposed,
                _hue_store=SimpleNamespace(load_pending_restore=lambda:{"1":{}} if pending else {},
                    save=Mock(side_effect=OSError("save failed") if save_fails else None)))
            VisionLabWindow._ambient_enabled_changed(fake)
            self.assertFalse(selected[0])
            self.assertEqual(fake._hue_config,old)

    def test_isolated_raw_research_excludes_haze_and_multi_fixture(self):
        from JoLight.vision_ui import raw_research_fixture
        from JoLight.fixtures import FixturePatch
        from JoLight.simulator import example_setup
        fixtures,_=example_setup()
        self.assertEqual(raw_research_fixture([fixtures[0]],fixtures[0].name),fixtures[0])
        with self.assertRaises(PermissionError):
            raw_research_fixture(fixtures,fixtures[0].name)
        with self.assertRaises(PermissionError):
            raw_research_fixture([FixturePatch("manual fog","hz200_2",1)],"manual fog")


    def test_hue_session_needs_exact_operator_scope_and_snapshot_before_change(self):
        from types import SimpleNamespace
        from JoLight.vision_ui import VisionLabWindow
        from JoLight.hue_ambient import HueConfig,HueLight
        events=[]
        cfg=HueConfig(host="127.0.0.1",username="test",bridge_id="demo",
                      enabled=True,selected_light_ids=("1",))
        original={"1":{"on":False,"bri":31}}
        class Client:
            def lights(self):return [HueLight("1","virtual",True)]
            def authorize_control(self,b,ids,*,local_operator_confirmed):
                events.append(("scope",b,tuple(ids),local_operator_confirmed))
            def capture_state(self,ids):
                events.append(("capture",tuple(ids)));return original
            def all_off(self,ids):events.append(("off",tuple(ids)))
            def revoke_control(self):events.append(("revoke",))
        store=SimpleNamespace(load_pending_restore=lambda:None,
            save_last_restore=lambda val:events.append(("last",val)),
            save_pending_restore=lambda val:events.append(("pending",val)))
        fake=SimpleNamespace(_hue_config=cfg,_hue_client=Client(),_hue_consent=None,
            _hue_store=store,ambient_enabled_var=SimpleNamespace(get=lambda:True),
            ambient_status_var=SimpleNamespace(set=lambda val:None),
            _record_long_error=lambda *args,**kwargs:None,_ambient_sample=lambda *args:None)
        with patch("JoLight.vision_ui.HueBridgeClient",return_value=fake._hue_client):
            self.assertFalse(VisionLabWindow._prepare_ambient_session(fake))
            self.assertEqual(events,[])
            fake._hue_consent=cfg
            self.assertTrue(VisionLabWindow._prepare_ambient_session(fake))
        self.assertEqual(events,[("scope","demo",("1",),True),("capture",("1",)),
                                 ("last",original),("pending",original),("off",("1",))])
        self.assertEqual(fake._ambient_restore_target,original)


    def test_failed_camera_release_retains_owner_and_disables_sampling(self):
        from types import SimpleNamespace
        from JoLight.vision_ui import VisionLabWindow
        class Cam:
            closed=False
            def release(self):return self.closed
            def isOpened(self):return not self.closed
        cap=Cam()
        fake=SimpleNamespace(cap=cap,_camera_releasing=False,
            last_frame=object(),last_metric=object(),_last_frame_id=2,
            _last_frame_arrival=1.,_active_camera_identity="camera",
            cam_status=SimpleNamespace(config=lambda **kw:None))
        self.assertFalse(VisionLabWindow._release_camera(fake))
        self.assertIs(fake.cap,cap)
        self.assertTrue(fake._camera_releasing)
        self.assertIsNone(fake.last_frame)
        cap.closed=True
        self.assertTrue(VisionLabWindow._release_camera(fake))
        self.assertIsNone(fake.cap)
        self.assertFalse(fake._camera_releasing)



@unittest.skipUnless(tk is not None and (os.name=="nt" or os.environ.get("DISPLAY")),
                     "virtual display needed")
class VisionWindowSmoke(unittest.TestCase):
    def setUp(self):
        # An unexpected error must fail CI, not open a modal window forever.
        for method in ("showerror","showwarning","showinfo"):
            patcher=patch("tkinter.messagebox."+method,side_effect=lambda *a,**kw: self.fail(str(a)[:300]))
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_silent_constructor_and_explicit_private_store(self):
        from JoLight.desktop_session import DesktopSession
        from JoLight.simulator import example_setup
        from JoLight.app_ui import JoLightApp
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            patch_list,room=example_setup()
            session=DesktopSession(root,patch_list,room)
            app=JoLightApp(session)
            try:
                with patch("JoLight.vision_ui.discover_cameras",side_effect=AssertionError("automatic probe")), \
                     patch("JoLight.vision_ui.open_camera",side_effect=AssertionError("camera auto opened")), \
                     patch("JoLight.vision_ui.discover_hue_bridges",side_effect=AssertionError("Hue auto probe")), \
                     patch("JoLight.vision_ui.MobileMonitorServer",side_effect=AssertionError("mobile auto start")):
                    window=VisionLabWindow(app,root,session.engine)
                    app.update_idletasks();app.update()
                    self.assertIsNone(window.cap)
                    self.assertFalse(window.vision_dmx_unlock.get())
                    self.assertFalse(window.dataset_images_var.get())
                    self.assertFalse(window.mobile_auto_var.get())
                    self.assertFalse(window.ambient_enabled_var.get())
                    self.assertFalse(session.engine.state.output_enabled)
                    window._close()
                    self.assertFalse(session.engine.state.show_active)
            finally:
                app.on_close()

    def _step(self,window):
        if window._tick_id is not None:
            window.after_cancel(window._tick_id)
            window._tick_id=None
        window._tick()

    def test_application_window_single_instance_and_real_fresh_frame_analysis(self):
        import numpy as np
        from JoLight.desktop_session import DesktopSession
        from JoLight.simulator import example_setup
        from JoLight.app_ui import JoLightApp
        from JoLight.camera_capture import LatestFrame
        class Camera:
            def __init__(self):self.frames=LatestFrame();self.closed=False
            def read_fresh(self,**kw):return self.frames.read_fresh(**kw)
            def release(self):self.closed=True;self.frames.close();return True
            def isOpened(self):return not self.closed
        with tempfile.TemporaryDirectory() as temp:
            fixtures,room=example_setup()
            session=DesktopSession(Path(temp),fixtures,room)
            app=JoLightApp(session)
            try:
                window=app.open_vision_lab()
                self.assertIsNotNone(window)
                self.assertIs(app.open_vision_lab(),window)
                camera=Camera()
                with patch("JoLight.vision_ui.open_camera",return_value=camera):
                    window.cam_var.set("USB/Webcam 0")
                    window._start_camera()
                camera.frames.publish(np.full((32,32,3),40,dtype=np.uint8))
                self._step(window)
                self.assertIsNotNone(window.last_metric)
                count=window._frame_counter
                self._step(window)
                self.assertEqual(window._frame_counter,count)
                camera.frames.publish(np.full((32,32,3),200,dtype=np.uint8))
                self._step(window)
                self.assertEqual(window._frame_counter,count+1)
                self.assertTrue(window._stop_camera())
                self.assertTrue(camera.closed)
                self.assertIsNone(window.cap)
            finally:app.on_close()

    def test_raw_research_pause_resume_keeps_exact_private_writer_and_releases_output(self):
        import numpy as np
        from JoLight.desktop_session import DesktopSession
        from JoLight.simulator import example_setup
        from JoLight.app_ui import JoLightApp
        from JoLight.camera_capture import LatestFrame
        from JoLight.research_archive import inspect_archive
        from JoLight.output_ownership import OutputOwner
        class Camera:
            def __init__(self):self.frames=LatestFrame()
            def read_fresh(self,**kw):return self.frames.read_fresh(**kw)
            def release(self):self.frames.close();return True
            def isOpened(self):return True
        with tempfile.TemporaryDirectory() as temp:
            fixtures,room=example_setup()
            session=DesktopSession(Path(temp),[fixtures[0]],room)
            app=JoLightApp(session)
            try:
                window=app.open_vision_lab()
                self.assertIsNotNone(window)
                camera=Camera()
                with patch("JoLight.vision_ui.open_camera",return_value=camera):
                    window.cam_var.set("USB/Webcam 0")
                    window._start_camera()
                camera.frames.publish(np.full((32,32,3),40,dtype=np.uint8))
                self._step(window)
                session.arm()
                window.fixture_var.set(fixtures[0].name)
                for flag in (window.research_lab_var,window.research_effects_var,window.research_physical_var):
                    flag.set(True)
                with patch("JoLight.vision_ui.messagebox.askyesno",return_value=True):
                    window._start_fixture_research()
                    self.assertIsNotNone(window._research)
                    folder=window._research["folder"]
                    self.assertEqual(session.engine.output_owner,OutputOwner.AUTONOMOUS_TEST)
                    window._pause_fixture_research("controlled pause")
                    self.assertTrue(window._research["paused"])
                    self.assertEqual(session.engine.output_owner,OutputOwner.NONE)
                    checkpoint=window.sessions.load_fixture_research_checkpoint()
                    self.assertEqual(Path(checkpoint["folder"]),Path(folder))
                    camera.frames.publish(np.full((32,32,3),45,dtype=np.uint8))
                    self._step(window)
                    window._resume_fixture_research()
                    self.assertFalse(window._research["paused"])
                    self.assertEqual(window._research["folder"],folder)
                    self.assertEqual(session.engine.output_owner,OutputOwner.AUTONOMOUS_TEST)
                    window._pause_fixture_research("operator partial finish")
                    # Even a new connection to the same USB index is not proof
                    # that it is the unchanged physical viewpoint.
                    replacement=Camera()
                    with patch("JoLight.vision_ui.open_camera",return_value=replacement):
                        window._start_camera()
                    replacement.frames.publish(np.full((32,32,3),45,dtype=np.uint8))
                    self._step(window)
                    with patch("JoLight.vision_ui.messagebox.showerror") as warning:
                        window._resume_fixture_research()
                        warning.assert_called_once()
                    self.assertTrue(window._research["paused"])
                    self.assertEqual(session.engine.output_owner,OutputOwner.NONE)
                    window._complete_fixture_research("Partial",completed=False)
                    self.assertIsNone(window._research)
                    self.assertEqual(session.engine.output_owner,OutputOwner.NONE)
                    info=inspect_archive(folder)
                    self.assertTrue(info["finish_recorded"])
            finally:app.on_close()



if __name__=="__main__":
    unittest.main()
