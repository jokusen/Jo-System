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
try:
    from JoLight.vision_ui import VisionLabWindow, camera_source_record, responsive_vision_geometry
except ImportError:
    VisionLabWindow=None


class VisionLabImport(unittest.TestCase):
    def test_original_window_importable(self):
        if tk is None:
            self.skipTest("Tk unavailable")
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
                    window._complete_fixture_research("Partial",completed=False)
                    self.assertIsNone(window._research)
                    self.assertEqual(session.engine.output_owner,OutputOwner.NONE)
                    info=inspect_archive(folder)
                    self.assertTrue(info["finish_recorded"])
            finally:app.on_close()



if __name__=="__main__":
    unittest.main()
