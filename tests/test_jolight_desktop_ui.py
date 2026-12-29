"""Actual Tk smoke tests; run under a private virtual display in desktop CI."""
import os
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


@unittest.skipUnless(tk is not None and (os.name=="nt" or os.environ.get("DISPLAY")),
                     "desktop display required")
class DesktopTkSmoke(unittest.TestCase):
    def setUp(self):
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



if __name__=="__main__":
    unittest.main()
