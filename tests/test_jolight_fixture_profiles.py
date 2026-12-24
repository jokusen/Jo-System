import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoLight.fixtures import FixturePatch, PROFILES, load_patch, validate_patch
from JoLight.models import ShowIntent
from JoLight.generic_profiles import GenericChannel, GenericFixtureProfile, load_generic_profiles


class FixtureProfileTests(unittest.TestCase):
    def test_existing_profile_lengths_and_value_ranges(self):
        intent = ShowIntent(primary=(200, 30, 80), secondary=(40, 100, 220),
                            intensity=.8, movement=.7, movement_speed=.3,
                            strobe=0, haze=0)
        expected = {"spotone_11": 11, "washq_14": 14, "crownfx_22": 22,
                    "superfly_5": 5, "hz200_2": 2}
        for key, count in expected.items():
            with self.subTest(key=key):
                profile = PROFILES[key]
                values = profile.render(intent, 1, 2, FixturePatch("Virtual", key, 31))
                self.assertEqual(len(values), count)
                self.assertTrue(all(type(v) is int and 0 <= v <= 255 for v in values))
        self.assertEqual(PROFILES["hz200_2"].render(intent, 1, 2, FixturePatch("Virtual", "hz200_2", 31)), [0, 0])

    def test_spot_16bit_position_and_command_channels(self):
        profile = PROFILES["spotone_11"]
        patch = FixturePatch("Virtual", "spotone_11", 31)
        intent = ShowIntent(target_pan=.25, target_tilt=.75, strobe=0)
        values = profile.render(intent, 0, 0, patch)
        self.assertEqual(values[0] * 256 + values[1], round(.25 * 65535))
        self.assertEqual(values[2] * 256 + values[3], round(.75 * 65535))
        self.assertEqual(values[-2:], [0, 0])
        inverted = profile.render(intent, 0, 0, FixturePatch("Virtual", "spotone_11", 31, invert_pan=True))
        self.assertEqual(inverted[0] * 256 + inverted[1], round(.75 * 65535))

    def test_generic_master_dimmer_does_not_double_scale_rgb(self):
        profile = GenericFixtureProfile("example", "Virtual RGB", 4, ["dimmer"],
            [GenericChannel(1, "dimmer"), GenericChannel(2, "red"),
             GenericChannel(3, "green"), GenericChannel(4, "blue")])
        patch = FixturePatch("Virtual", "example", 11)
        intent = ShowIntent(primary=(100, 50, 200), intensity=.5)
        self.assertEqual(profile.render(intent, 0, 0, patch), [128, 100, 50, 200])

    def test_address_overlap_and_out_of_range(self):
        first = FixturePatch("First", "spotone_11", 101)
        with self.assertRaises(ValueError):
            validate_patch([first, FixturePatch("Overlap", "washq_14", 111)])
        with self.assertRaises(ValueError):
            validate_patch([FixturePatch("Overflow", "washq_14", 510)])
        validate_patch([first, FixturePatch("Adjacent", "washq_14", 112)])

    def test_reference_generic_profile_is_disabled_by_default(self):
        ref = Path(__file__).resolve().parents[1] / "JoLight/examples/fixture_reference"
        self.assertEqual(load_generic_profiles(str(ref)), {})
        with tempfile.TemporaryDirectory() as d:
            raw = json.loads((ref / "EXAMPLE_generic_rgbw_par.json").read_text())
            raw["enabled"] = True
            path = Path(d) / "p.json"
            path.write_text(json.dumps(raw))
            profile = load_generic_profiles(d)["my_rgbw_par_5ch"]
            self.assertEqual(profile.channels, 5)
            self.assertEqual(len(profile.mapping), 5)

    def test_load_synthetic_patch(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "patch.json"
            raw = {"fixtures": [{"name": "Virtual", "profile": "spotone_11",
                                   "address": 101, "roles": ["partylicht"]}]}
            p.write_text(json.dumps(raw))
            fixtures = load_patch(str(p))
            self.assertEqual(len(fixtures), 1)
            self.assertEqual(fixtures[0].address, 101)
            self.assertEqual(fixtures[0].roles, ("partylicht",))
            self.assertEqual(json.loads(p.read_text()), raw)

    def test_public_cli_semantic_to_channel_values(self):
        result = subprocess.run([sys.executable, "-B", "-m", "JoLight.fixture_demo"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual(len(rows), 20)
        self.assertEqual(rows[0]["scene"], "Dinner")
        self.assertEqual(rows[-1]["scene"], "Party")
        for row in rows:
            self.assertEqual(len(row["virtual_spot_values"]), 11)
            self.assertEqual(len(row["virtual_table_values"]), 5)
            self.assertEqual(row["virtual_spot_values"][6], 0)
            self.assertEqual(row["virtual_spot_values"][-2:], [0, 0])
        self.assertNotEqual(rows[0]["virtual_spot_values"], rows[-1]["virtual_spot_values"])
        self.assertEqual(rows[-1]["virtual_table_values"][0], 64)
