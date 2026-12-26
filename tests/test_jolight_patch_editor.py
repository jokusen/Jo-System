import copy
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock
from JoLight import patch_editor

from JoLight.patch_editor import EditableSetup, write_preview, load_setup

def make(rows=None, poses=None):
    return EditableSetup(
        {"fixtures": rows if rows is not None else [
            {"name": "A", "profile": "superfly_5", "address": 1},
            {"name": "A Kopie", "profile": "superfly_5", "address": 11},
        ]},
        {"fixtures": poses if poses is not None else [
            {"name": "A", "x": 1, "y": 2, "z": 3, "pan_gain": 1.7},
        ], "zones": [{"name": "room"}]})

class PatchEditorTests(unittest.TestCase):
    def test_duplicate_unique_and_pose(self):
        d = make()
        name = d.duplicate_fixture("A")
        self.assertEqual(name, "A Kopie 2")
        self.assertEqual(d.fixtures[-1]["address"], 6)
        self.assertEqual(d.poses[name]["pan_gain"], 1.7)
        self.assertEqual(d.poses[name]["name"], name)
        self.assertEqual(len(d.fixtures), 3)

    def test_missing_pose_remains_missing_and_detached(self):
        d = make()
        name = d.duplicate_fixture("A Kopie")
        self.assertNotIn(name, d.poses)
        copied = d.fixtures
        copied[0]["address"] = 512
        self.assertEqual(d.fixtures[0]["address"], 1)

    def test_failed_duplicate_is_atomic(self):
        d = make([{"name": str(i), "profile": "hz200_2", "address": i}
                  for i in range(1, 512, 2)], [])
        before = d.report()
        with self.assertRaises(ValueError):
            d.duplicate_fixture("1")
        self.assertEqual(d.report(), before)

    def test_delete_keeps_other_and_unmatched_pose(self):
        d = make(poses=[{"name":"A","x":1,"y":1},
                        {"name":"orphan","x":2,"y":2}])
        d.delete_fixture("A")
        self.assertEqual([x["name"] for x in d.fixtures], ["A Kopie"])
        self.assertEqual(d.report()["unmatched_poses"], ["orphan"])
        with self.assertRaises(ValueError):
            d.delete_fixture("not present")

    def test_export_is_new_report_not_configuration(self):
        d = make()
        with tempfile.TemporaryDirectory() as root:
            out = Path(root) / "preview.json"
            write_preview(d, out)
            original = out.read_bytes()
            r = json.loads(original)
            self.assertFalse(r["configuration_written"])
            self.assertFalse(r["physical_setup_verified"])
            self.assertEqual(r["schema"], "jolight-setup-preview/v1")
            with self.assertRaises(FileExistsError):
                write_preview(d, out)
            self.assertEqual(out.read_bytes(), original)

    def test_load_no_input_write_and_invalid_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / "setup.json"
            p.write_text(json.dumps({"patch":{"fixtures":[{"name":"A","profile":"superfly_5","address":1}]},"room":{"fixtures":[]}}))
            before = p.read_bytes()
            d = load_setup(p)
            d.duplicate_fixture("A")
            self.assertEqual(p.read_bytes(), before)
            p.write_text('{"patch":{},"patch":{},"room":{}}')
            with self.assertRaises(ValueError):
                load_setup(p)


    def test_patch_only_gui_edit_does_not_invent_coordinates(self):
        d = make(poses=[])
        controls = {}
        class Var:
            def __init__(self, value=None):
                self.value = value
            def get(self):
                return self.value
            def set(self, value):
                self.value = value
        class Widget:
            def __init__(self, *args, **kw):
                if "command" in kw or "variable" in kw:
                    controls[kw.get("text")] = kw
            def __getattr__(self, name):
                return lambda *args, **kw: None
        tk = SimpleNamespace(Toplevel=Widget, StringVar=Var, IntVar=Var,
                             DoubleVar=Var, BooleanVar=Var)
        ttk = SimpleNamespace(**{name: Widget for name in
            ("Frame", "Label", "Entry", "Combobox", "Spinbox", "Button",
             "Separator", "Checkbutton")})
        editor = SimpleNamespace(doc=d, profile_map={r["key"]: r for r in d.profile_rows()},
                                 refresh_all=Mock())
        msg = Mock()
        with patch.object(patch_editor, "tk", tk), patch.object(patch_editor, "ttk", ttk, create=True), patch.object(patch_editor, "messagebox", msg, create=True):
            patch_editor.PatchEditor._fixture_dialog(editor, 0)
            controls["Übernehmen"]["command"]()
            self.assertIn("A", d.report()["missing_poses"])
            msg.showerror.assert_not_called()
            patch_editor.PatchEditor._fixture_dialog(editor, 0)
            controls["Raumposition festlegen"]["variable"].set(True)
            controls["Übernehmen"]["command"]()
            self.assertNotIn("A", d.report()["missing_poses"])
            msg.showerror.assert_not_called()

if __name__ == "__main__":
    unittest.main()
