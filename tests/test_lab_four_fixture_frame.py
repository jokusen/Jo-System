"""Simulation-only safety cases for the synthetic four-fixture DMX patch."""
from __future__ import annotations

from dataclasses import replace
import pickle
import random
import threading
import unittest
from unittest.mock import patch

from JoLight.fixtures import FixturePatch, PROFILES
from JoLight.lab_four_fixture_frame import (
    FourFixtureFrameCompiler, FourFixtureFrameDenied, SimulatedRigReference
)
from JoLight.outputs import NullOutput


def rig():
    return [
        FixturePatch("example-spot", "spotone_11", 1),
        FixturePatch("example-wash", "washq_14", 12),
        FixturePatch("example-crown", "crownfx_22", 100),
        FixturePatch("example-effect", "superfly_5", 150),
        FixturePatch("example-hazer", "hz200_2", 200),
    ]


def reference(origin="last_physically_transmitted", generation=17, accepted=True):
    # Fabricated reference FOR TESTS only. This NEVER attests actual hardware.
    v = bytearray(512)
    v[0:4] = bytes((99, 11, 120, 7))
    v[8] = 255
    v[11:16] = bytes((128, 21, 127, 22, 200))
    # Include unsafe old emissions: compiler must discard them.
    v[16] = 200
    v[99] = 180
    v[149] = 100
    v[199] = 90
    return SimulatedRigReference(bytes(v), origin, generation, accepted)


def intent(ref=None, dimmer=25, color=4):
    ref = ref or reference()
    v = bytearray(512)
    v[:4] = ref.frame[:4]
    v[4] = color
    v[7] = dimmer
    v[8] = 255
    return bytes(v)


def compiled(**kw):
    compiler = FourFixtureFrameCompiler(rig())
    ref = reference()
    return compiler.compile(intent(ref), ref, generation=17, output_armed=True,
                            fixture_research_owner=True, **kw)


_UNSET = object()


