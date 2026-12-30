"""Actual Tk smoke tests; run under a private virtual display in desktop CI."""
import os
import gc
import json
from dataclasses import asdict
import time
import wave
import array
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    import tkinter as tk
except ImportError:
    tk=None

from JoLight.desktop_session import DesktopSession
from JoLight.simulator import example_setup
try:
    from JoLight.app_ui import JoLightApp
except ImportError:
    JoLightApp=None


class AppImport(unittest.TestCase):
    def test_application_available(self):
        if tk is None:
            self.skipTest("Tk module unavailable")
        self.assertIsNotNone(JoLightApp,"public original desktop window missing")

    def test_summary_window_creation_does_not_require_renderable_setup(self):
        if tk is None:
            self.skipTest("Tk module unavailable")
        from JoLight.music_lab_ui import MusicLabWindow
        class ReachedTk(Exception):
            pass
        from JoLight.room_editor_model import RoomEditorModel
        patches,room=example_setup()
        rows=[asdict(p)|{"roles":list(p.roles),"enabled":False} for p in patches]
        bad={"patch":{"fixtures":rows},"room":RoomEditorModel(room).snapshot()}
        with patch.object(tk.Toplevel,"__init__",side_effect=ReachedTk):
            with self.assertRaises(ReachedTk):
                MusicLabWindow(None,bad)

    def test_patch_import_entry_parses_without_loading_active_library(self):
        if tk is None:
            self.skipTest("Tk module unavailable")
        from JoLight.patch_editor import PatchEditor
        from JoLight.fixtures import PROFILES
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/"fixture.json"
            source.write_text(json.dumps({"key":"fictional_test","name":"Fictional test","channels":1,
                "enabled":True,"mapping":[{"number":1,"kind":"dimmer","safe_value":7}]}),encoding="utf-8")
            parent=SimpleNamespace(import_window=None)
            before=set(PROFILES)
            with patch("JoLight.patch_editor.ProfileImportWindow",create=True) as window:
                result=PatchEditor.import_profile(parent,source)
                self.assertIs(result,window.return_value)
                profile=window.call_args.args[1][0].as_json()
                self.assertEqual(profile["mapping"][0]["unverified_default"],7)
                self.assertFalse(profile["enabled"])
                self.assertFalse(profile["hardware_verified"])
            self.assertEqual(before,set(PROFILES))


@unittest.skipUnless(tk is not None and (os.name=="nt" or os.environ.get("DISPLAY")),
                     "desktop display required")
