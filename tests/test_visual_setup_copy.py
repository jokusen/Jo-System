# SPDX-License-Identifier: EUPL-1.2
from copy import deepcopy
from dataclasses import asdict
import unittest
import subprocess
import sys
import tempfile
import json
from pathlib import Path
from unittest.mock import patch

from JoLight.simulator import example_setup, SCENARIOS
from JoLight.room_editor_model import RoomEditorModel
from JoLight.visual_simulator import VisualTimeline


def setup_copy():
    patch,room=example_setup()
    rows=[asdict(p)|{"roles":list(p.roles)} for p in patch]
    raw=RoomEditorModel(room).snapshot()
    rows[0]["name"]="Custom spot"
    raw["fixtures"][0]["name"]="Custom spot"
    rows.append({"name":"Disabled","profile":"spotone_11","address":101,"enabled":False})
    rows.append({"name":"Manual haze","profile":"hz200_2","address":400})
    return {"patch":{"fixtures":rows},"room":raw}


class VisualSetupCopyTests(unittest.TestCase):
    def test_selected_setup_used_for_chronological_virtual_frames(self):
        raw=setup_copy()
        before=deepcopy(raw)
        timeline=VisualTimeline(SCENARIOS[2].name,setup=raw)
        self.assertEqual(timeline.setup_scope,"local_copy")
        self.assertEqual(timeline.fixture_counts,
                         {"lights":2,"moving":2,"manual_excluded":1,"disabled":1})
        timeline.seek(30)
        frame=timeline.current()
        self.assertEqual({x["name"] for x in frame["fixtures"]},{"Custom spot","Virtual wash"})
        self.assertFalse(frame["hardware_verified"])
        self.assertEqual(raw,before)
        self.assertIn("Custom spot",timeline.trails())
        raw["room"]["fixtures"][0]["name"]="Mutated after opening"
        self.assertEqual({x["name"] for x in timeline.current()["fixtures"]},{"Custom spot","Virtual wash"})

    def test_static_light_without_pose_is_not_silently_omitted(self):
        raw=setup_copy()
        raw["patch"]["fixtures"][0]["profile"]="superfly_5"
        raw["room"]["fixtures"].pop(0)
        with self.assertRaisesRegex(ValueError,"pose"):
            VisualTimeline(SCENARIOS[2].name,setup=raw)

    def test_bound_precomputation_for_large_virtual_setup(self):
        with patch("JoLight.visual_simulator.MAX_TIMELINE_FIXTURE_FRAMES",1):
            with self.assertRaisesRegex(ValueError,"timeline"):
                VisualTimeline(SCENARIOS[2].name,setup=setup_copy())


    def test_standalone_entry_and_explicit_copy_without_audio_packages(self):
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/"setup.json"
            target.write_text(json.dumps(setup_copy()),encoding="utf-8")
            code="""
import sys
sys.modules['numpy']=None
sys.modules['soundfile']=None
# This is an argument/setup CLI regression, not a Tk implementation test.
# The separate desktop CI opens real Tk windows under Xvfb.
from types import SimpleNamespace
sys.modules['tkinter']=SimpleNamespace(TclError=type('TclError',(Exception,),{}))
from unittest.mock import patch
from JoLight import visual_simulator
with patch.object(visual_simulator, 'open_window') as window:
    visual_simulator.main([])
    window.assert_called_once_with(setup=None)
    window.reset_mock()
    visual_simulator.main(['--setup-copy', sys.argv[1]])
    assert window.call_args.kwargs['setup']['patch']['fixtures'][0]['name']=='Custom spot'
"""
            run=subprocess.run([sys.executable,"-B","-c",code,str(target)],capture_output=True,text=True)
            self.assertEqual(run.returncode,0,run.stderr)
