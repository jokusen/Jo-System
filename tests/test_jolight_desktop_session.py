"""Desktop UI drives the production engine; tests never touch live devices."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from JoLight.models import AudioFeatures
from JoLight.outputs import NullOutput
from JoLight.simulator import example_setup
from JoLight.room_editor_model import RoomEditorModel
try:
    from JoLight.desktop_session import DesktopSession, ArtNetRoute, load_desktop_setup
except ImportError:
    DesktopSession = None


class AudioStub:
    """Only the physical source boundary is substituted."""
    def __init__(self):
        self.callback = None
        self.capture_active = False
        self.last_error = ""
        self.active_backend = "synthetic input boundary"
        self.starts = 0

    def start(self, source, callback):
        self.starts += 1
        self.callback = callback
        self.capture_active = True

    def stop(self):
        self.capture_active = False


class RecordingOutput(NullOutput):
    def __init__(self, *args, **kwargs):
        super().__init__()
        self.frames = []
        self.closed = False

    def send(self, dmx):
        super().send(dmx)
        self.frames.append(self.last)

    def close(self):
        self.closed = True


class DesktopSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.assertIsNotNone(DesktopSession, "desktop owner not available")
        self.now = 100.0
        self.audio = AudioStub()
        self.output = RecordingOutput()
        self.patches, self.room = example_setup()
        self.session = None

    def make(self, live=False):
        route = ArtNetRoute("127.0.0.1", 0) if live else None
        self.session = DesktopSession(self.root, self.patches, self.room,
                    route=route, audio=self.audio,
                    sender_factory=lambda _route: self.output, clock=lambda:self.now)
        self.addCleanup(self.session.close)
        return self.session

    def feature(self, energy=.5, stamp=None):
        return AudioFeatures(timestamp=self.now if stamp is None else stamp,
                             energy=energy, bass=.4, mid=.2, high=.1)

    def feed(self, energy=.5, stamp=None):
        self.audio.callback(self.feature(energy,stamp))
        self.session.tick()

    def test_idle_construct_and_start_no_socket_no_audio(self):
        with patch("JoLight.artnet.socket.socket", side_effect=AssertionError("network")):
            s=self.make()
            s.start()
            self.assertFalse(s.engine.state.output_enabled)
            self.assertFalse(s.engine.state.show_active)
            self.assertEqual(self.audio.starts,0)
            s.tick()
            self.assertEqual(s.mode,"Aus")
            self.assertFalse(s.engine.has_transmitted_frame)
            self.assertEqual(list(self.root.iterdir()),[])

    def test_physical_arming_does_not_resume_preselected_mode(self):
        s=self.make(live=True)
        self.assertFalse(s.engine.state.output_enabled)
        with self.assertRaises((ValueError,RuntimeError,PermissionError)):
            s.select_mode("Party")
        self.assertEqual(self.output.frames,[])
        s.arm()
        self.assertFalse(s.engine.state.show_active)
        self.assertEqual(s.mode,"Aus")
        self.assertEqual(self.output.frames,[])
        with self.assertRaises((ValueError,RuntimeError,PermissionError)):
            s.select_mode("Party")
        s.start_audio("sc:test")
        self.feed()
        s.arm()
        s.select_mode("Party")
        self.assertTrue(s.engine.state.show_active)
        self.assertEqual(s.mode,"Party")
        s.blackout(True)
        self.assertFalse(s.engine.state.show_active)
        s.blackout(False)
        self.assertEqual(s.mode,"Aus")
        self.assertFalse(s.engine.state.show_active)

    def test_demo_cannot_drive_live_route(self):
        s=self.make(live=True)
        with self.assertRaises((ValueError,RuntimeError,PermissionError)):
            s.toggle_demo()
        self.assertFalse(s.demo_running)
        self.assertEqual(self.output.frames,[])

    def test_preview_uses_real_brain_and_engine(self):
        s=self.make()
        s.toggle_demo()
        s.arm()
        s.select_mode("Rock")
        s.tick()
        self.assertEqual(s.engine.latest_intent.mode,"Rock")
        frame=s.engine.render_frame(s.engine.latest_intent, time.monotonic())
        self.assertEqual(len(frame),512)
        self.assertNotEqual(bytes(frame),bytes(512))
        self.assertIsInstance(s.engine.sender,NullOutput)
        self.assertFalse(s.engine.state.haze_enabled)
        s.disarm()
        self.assertEqual(s.mode,"Aus")

    def test_stale_input_and_callback_after_source_switch(self):
        s=self.make(live=True)
        s.start_audio("sc:one")
        self.feed()
        s.arm()
        s.select_mode("Rock")
        first=self.audio.callback
        s.start_audio("sc:two")
        self.assertFalse(s.engine.state.output_enabled)
        first(self.feature(.99))
        s.tick()
        self.assertFalse(s.has_fresh_audio())
        s.arm()
        with self.assertRaises((ValueError,RuntimeError,PermissionError)):
            s.select_mode("Rock")
        self.feed(.3)
        s.select_mode("Rock")
        self.now+=4
        s.tick()
        self.assertFalse(s.engine.state.output_enabled)
        self.assertEqual(s.mode,"Aus")

    def test_old_timestamp_does_not_hide_watchdog(self):
        s=self.make(live=True)
        s.start_audio("sc:test")
        self.feed()
        s.arm()
        s.select_mode("Party")
        self.now+=4
        self.feed(.9,stamp=100.)
        self.assertFalse(s.engine.state.output_enabled)
        self.assertFalse(s.has_fresh_audio())

    def test_error_not_overwritten_by_later_frame(self):
        s=self.make(live=True)
        s.start_audio("sc:test")
        self.feed()
        s.arm()
        s.select_mode("Rock")
        self.audio.callback(AudioFeatures(timestamp=-1.))
        self.audio.callback(self.feature())
        s.tick()
        self.assertFalse(s.engine.state.output_enabled)
        self.assertEqual(s.mode,"Aus")
        self.assertFalse(s.has_fresh_audio())

    def test_master_and_feedback_are_private_no_haze(self):
        s=self.make()
        s.set_master(40)
        self.assertEqual(s.engine.state.master_intensity,.4)
        with self.assertRaises(ValueError):
            s.set_master(float("nan"))
        s.record_taste("like_overall")
        data=json.loads((self.root/"taste.json").read_text())
        self.assertEqual(data["events"][0]["kind"],"like_overall")
        self.assertFalse(s.engine.state.haze_enabled)

    def test_private_feedback_does_not_overwrite_external_history(self):
        s=self.make()
        s.record_taste("like_overall")
        p=self.root/"taste.json"
        value=json.loads(p.read_text())
        value["events"].append({"kind":"color_like"})
        p.write_text(json.dumps(value))
        before=p.read_bytes()
        with self.assertRaises((ValueError,RuntimeError)):
            s.record_taste("too_much")
        self.assertEqual(p.read_bytes(),before)

    def test_feedback_records_actual_engine_recipes_despite_environment_overlay(self):
        overlay=self.root/"overlay.json"
        overlay.write_text(json.dumps({"overrides":{"Dinner Ambient":{"movement_scale":1.9}}}))
        with patch.dict(os.environ,{"JOLIGHT_RECIPE_OVERLAY":str(overlay)}):
            s=self.make()
            s.select_mode("Dinner")
            s.engine.render_frame(s.engine.latest_intent,time.monotonic())
            result=s.record_taste("keep_look")
            recipe=next(r for r in s.engine.recipe_engine.library.recipes if r.name=="Dinner Ambient")
            self.assertEqual(result["recipes"]["Dinner Ambient"]["movement_scale"],recipe.movement_scale)
            self.assertEqual(recipe.movement_scale,.72)

    def test_setup_snapshot_binds_room_and_patch(self):
        from dataclasses import asdict
        patch=[asdict(p)|{"roles":list(p.roles)} for p in self.patches]
        path=self.root/"setup.json"
        path.write_text(json.dumps({"patch":{"fixtures":patch},
                                    "room":RoomEditorModel(self.room).snapshot()}))
        loaded,room=load_desktop_setup(path)
        self.assertEqual([x.name for x in loaded],[x.name for x in self.patches])
        self.assertEqual(room.name,self.room.name)
        patch[0]["universe"]=2
        path.write_text(json.dumps({"patch":{"fixtures":patch},
                                    "room":RoomEditorModel(self.room).snapshot()}))
        with self.assertRaises(ValueError):
            load_desktop_setup(path)

    def test_desktop_and_virtual_copy_share_device_identity(self):
        from dataclasses import asdict
        from JoLight.setup_model import select_virtual_setup
        from JoLight.patch_editor import EditableSetup
        from JoLight.desktop_session import setup_from_document
        rows=[asdict(p)|{"roles":list(p.roles)} for p in self.patches]
        rows[0]["device_instance_id"]="synthetic-unit-1"
        room=RoomEditorModel(self.room).snapshot()
        doc=EditableSetup({"fixtures":rows},room)
        desktop,_=setup_from_document(doc)
        virtual,_,_,_=select_virtual_setup({"patch":{"fixtures":rows},"room":room})
        self.assertEqual(desktop[0].stable_instance_id,virtual[0].stable_instance_id)
        self.assertEqual(virtual[0].stable_instance_id,"synthetic-unit-1")
        name=doc.duplicate_fixture(rows[0]["name"])
        copy=next(p for p in doc.validated_patches() if p.name==name)
        self.assertIsNone(copy.device_instance_id)
        self.assertNotEqual(copy.stable_instance_id,desktop[0].stable_instance_id)

    def test_engine_stops_stale_live_show_even_without_tk_tick(self):
        from JoLight.engine import LightingEngine
        from JoLight.models import ShowIntent
        engine=LightingEngine(self.patches,self.output,room=self.room,live_audio_timeout_s=.08)
        self.addCleanup(engine.stop)
        engine.enable_output_safely()
        engine.set_intent(AudioFeatures(timestamp=time.monotonic()),ShowIntent(mode="Rock",scene="Rock"))
        engine.activate_show()
        engine.start()
        deadline=time.monotonic()+2.
        while engine.state.output_enabled and time.monotonic()<deadline:
            time.sleep(.01)
        self.assertFalse(engine.state.show_active)
        self.assertFalse(engine.state.output_enabled)
        count=len(self.output.frames)
        time.sleep(.1)
        self.assertEqual(len(self.output.frames),count)

    def test_detached_edits_apply_only_idle_and_roundtrip(self):
        from dataclasses import asdict
        from JoLight.patch_editor import EditableSetup
        from JoLight.desktop_session import write_setup_copy
        s=self.make()
        rows=[asdict(p)|{"roles":list(p.roles)} for p in self.patches]
        doc=EditableSetup({"fixtures":rows},RoomEditorModel(self.room).snapshot())
        doc.delete_fixture(self.patches[1].name)
        with self.assertRaises(PermissionError):
            s.arm(); s.apply_document(doc)
        s.disarm()
        s.apply_document(doc)
        self.assertEqual(len(s.engine.patches),1)
        self.assertFalse(s.engine.state.output_enabled)
        path=self.root/"setup.json"
        write_setup_copy(doc,path)
        with self.assertRaises(FileExistsError):
            write_setup_copy(doc,path)
        patches,room=load_desktop_setup(path)
        self.assertEqual(len(patches),1)
        self.assertEqual(set(room.fixtures),{patches[0].name})

    def test_detached_room_apply_preserves_patch_and_rejects_stale_editor(self):
        from JoLight.patch_editor import EditableSetup
        s=self.make()
        baseline=s.setup_snapshot()
        room=RoomEditorModel(s.engine.room)
        room.resize(9,7,3)
        doc=EditableSetup(baseline["patch"],room.snapshot())
        self.assertEqual(s.setup_snapshot(),baseline)
        s.apply_document(doc,expected_snapshot=baseline)
        changed=s.setup_snapshot()
        self.assertEqual(changed["patch"],baseline["patch"])
        self.assertEqual(changed["room"]["room"]["width"],9)
        stale=EditableSetup(baseline["patch"],baseline["room"])
        stale.delete_fixture(self.patches[0].name)
        with self.assertRaisesRegex(ValueError,"changed"):
            s.apply_document(stale,expected_snapshot=baseline)
        self.assertEqual(s.setup_snapshot(),changed)
        self.assertFalse(s.engine.state.output_enabled)
        self.assertEqual(self.output.frames,[])
        # A fresh baseline enables subsequent edits.
        s.apply_document(EditableSetup(changed["patch"],changed["room"]),expected_snapshot=changed)
        self.assertEqual(s.setup_snapshot(),changed)

    def test_close_releases_source_and_route(self):
        s=self.make(live=True)
        s.start_audio("sc:test")
        self.feed()
        s.arm()
        s.select_mode("Rock")
        s.close()
        self.assertFalse(self.audio.capture_active)
        self.assertFalse(s.engine.state.output_enabled)
        self.assertTrue(self.output.closed)
        s.close()
        with self.assertRaises(RuntimeError):
            s.arm()


if __name__=="__main__":
    unittest.main()