class DesktopTkSmoke(unittest.TestCase):
    def setUp(self):
        # Prior tests have closed the engine and destroyed their Tk root.
        # Collect Tk variable/closure cycles here on the UI thread, not
        # during the next session's background rendering thread.
        gc.collect()
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patches,room=example_setup()
        self.session=DesktopSession(Path(self.tmp.name),patches,room)
        self.addCleanup(self.session.close)
        with patch("JoLight.artnet.socket.socket",side_effect=AssertionError("network")), \
             patch("JoLight.audio.AudioAnalyzer.available_loopbacks",side_effect=AssertionError("auto discovery")):
            self.app=JoLightApp(self.session)
            self.app.update_idletasks()
            self.app.update()
        self.addCleanup(self.app.on_close)

    def test_widgets_show_patch_and_idle_status(self):
        self.assertEqual(len(self.app.tree.get_children()),2)
        self.assertEqual(self.app.mode_var.get(),"Aus")
        self.assertFalse(self.session.engine.state.output_enabled)
        self.assertFalse(self.session.audio.capture_active)
        self.assertTrue(self.app.blackout_btn.winfo_ismapped())
        self.assertIn("VORSCHAU",self.app.output_badge.cget("text"))

    def test_demo_show_blackout_and_close(self):
        self.app.toggle_demo()
        self.app.output_var.set(True)
        self.app._output_changed()
        self.app.mode_var.set("Rock")
        self.app._mode_changed()
        self.app._ui_tick()
        self.assertTrue(self.session.engine.state.show_active)
        self.app.toggle_blackout()
        self.assertTrue(self.session.engine.state.blackout)
        self.assertFalse(self.session.engine.state.show_active)
        self.app.toggle_blackout()
        self.assertEqual(self.app.mode_var.get(),"Aus")
        self.assertFalse(self.session.engine.state.show_active)
        self.app.on_close()
        self.assertFalse(self.session.engine.state.output_enabled)

    def test_patch_editor_is_detached_and_has_parent(self):
        before=self.session.engine.patch_fingerprint()
        with patch("JoLight.app_ui.messagebox.showerror") as error:
            window=self.app.open_patch_editor()
            error.assert_not_called()
        self.assertIsNotNone(window)
        self.assertEqual(window.master,self.app)
        self.assertEqual(self.session.engine.patch_fingerprint(),before)
        window.destroy()

    def test_room_editor_and_virtual_window_owned_by_main_tk(self):
        room=self.app.open_room_editor()
        self.assertIsNotNone(room)
        self.assertEqual(room.master,self.app)
        room.destroy()
        venue=self.app.open_virtual_venue()
        self.assertIsNotNone(venue)
        self.assertEqual(venue.master,self.app)
        self.app.update_idletasks()
        venue.destroy()
        self.app.update()

    def _button(self,window,label):
        from tkinter import ttk
        def descend(widget):
            yield widget
            for child in widget.winfo_children():
                yield from descend(child)
        return next(w for w in descend(window) if isinstance(w,ttk.Button) and w.cget("text")==label)

    def test_room_editor_applies_geometry_to_current_session_and_refuses_stale_patch(self):
        patch_window=self.app.open_patch_editor()
        room=self.app.open_room_editor()
        self.assertIsNotNone(room)
        before=self.session.setup_snapshot()
        room.room_model.resize(9,7,3)
        self.assertEqual(self.session.setup_snapshot(),before)
        self._button(room,"In diese Sitzung übernehmen").invoke()
        changed=self.session.setup_snapshot()
        self.assertEqual(changed["patch"],before["patch"])
        self.assertEqual(changed["room"]["room"]["width"],9)
        with patch("JoLight.app_ui.messagebox.showerror") as warning:
            self._button(patch_window,"In diese Sitzung übernehmen").invoke()
            warning.assert_called_once()
        self.assertEqual(self.session.setup_snapshot(),changed)
        # Repeated changes from the same room editor can be accepted.
        room.room_model.resize(10,7,3)
        self._button(room,"In diese Sitzung übernehmen").invoke()
        self.assertEqual(self.session.engine.room.width,10)
        room.room_model.resize(11,7,3)
        dest=Path(self.tmp.name)/"room-and-patch.json"
        with patch("tkinter.filedialog.asksaveasfilename",return_value=str(dest)):
            self._button(room,"Setup-Kopie exportieren").invoke()
        from JoLight.desktop_session import load_desktop_setup
        copy_patch,copy_room=load_desktop_setup(dest)
        self.assertEqual(copy_room.width,11)
        self.assertEqual([p.name for p in copy_patch],[p.name for p in self.session.engine.patches])
        self.assertEqual(self.session.engine.room.width,10)
        lab=self.app.open_music_lab()
        self.assertEqual(lab._setup["room"]["room"]["width"],10)
        lab.close()
        self.assertFalse(self.session.engine.state.output_enabled)
        room.destroy()
        patch_window.destroy()

    def test_profile_import_previews_modes_without_registering_or_overwriting(self):
        from JoLight.fixtures import PROFILES
        from JoLight.generic_profiles import load_generic_profiles
        before=set(PROFILES)
        src=Path(self.tmp.name)/"fixture.qxf"
        src.write_text("""<FixtureDefinition><Manufacturer>Example</Manufacturer>
        <Model>Fictional</Model><Channel Name="Dimmer" Preset="IntensityDimmer">
        <Group>Intensity</Group><Capability Min="0" Max="255">Dimmer</Capability></Channel>
        <Mode Name="One"><Channel Number="0">Dimmer</Channel></Mode>
        <Mode Name="Two"><Channel Number="0">Dimmer</Channel></Mode></FixtureDefinition>""",encoding="utf-8")
        editor=self.app.open_patch_editor()
        with patch("JoLight.patch_editor.filedialog.askopenfilename",return_value=str(src)):
            self._button(editor,"Profil importieren (Vorschau)").invoke()
        win=editor.import_window
        self.assertEqual(len(win.profiles),2)
        win.mode_box.current(1)
        win.mode_box.event_generate("<<ComboboxSelected>>")
        self.app.update()
        self.assertIn("Two",win.preview.get("1.0","end"))
        dest=Path(self.tmp.name)/"review";dest.mkdir()
        with patch("JoLight.patch_editor.filedialog.askdirectory",return_value=str(dest)):
            win.export_button.invoke()
        files=list(dest.glob("*.json"))
        self.assertEqual(len(files),1)
        row=json.loads(files[0].read_text())
        self.assertEqual(row["mode"],"Two")
        self.assertFalse(row["enabled"])
        self.assertFalse(row["hardware_verified"])
        self.assertEqual(set(PROFILES),before)
        self.assertEqual(load_generic_profiles(str(dest)),{})
        original=files[0].read_bytes()
        with patch("JoLight.patch_editor.filedialog.askdirectory",return_value=str(dest)), \
             patch("JoLight.patch_editor.messagebox.showerror") as warning:
            win.export_button.invoke()
            warning.assert_called_once()
        self.assertEqual(files[0].read_bytes(),original)
        report=dest/"all-modes.html"
        with patch("JoLight.patch_editor.filedialog.asksaveasfilename",return_value=str(report)):
            self._button(win,"Alle Modi als HTML-Bericht").invoke()
        self.assertIn("One",report.read_text())
        self.assertIn("Two",report.read_text())
        self.assertEqual(set(PROFILES),before)
        self.assertFalse(self.session.engine.state.output_enabled)
        editor.destroy()

    def _custom_setup(self):
        from JoLight.patch_editor import EditableSetup
        from JoLight.room_editor_model import RoomEditorModel
        rows=[asdict(p)|{"roles":list(p.roles)} for p in self.app.patches]
        room=RoomEditorModel(self.app.room).snapshot()
        rows[0]["name"]="User spot"
        room["fixtures"][0]["name"]="User spot"
        self.assertTrue(self.app.reload_setup(EditableSetup({"fixtures":rows},room)))

    def test_virtual_venue_uses_current_detached_session_and_rebuild(self):
        self._custom_setup()
        before=self.session.engine.patch_fingerprint()
        win=self.app.open_virtual_venue()
        self.assertIsNotNone(win)
        self.assertEqual(win.timeline.setup_scope,"local_copy")
        self.assertIn("User spot",{f["name"] for f in win.timeline.current()["fixtures"]})
        from tkinter import ttk
        from JoLight.simulator import SCENARIOS
        def descend(widget):
            yield widget
            for child in widget.winfo_children():
                yield from descend(child)
        scenario=next(w for w in descend(win) if isinstance(w,ttk.Combobox)
                      and SCENARIOS[0].name in w.cget("values"))
        scenario.current(0)
        scenario.event_generate("<<ComboboxSelected>>")
        self.app.update()
        self.assertEqual(win.timeline.scenario.name,SCENARIOS[0].name)
        self.assertIn("User spot",{f["name"] for f in win.timeline.current()["fixtures"]})
        self.assertEqual(self.session.engine.patch_fingerprint(),before)
        self.assertFalse(self.session.engine.state.output_enabled)
        win.destroy()

    def _pulse_corpus(self):
        base=Path(self.tmp.name)/"training_music"
        audio=base/"audio"
        audio.mkdir(parents=True,exist_ok=True)
        wav=audio/"pulse.wav"
        with wave.open(str(wav),"wb") as w:
            w.setparams((1,2,16000,0,"NONE","not compressed"))
            # Non-musical alternating test amplitude, not a recording.
            samples=array.array("h",(5000 if (n//37)%2 else -5000 for n in range(48001)))
            if __import__("sys").byteorder!="little":samples.byteswap()
            w.writeframes(samples.tobytes())
        (base/"manifest.json").write_text(json.dumps({"tracks":[dict(
            id="pulse",title="Private title",artist="Private artist",
            filename="pulse.wav",source_url="https://example.invalid",expected_mode="Rock",
            use_for_training=False)]}),encoding="utf-8")
        return wav

    def _wait_music(self,win):
        deadline=time.monotonic()+15
        while win._process is not None and time.monotonic()<deadline:
            self.app.update()
            time.sleep(.015)
        self.app.update()
        self.assertIsNone(win._process,"offline child did not finish")
        self.assertIsNotNone(win.report,win.status_var.get())

    def test_music_lab_actual_child_and_corpus_use_session_snapshot(self):
        self._custom_setup()
        before=self.session.engine.patch_fingerprint()
        wav=self._pulse_corpus()
        win=self.app.open_music_lab()
        self.assertIsNotNone(win)
        win.mode_var.set("Rock")
        with patch("JoLight.music_lab_ui.filedialog.askopenfilename",return_value=str(wav)):
            win.audio_button.invoke()
        self._wait_music(win)
        self.assertEqual(win.report["status"],"analyzed")
        self.assertEqual(win.report["setup_scope"],"local_copy")
        self.assertEqual(win.report["fixture_counts"]["lights"],2)
        self.assertFalse(win.report["output_enabled"])
        output=Path(self.tmp.name)/"saved-report.json"
        self.assertTrue(win.save_result(output))
        self.assertEqual(json.loads(output.read_text())["status"],"analyzed")
        # Never overwrite an earlier user report.
        original=output.read_bytes()
        self.assertFalse(win.save_result(output))
        self.assertEqual(output.read_bytes(),original)
        with patch("JoLight.music_lab_ui.filedialog.askdirectory",return_value=self.tmp.name):
            win.corpus_button.invoke()
        self._wait_music(win)
        self.assertEqual(win.report["setup_scope"],"local_copy")
        self.assertEqual((win.report["listed"],win.report["scored"]),(1,1))
        self.assertNotIn("Private title",win.result_view.get("1.0","end"))
        self.assertEqual(self.session.engine.patch_fingerprint(),before)
        self.assertFalse(self.session.engine.state.output_enabled)
        self.assertTrue(win.close())

    def test_music_lab_cancel_owns_only_child_and_removes_temp(self):
        wav=self._pulse_corpus()
        win=self.app.open_music_lab()
        self.assertTrue(win.start_analysis("audio",wav))
        child=win._process
        folder=Path(win._temp.name)
        self.assertTrue(win.cancel())
        self.assertIsNotNone(child.poll())
        self.assertFalse(folder.exists())
        self.assertFalse(self.session.engine.state.output_enabled)
        self.assertTrue(win.close())

    def test_summary_works_with_disabled_lights_and_audio_rejected(self):
        from JoLight.patch_editor import EditableSetup
        from JoLight.room_editor_model import RoomEditorModel
        rows=[asdict(p)|{"roles":list(p.roles),"enabled":False} for p in self.app.patches]
        self.assertTrue(self.app.reload_setup(EditableSetup({"fixtures":rows},RoomEditorModel(self.app.room).snapshot())))
        wav=self._pulse_corpus()
        with patch("JoLight.app_ui.messagebox.showerror") as warning:
            win=self.app.open_music_lab()
            warning.assert_not_called()
        self.assertIsNotNone(win)
        self.assertFalse(win.start_analysis("audio",wav))
        self.assertIsNone(win._process)
        self.assertIn("Aufbau",win.status_var.get())
        p=Path(self.tmp.name)/"summary.json"
        p.write_text(json.dumps({"tracks":[],"training_only":False}),encoding="utf-8")
        with patch("JoLight.music_lab_ui.filedialog.askopenfilename",return_value=str(p)):
            win.summary_button.invoke()
        self.assertFalse(win.report["complete"])
        self.assertTrue(win.close())

    def test_music_lab_summary_action_is_retained(self):
        p=Path(self.tmp.name)/"summary.json"
        p.write_text(json.dumps({"tracks":[],"training_only":False}),encoding="utf-8")
        win=self.app.open_music_lab()
        with patch("JoLight.music_lab_ui.filedialog.askopenfilename",return_value=str(p)):
            win.summary_button.invoke()
        self.assertFalse(win.report["complete"])
        self.assertIn("Zusammenfassung",win.status_var.get())
        self.assertTrue(win.close())




if __name__=="__main__":
    unittest.main()