class FourFixtureCompilerTests(unittest.TestCase):
    def setUp(self):
        self.compiler = FourFixtureFrameCompiler(rig())
        self.ref = reference()
        self.intent = intent(self.ref)

    def compile(self, proposal=_UNSET, evidence=_UNSET, **kw):
        params = dict(generation=17, output_armed=True, fixture_research_owner=True)
        params.update(kw)
        return self.compiler.compile(
            self.intent if proposal is _UNSET else proposal,
            self.ref if evidence is _UNSET else evidence, **params
        )

    def denies(self, why, **kwargs):
        with self.assertRaisesRegex(FourFixtureFrameDenied, why):
            self.compile(**kwargs)

    def test_valid_full_universe_preserves_both_moving_heads_darkens_other_fixtures(self):
        result = self.compile()
        self.assertEqual(len(result), 512)
        self.assertEqual(result[:11], self.intent[:11])
        self.assertEqual(result[11:16], self.ref.frame[11:16])
        self.assertEqual(result[16:], bytes(496))
        self.assertEqual(result[7], 25)
        self.assertFalse(self.compiler.real_hardware_ready)

    def test_dark_preserves_both_moving_heads_and_no_emitters(self):
        result = self.compiler.simulated_dark(self.ref, generation=17)
        self.assertEqual(result[:4], self.ref.frame[:4])
        self.assertEqual(result[7], 0)
        self.assertEqual(result[8], 255)
        self.assertEqual(result[11:16], self.ref.frame[11:16])
        self.assertEqual(result[16:], bytes(496))

    def test_no_reference_fails_closed(self):
        with self.assertRaisesRegex(FourFixtureFrameDenied, "POSITION_REFERENCE_REQUIRED"):
            self.compiler.compile(self.intent, None, generation=17,
                                  output_armed=True, fixture_research_owner=True)

    def test_no_evidence_even_for_dark_fails_closed(self):
        with self.assertRaisesRegex(FourFixtureFrameDenied, "POSITION_REFERENCE_REQUIRED"):
            self.compiler.simulated_dark(None, generation=17)

    def test_origin_epoch_operator_attestation_mismatch_rejected(self):
        for bad in (
            replace(self.ref, origin="unknown"),
            replace(self.ref, origin=[]),
            replace(self.ref, generation=18),
            replace(self.ref, operator_accepted=False),
            replace(self.ref, operator_accepted=1),
            replace(self.ref, generation=True),
            replace(self.ref, frame=bytes(511)),
            replace(self.ref, frame=bytearray(512)),
        ):
            with self.subTest(bad=str(bad)[:70]):
                with self.assertRaisesRegex(FourFixtureFrameDenied, "POSITION_REFERENCE_UNVERIFIED"):
                    self.compile(evidence=bad)

    def test_accepted_neutral_origin_is_only_simulation_data(self):
        ref = replace(self.ref, origin="locally_accepted_neutral")
        self.assertEqual(self.compile(evidence=ref)[11:16], ref.frame[11:16])
        self.assertFalse(self.compiler.real_hardware_ready)

    def test_start_not_armed_and_wrong_owner_do_not_make_any_frame(self):
        self.denies("OUTPUT_NOT_AUTHORIZED", output_armed=False)
        self.denies("OUTPUT_NOT_AUTHORIZED", fixture_research_owner=False)

    def test_blackout_explicit_flag_does_not_construct_a_frame(self):
        self.denies("BLACKOUT_LATCHED", blackout=True)

    def test_blackout_is_irreversible_even_if_caller_clears_flag(self):
        self.assertFalse(self.compiler.blackout_latched)
        self.compiler.assert_blackout()
        self.assertTrue(self.compiler.blackout_latched)
        self.denies("BLACKOUT_LATCHED", blackout=False)
        self.denies("BLACKOUT_LATCHED", blackout=False)
        self.assertTrue(self.compiler.blackout_latched)

    def test_blackout_flag_latches_for_subsequent_call(self):
        self.denies("BLACKOUT_LATCHED", blackout=True)
        self.denies("BLACKOUT_LATCHED", blackout=False)

    def test_authorization_markers_require_exact_true(self):
        # Explicitly reproduces the Codex P2 finding: non-empty "false" is truthy.
        for value in ("false", "true", "0", 1, 0, [], {}, None):
            for marker in ("output_armed", "fixture_research_owner"):
                with self.subTest(value=value, marker=marker):
                    self.denies("OUTPUT_NOT_AUTHORIZED", **{marker: value})

    def test_non_boolean_blackout_flag_latches_safe(self):
        self.denies("BLACKOUT_LATCHED", blackout="false")
        self.assertTrue(self.compiler.blackout_latched)
        self.denies("BLACKOUT_LATCHED")

    def test_reentrant_blackout_during_position_reference_never_returns_frame(self):
        original = self.compiler._positions
        def injected(*args):
            self.compiler.assert_blackout()
            return original(*args)
        with patch.object(self.compiler, "_positions", side_effect=injected):
            self.denies("BLACKOUT_LATCHED")
        self.assertTrue(self.compiler.blackout_latched)
        self.denies("BLACKOUT_LATCHED")

    def test_reentrant_blackout_prevents_dark_preview_after_latching(self):
        original = self.compiler._positions
        def injected(*args):
            self.compiler.assert_blackout()
            return original(*args)
        with patch.object(self.compiler, "_positions", side_effect=injected):
            with self.assertRaisesRegex(FourFixtureFrameDenied, "BLACKOUT_LATCHED"):
                self.compiler.simulated_dark(self.ref, generation=17)

    def test_concurrent_blackout_serializes_with_frame_compilation(self):
        entered = threading.Event()
        release = threading.Event()
        blackout_done = threading.Event()
        errors = []
        returned = []
        original = self.compiler._positions
        def controlled_positions(*args):
            entered.set()
            if not release.wait(3):
                raise TimeoutError("test synchronization failure")
            return original(*args)
        def render():
            try:
                returned.append(self.compile())
            except Exception as ex:
                errors.append(ex)
        def blackout():
            self.compiler.assert_blackout()
            blackout_done.set()
        with patch.object(self.compiler, "_positions", side_effect=controlled_positions):
            sender = threading.Thread(target=render)
            stopper = threading.Thread(target=blackout)
            sender.start()
            try:
                self.assertTrue(entered.wait(3))
                stopper.start()
                # BLACKOUT cannot be acknowledged while compile holds the lock.
                self.assertFalse(blackout_done.wait(0.05))
            finally:
                release.set()
                sender.join(3)
                if stopper.ident is not None:
                    stopper.join(3)
        self.assertFalse(sender.is_alive())
        self.assertFalse(stopper.is_alive())
        self.assertFalse(errors)
        self.assertEqual(len(returned), 1)
        self.assertTrue(blackout_done.is_set())
        self.denies("BLACKOUT_LATCHED")

    def test_profile_registry_shadowed_before_compiler_creation_denied(self):
        existing = rig()
        class Spoof:
            channels = 11
        with patch.dict(PROFILES, {"spotone_11": Spoof()}):
            with self.assertRaisesRegex(FourFixtureFrameDenied, "CANONICAL_PROFILE_REQUIRED"):
                FourFixtureFrameCompiler(existing)

    def test_profile_registry_changed_after_initialization_denied(self):
        class Spoof:
            channels = 14
        with patch.dict(PROFILES, {"washq_14": Spoof()}):
            self.denies("CANONICAL_PROFILE_REQUIRED")
            with self.assertRaisesRegex(FourFixtureFrameDenied, "CANONICAL_PROFILE_REQUIRED"):
                self.compiler.simulated_dark(self.ref, generation=17)

    def test_profile_registry_subclass_shadowing_rejected(self):
        class Spoof(type(PROFILES["spotone_11"])):
            pass
        with patch.dict(PROFILES, {"spotone_11": Spoof()}):
            self.denies("CANONICAL_PROFILE_REQUIRED")

    def test_stale_generation_and_malformed_generations_fail(self):
        for epoch in (18, -1, None, True):
            with self.subTest(epoch=epoch):
                self.denies("POSITION_REFERENCE_UNVERIFIED", generation=epoch)

    def test_reject_non_spotone_ranges_for_every_fixture(self):
        for channel in (12, 14, 16, 17, 25, 26, 47, 48, 52, 53, 54, 512):
            with self.subTest(channel=channel):
                v = bytearray(self.intent)
                v[channel - 1] = 1
                self.denies("FOREIGN_FIXTURE_INTENT_FORBIDDEN", proposal=bytes(v))

    def test_spotone_pan_tilt_fine_and_coarse_must_remain_held(self):
        for channel in range(1, 5):
            with self.subTest(channel=channel):
                v = bytearray(self.intent)
                v[channel - 1] ^= 1
                self.denies("SPOTONE_POSITION_CHANGE_FORBIDDEN", proposal=bytes(v))

    def test_known_color_and_dimmer_up_to_ten_percent_only(self):
        for color in (0, 4, 14, 24, 34, 44, 54, 64, 74):
            for dimmer in (0, 10, 20, 25):
                candidate = intent(self.ref, color=color, dimmer=dimmer)
                self.assertEqual(self.compile(proposal=candidate)[7], dimmer)
        for color in (1, 5, 75, 255):
            self.denies("UNKNOWN_SPOTONE_COLOR", proposal=intent(self.ref, color=color))
        self.denies("DIMMER_ABOVE_TEN_PERCENT", proposal=intent(self.ref, dimmer=26))

    def test_gobo_strobe_auto_reset_speed_are_rejected(self):
        cases = ((6, 1, "GOBO_STROBE_FORBIDDEN"),
                 (7, 1, "GOBO_STROBE_FORBIDDEN"),
                 (9, 0, "SPOTONE_SPEED_CHANGE_FORBIDDEN"),
                 (10, 1, "AUTO_SOUND_RESET_FORBIDDEN"),
                 (11, 1, "AUTO_SOUND_RESET_FORBIDDEN"))
        for ch, value, msg in cases:
            v = bytearray(self.intent)
            v[ch - 1] = value
            with self.subTest(ch=ch):
                self.denies(msg, proposal=bytes(v))

    def test_frame_size_and_type_strict(self):
        for wrong in (bytes(11), bytes(511), bytes(513), bytearray(512), None):
            with self.subTest(wrong=type(wrong).__name__):
                self.denies("FRAME_LENGTH_INVALID", proposal=wrong)

    def test_wrong_fixture_patch_number_overlap_and_universe_rejected(self):
        good = rig()
        modifications = [
            good[:1] + [replace(good[1], enabled=False)] + good[2:],
            good[:1] + [replace(good[1], address=11)] + good[2:],
            good[:1] + [replace(good[1], universe=2)] + good[2:],
            good[:4],
            good + [replace(good[-1], address=55)],
        ]
        for changed in modifications:
            with self.subTest(changed=[(p.profile,p.address) for p in changed]):
                with self.assertRaises(FourFixtureFrameDenied):
                    FourFixtureFrameCompiler(changed)

    def test_fuzz_other_fixture_unsafe_old_output_never_leaks_into_candidate(self):
        rng = random.Random(313812)
        for _ in range(100):
            v = bytearray(self.ref.frame)
            v[16:] = bytes(rng.randrange(256) for _ in range(496))
            noisy_ref = replace(self.ref, frame=bytes(v))
            # Supply SpotOne positions from previous reference unchanged.
            out = self.compile(evidence=noisy_ref)
            self.assertEqual(out[11:16], noisy_ref.frame[11:16])
            self.assertEqual(out[16:], bytes(496))

    def test_relocated_patch_uses_supplied_addresses_not_private_layout(self):
        patches = [replace(p, address=p.address+40) for p in rig()]
        compiler = FourFixtureFrameCompiler(patches)
        original = self.ref.frame
        relocated = bytes(40) + original[:472]
        candidate = bytes(40) + self.intent[:472]
        ref = replace(self.ref, frame=relocated)
        output = compiler.compile(candidate, ref, generation=17,
                                  output_armed=True, fixture_research_owner=True)
        self.assertEqual(output[:40], bytes(40))
        self.assertEqual(output[40:51], candidate[40:51])
        self.assertEqual(output[51:56], relocated[51:56])
        self.assertEqual(output[56:], bytes(456))
        with self.assertRaises(FourFixtureFrameDenied):
            compiler.compile(self.intent, ref, generation=17, output_armed=True,
                             fixture_research_owner=True)

    def test_no_unexpected_transport_in_compiler_or_serialized_authority(self):
        sink = NullOutput()
        self.assertEqual(sink.last, bytes(512))
        self.compile()
        self.assertEqual(sink.last, bytes(512))
        with self.assertRaises(TypeError):
            pickle.dumps(self.compiler)


if __name__ == "__main__":
    unittest.main()
