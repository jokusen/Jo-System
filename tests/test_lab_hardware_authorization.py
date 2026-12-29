from __future__ import annotations

import os
import pickle
import unittest
from dataclasses import replace
from unittest.mock import patch

from JoLight.lab_hardware_authorization import (
    HardwareAuthorizationDenied,
    HardwareApprovalRequest,
    HardwareSessionBinding,
    HardwareSafetySnapshot,
    LocalSessionAuthorization,
)


def binding(**changes):
    base = HardwareSessionBinding(
        session_id="run-spotone-1",
        build_sha="a" * 40,
        configuration_sha256="b" * 64,
        fixture_ids=("spotone-left",),
        camera_ids=(("calcam", "calcam-serial-1"),
                    ("kicam_left", "kicam-left-1"),
                    ("kicam_right", "kicam-right-1")),
        shelly_device_id="synthetic-shelly-1",
        universe=1,
        dmx_first=1,
        dmx_last=50,
        max_dimmer_percent=10,
        allow_real_output=True,
        allow_power=True,
        allow_pan_tilt=False,
    )
    return replace(base, **changes)


def live(scope, **changes):
    base = HardwareSafetySnapshot(
        binding=scope,
        blackout=False,
        blackout_epoch=0,
        bridge_verified=True,
        camera_verified=True,
        shelly_identity_verified=True,
        power_precheck_off=True,
        startup_dark_verified=True,
        mechanical_clearance=False,
        output_owner="fixture_research",
    )
    return replace(base, **changes)


