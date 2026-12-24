from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from JoLight.brain import LightingBrain
from JoLight.fixtures import FixturePatch, PROFILES
from JoLight.generic_profiles import GenericChannel, GenericFixtureProfile
from JoLight.models import AudioFeatures, ShowIntent
from JoLight.recipes import Recipe, RecipeLibrary
from JoLight.scenes import SceneEngine


class CoreReviewTests(unittest.TestCase):
    def test_generic_static_position_and_explicit_targets(self):
        profile = GenericFixtureProfile("virtual", "Virtual moving fixture", 4, ["position.pan","position.tilt"],
            [GenericChannel(1,"pan"), GenericChannel(2,"pan_fine"), GenericChannel(3,"tilt"), GenericChannel(4,"tilt_fine")])
        patch = FixturePatch("Virtual", "virtual", 1, roles=("arbeitslicht",))
        intent = SceneEngine().resolve(ShowIntent(scene="Arbeitslicht"), patch.roles)
        values = profile.render(intent,0,0,patch)
        self.assertEqual(values, profile.render(intent,1,1.57,patch))
        self.assertEqual(values, [128,0,128,0])
        target = replace(intent,target_pan=.25,target_tilt=.75)
        actual = profile.render(target,1,1.57,patch)
        self.assertEqual(actual[0]*256+actual[1],round(.25*65535))
        self.assertEqual(actual[2]*256+actual[3],round(.75*65535))

    def test_crown_fx_master_intensity_controls_uv_and_ring(self):
        profile = PROFILES["crownfx_22"]
        patch = FixturePatch("Virtual crown","crownfx_22", 1)
        full = profile.render(ShowIntent(intensity=1,accent=1,strobe=0),0,0,patch)
        half = profile.render(ShowIntent(intensity=.5,accent=1,strobe=0),0,0,patch)
        self.assertEqual([full[i] for i in (3,8,13)], [46]*3)
        self.assertEqual([half[i] for i in (3,8,13)], [23]*3)
        self.assertEqual(full[19], 15)
        self.assertEqual(profile.render(ShowIntent(intensity=0,accent=1,strobe=.3),0,0,patch), [0]*22)

    def test_generic_uv_respects_intensity_without_double_master_scaling(self):
        patch=FixturePatch("Virtual","virtual",1)
        uv_only=GenericFixtureProfile("virtual","UV",1,[],[GenericChannel(1,"uv")])
        master_uv=GenericFixtureProfile("virtual","Master UV",2,[],[GenericChannel(1,"dimmer"),GenericChannel(2,"uv")])
        full=ShowIntent(intensity=1,accent=1)
        half=replace(full,intensity=.5)
        self.assertEqual(uv_only.render(full,0,0,patch),[36])
        self.assertEqual(uv_only.render(half,0,0,patch),[18])
        self.assertEqual(uv_only.render(replace(full,intensity=0),0,0,patch),[0])
        self.assertEqual(master_uv.render(half,0,0,patch),[128,36])

    def test_recipe_role_iterator_consistent_with_list(self):
        fallback=Recipe("base","Party",("*",),("*",))
        specific=Recipe("specific","Party",("chorus",),("wash",))
        library=RecipeLibrary({}, {}, [fallback,specific])
        self.assertIs(library.select("Party","chorus",["wash"]),specific)
        self.assertIs(library.select("Party","chorus",iter(["wash"])),specific)

    def test_empty_recipe_filters_are_general_fallbacks(self):
        fallback=Recipe("base","Party",(),(),priority=100)
        specific=Recipe("specific","Party",("chorus",),("wash",))
        library=RecipeLibrary({}, {}, [fallback,specific])
        self.assertIs(library.select("Party","chorus",["wash"]),specific)
        self.assertIs(library.select("Party","verse",["wash"]),fallback)

    def test_relative_preference_file_survives_reload(self):
        old=os.getcwd()
        with TemporaryDirectory() as temp:
            try:
                os.chdir(temp)
                brain=LightingBrain("prefs.json")
                brain.set_mode("Party")
                amount=brain.feedback(False)
                self.assertTrue(Path("prefs.json").is_file())
                self.assertEqual(LightingBrain("prefs.json").learner.activity_scale["Party"],amount)
            finally:
                os.chdir(old)

    def test_first_drop_beat_consumes_pending_entry(self):
        with TemporaryDirectory() as temp:
            brain=LightingBrain(str(Path(temp)/"prefs.json"))
            for mode in ("Party","Rock"):
                brain.on_track_changed(0)
                brain.set_mode(mode)
                brain.update(AudioFeatures(energy=.2,section="break",beat=True),0)
                pending=brain.update(AudioFeatures(energy=.9,high=.8,section="drop"),.4)
                beat=brain.update(AudioFeatures(energy=.9,high=.8,section="drop",beat=True),.5)
                following=brain.update(AudioFeatures(energy=.9,high=.8,section="drop",beat=True),1)
                self.assertEqual(pending.strobe,0)
                self.assertGreater(beat.strobe,0)
                self.assertEqual(following.strobe,0)

    def test_worklight_drop_never_produces_music_accent(self):
        with TemporaryDirectory() as temp:
            brain=LightingBrain(str(Path(temp)/"prefs.json"))
            brain.set_mode("Arbeitslicht")
            for beat in (True,False):
                intent=brain.update(AudioFeatures(energy=.95,section="drop",beat=beat),1 if beat else 1.1)
                self.assertEqual(intent.accent,0)
                self.assertEqual(intent.position,"static")
                resolved=SceneEngine().resolve(intent,["effektlicht"])
                self.assertEqual(resolved.accent,0)
                self.assertEqual(resolved.position,"static")