class SessionAuthorityTests(unittest.TestCase):
    def test_missing_trusted_local_approval_source_fails_closed(self):
        scope = binding()
        authority = LocalSessionAuthorization()
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.arm(scope, live(scope))
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("power_on", scope, live(scope))
        self.assertFalse(authority.armed)

    def test_explicit_local_confirm_is_ephemeral_and_action_scoped(self):
        scope = binding()
        count = []
        clock = [100.0]
        def operator_confirm(request):
            count.append(request)
            return "local-operator"

        authority = LocalSessionAuthorization(operator_confirm, clock=lambda: clock[0])
        authority.arm(scope, live(scope), duration_s=120)
        self.assertTrue(authority.armed)
        self.assertEqual(count, [HardwareApprovalRequest(scope, 120.0)])
        authority.check("power_on", scope, live(scope))
        authority.check("dmx_intent", scope, live(scope, power_precheck_off=False))
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("pan_tilt", scope, live(scope))
        self.assertTrue(authority.armed)

    def test_missing_safety_gates_cannot_be_approved(self):
        for bad in (
            {"blackout": True},
            {"bridge_verified": False},
            {"camera_verified": False},
            {"shelly_identity_verified": False},
            {"startup_dark_verified": False},
            {"output_owner": "normal_show"},
        ):
            with self.subTest(bad=bad):
                scope = binding()
                calls = []
                authority = LocalSessionAuthorization(lambda s: calls.append(s) or "operator")
                with self.assertRaises(HardwareAuthorizationDenied):
                    authority.arm(scope, live(scope, **bad))
                self.assertEqual(calls, [])
                self.assertFalse(authority.armed)

    def test_expiry_and_revocation_do_not_autorestore(self):
        scope = binding()
        clock = [50.0]
        authority = LocalSessionAuthorization(lambda _: "operator", clock=lambda: clock[0])
        authority.arm(scope, live(scope), duration_s=10)
        clock[0] = 60.0
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("dmx_intent", scope, live(scope))
        clock[0] = 55.0
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("power_on", scope, live(scope))
        self.assertFalse(authority.armed)

    def test_blackout_and_identity_change_latch_revoke(self):
        scope = binding()
        for bad_scope, bad_live in (
            (scope, live(scope, blackout=True)),
            (replace(scope, session_id="new-run"), live(scope)),
            (scope, live(replace(scope, configuration_sha256="c" * 64))),
            (scope, live(scope, output_owner="normal_show")),
            (scope, live(scope, camera_verified=False)),
        ):
            with self.subTest(bad_live=bad_live):
                authority = LocalSessionAuthorization(lambda _: "operator")
                authority.arm(scope, live(scope))
                with self.assertRaises(HardwareAuthorizationDenied):
                    authority.check("dmx_intent", bad_scope, bad_live)
                with self.assertRaises(HardwareAuthorizationDenied):
                    authority.check("dmx_intent", scope, live(scope))

    def test_dmx_requires_exclusive_fixture_research_ownership(self):
        scope = binding()
        authority = LocalSessionAuthorization(lambda _: "operator")
        authority.arm(scope, live(scope, output_owner="none"))
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("dmx_intent", scope, live(scope, output_owner="none"))
        self.assertFalse(authority.armed)

    def test_pan_tilt_requires_scope_and_live_clearance(self):
        scope = binding(allow_pan_tilt=True)
        authority = LocalSessionAuthorization(lambda _: "operator")
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.arm(scope, live(scope, mechanical_clearance=False))
        authority.arm(scope, live(scope, mechanical_clearance=True))
        authority.check("pan_tilt", scope, live(scope, mechanical_clearance=True))
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("pan_tilt", scope, live(scope, mechanical_clearance=False))
        self.assertFalse(authority.armed)

    def test_power_on_requires_readback_and_dark_frame(self):
        scope = binding()
        authority = LocalSessionAuthorization(lambda _: "operator")
        authority.arm(scope, live(scope))
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("power_on", scope, live(scope, power_precheck_off=False))
        self.assertFalse(authority.armed)

    def test_explicit_denial_and_env_flags_do_not_grant_authority(self):
        scope = binding()
        with patch.dict(os.environ, {"JOLIGHT_HARDWARE_AUTHORIZED": "1", "JOLIGHT_POWER_ON": "1"}):
            authority = LocalSessionAuthorization(lambda _: None)
            with self.assertRaises(HardwareAuthorizationDenied):
                authority.arm(scope, live(scope))
        self.assertFalse(authority.armed)

    def test_bad_scope_and_duration_fail_closed(self):
        for bad in (
            {"build_sha": "dry-run"}, {"configuration_sha256": "not-a-sha"},
            {"fixture_ids": ()}, {"camera_ids": ()}, {"dmx_last": 513},
            {"dmx_first": 51}, {"dmx_last": 0}, {"max_dimmer_percent": 11},
            {"shelly_device_id": ""},
        ):
            with self.subTest(bad=bad):
                scope = binding(**bad)
                with self.assertRaises(HardwareAuthorizationDenied):
                    LocalSessionAuthorization(lambda _: "operator").arm(scope, live(scope))
        scope = binding()
        for duration in (0, -1, 1801, float("nan"), "300", True):
            with self.assertRaises(HardwareAuthorizationDenied):
                LocalSessionAuthorization(lambda _: "operator").arm(
                    scope, live(scope), duration_s=duration
                )

    def test_noop_or_contradictory_scope_cannot_arm(self):
        for changes in (
            {"allow_real_output": False, "allow_power": False},
            {"allow_real_output": False, "allow_pan_tilt": True},
        ):
            with self.subTest(changes=changes):
                scope = binding(**changes)
                called = []
                authority = LocalSessionAuthorization(
                    lambda _: called.append(True) or "operator"
                )
                with self.assertRaises(HardwareAuthorizationDenied):
                    authority.arm(scope, live(scope))
                self.assertFalse(called)
                self.assertFalse(authority.armed)

    def test_blackout_assert_and_release_between_checks_revokes(self):
        scope = binding()
        authority = LocalSessionAuthorization(lambda _: "operator")
        authority.arm(scope, live(scope, blackout_epoch=2))
        authority.check("dmx_intent", scope, live(scope, blackout_epoch=2))
        # Independent safety path must report *every* assertion even if it clears.
        authority.notify_blackout_asserted()
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("dmx_intent", scope, live(scope, blackout_epoch=2))
        self.assertFalse(authority.armed)

        authority.arm(scope, live(scope, blackout_epoch=4))
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("dmx_intent", scope, live(scope, blackout_epoch=5))
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("dmx_intent", scope, live(scope, blackout_epoch=4))

    def test_reentrant_clock_blackout_denies_direct_authority_check(self):
        # A supplied clock may itself call revoke() while check() has an
        # RLock. No previously-cached lease may survive that revocation.
        scope = binding()
        counter = [0]
        holder = {}

        def clock():
            counter[0] += 1
            if counter[0] == 2:
                holder["authority"].notify_blackout_asserted()
            return 100.0

        authority = LocalSessionAuthorization(
            lambda _:"local-operator", clock=clock)
        holder["authority"] = authority
        authority.arm(scope, live(scope))
        with self.assertRaisesRegex(
            HardwareAuthorizationDenied, "SESSION_REVOKED_DURING_CHECK"
        ):
            authority.check("power_on", scope, live(scope))
        self.assertFalse(authority.armed)
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("power_on", scope, live(scope))

    def test_armed_does_not_report_true_after_clock_reentrant_blackout(self):
        scope = binding()
        counter = [0]
        holder = {}

        def clock():
            counter[0] += 1
            if counter[0] == 2:
                holder["authority"].notify_blackout_asserted()
            return 100.0

        authority = LocalSessionAuthorization(
            lambda _:"local-operator", clock=clock)
        holder["authority"] = authority
        authority.arm(scope, live(scope))
        self.assertFalse(authority.armed)
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("dmx_intent", scope, live(scope))

    def test_blackout_inside_operator_confirmation_cannot_grant_lease(self):
        scope = binding()
        authority = None

        def confirm(_):
            authority.notify_blackout_asserted()
            return "operator"

        authority = LocalSessionAuthorization(confirm)
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.arm(scope, live(scope, blackout_epoch=1))
        self.assertFalse(authority.armed)
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("dmx_intent", scope, live(scope, blackout_epoch=1))

    def test_power_on_grant_is_one_shot_even_if_plug_goes_off_again(self):
        scope = binding()
        authority = LocalSessionAuthorization(lambda _: "operator")
        authority.arm(scope, live(scope))
        authority.check("power_on", scope, live(scope))
        with self.assertRaises(HardwareAuthorizationDenied):
            authority.check("power_on", scope, live(scope))
        authority.check("dmx_intent", scope, live(scope, power_precheck_off=False))

    def test_parallel_blackout_latches_even_during_operator_callback(self):
        import threading

        scope = binding()
        entered = threading.Event()
        proceed = threading.Event()
        failures = []

        def confirm(_):
            entered.set()
            if not proceed.wait(2):
                raise TimeoutError("test approval barrier")
            return "operator"

        authority = LocalSessionAuthorization(confirm)

        def authorize():
            try:
                authority.arm(scope, live(scope, blackout_epoch=3))
            except HardwareAuthorizationDenied:
                failures.append("denied")

        worker = threading.Thread(target=authorize)
        worker.start()
        self.assertTrue(entered.wait(2))
        authority.notify_blackout_asserted()
        proceed.set()
        worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, ["denied"])
        self.assertFalse(authority.armed)

    def test_mutable_device_bindings_never_reach_operator_approval(self):
        for bad in (
            {"fixture_ids": ["spotone-left"]},
            {"camera_ids": [("calcam", "calcam-id"), ("kicam_left", "ki-left"),
                             ("kicam_right", "ki-right")]},
            {"camera_ids": (["calcam", "calcam-id"], ("kicam_left", "ki-left"),
                             ("kicam_right", "ki-right"))},
        ):
            with self.subTest(bad=bad):
                scope = binding(**bad)
                calls = []
                authority = LocalSessionAuthorization(
                    lambda _: calls.append(True) or "operator"
                )
                with self.assertRaises(HardwareAuthorizationDenied):
                    authority.arm(scope, live(scope))
                self.assertEqual(calls, [])

    def test_stringly_typed_authority_flags_and_interlocks_are_rejected(self):
        for bad in (
            {"allow_real_output": "false"},
            {"allow_power": "false"},
            {"allow_pan_tilt": "false"},
            {"allow_real_output": 1},
            {"allow_power": 0},
        ):
            with self.subTest(bad=bad):
                scope = binding(**bad)
                with self.assertRaises(HardwareAuthorizationDenied):
                    LocalSessionAuthorization(lambda _: "operator").arm(scope, live(scope))

        scope = binding()
        for bad in ({"blackout": "false"}, {"camera_verified": "true"},
                    {"bridge_verified": 1}, {"mechanical_clearance": "true"}):
            with self.subTest(bad=bad):
                with self.assertRaises(HardwareAuthorizationDenied):
                    LocalSessionAuthorization(lambda _: "operator").arm(
                        scope, live(scope, **bad)
                    )

    def test_attic_camera_role_set_is_required_and_immutable(self):
        for invalid in (
            (("calcam", "cc"),),
            (("calcam", "cc"), ("kicam_left", "left")),
            (("calcam", "cc"), ("kicam_left", "left"), ("kicam_left", "dupe")),
            (("calcam", "cc"), ("kicam_left", "left"), ("other", "right")),
        ):
            with self.subTest(invalid=invalid):
                scope = binding(camera_ids=invalid)
                with self.assertRaises(HardwareAuthorizationDenied):
                    LocalSessionAuthorization(lambda _: "operator").arm(scope, live(scope))

    def test_invalid_or_reversed_clock_revokes_without_revival(self):
        scope = binding()
        for bad in (float("nan"), float("inf"), -1, "invalid", True, 99.0):
            with self.subTest(bad=bad):
                now = [100.0]
                auth = LocalSessionAuthorization(lambda _: "operator", clock=lambda: now[0])
                auth.arm(scope, live(scope), duration_s=10)
                now[0] = bad
                self.assertFalse(auth.armed)
                now[0] = 101.0
                with self.assertRaises(HardwareAuthorizationDenied):
                    auth.check("dmx_intent", scope, live(scope))

    def test_authority_cannot_be_pickled_into_report(self):
        scope = binding()
        authority = LocalSessionAuthorization(lambda _: "operator")
        authority.arm(scope, live(scope))
        with self.assertRaises(TypeError):
            pickle.dumps(authority)
        audit = authority.audit_summary()
        self.assertNotIn("token", audit)
        self.assertNotIn("secret", audit)


if __name__ == "__main__":
    unittest.main()
