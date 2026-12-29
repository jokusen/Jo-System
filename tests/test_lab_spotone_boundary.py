from __future__ import annotations

from dataclasses import replace
import pickle
import threading
import unittest
from unittest.mock import patch

from JoLight.lab_hardware_authorization import (
    HardwareSafetySnapshot, HardwareSessionBinding, LocalSessionAuthorization
)
from JoLight.lab_spotone_boundary import (
    SimulatedSpotOneBoundary, SpotOneBoundaryDenied
)
from JoLight.outputs import NullOutput


def binding(**kw):
    data = dict(
        session_id="test-local-1", build_sha="a"*40,
        configuration_sha256="b"*64,
        fixture_ids=("spotone-left",),
        camera_ids=(("calcam", "calcam-id"),("kicam_left","left"),
                    ("kicam_right","right")),
        shelly_device_id="shelly-1",
        universe=1, dmx_first=1, dmx_last=11,
        max_dimmer_percent=10,
        allow_real_output=True, allow_power=False, allow_pan_tilt=True,
    )
    data.update(kw)
    return HardwareSessionBinding(**data)


def live(scope, **kw):
    data = dict(
        binding=scope, blackout=False, blackout_epoch=0,
        bridge_verified=True, camera_verified=True,
        shelly_identity_verified=True, power_precheck_off=True,
        startup_dark_verified=True, mechanical_clearance=True,
        output_owner="fixture_research",
    )
    data.update(kw)
    return HardwareSafetySnapshot(**data)


def frame(**kw):
    data = bytearray(512)
    data[:4] = bytes((90,10,120,20))
    data[4] = 4  # known color, no unknown wheel ranges
    data[5] = 0  # gobo
    data[6] = 0  # strobe
    data[7] = 25 # 10% full-scale floor(25.5)
    data[8] = 255 # slow movement
    data[9] = 0  # auto/sound
    data[10] = 0 # reset
    for ch, value in kw.items():
        data[int(ch)-1] = value
    return bytes(data)


def session(**kw):
    scope = binding(**kw)
    authority = LocalSessionAuthorization(lambda _: "test-local-operator")
    actual_live = live(scope)
    authority.arm(scope, actual_live)
    output = NullOutput()
    boundary = SimulatedSpotOneBoundary(
        output=output, authority=authority, scope=scope)
    owner = object()
    boundary.acquire(owner, owner_name="fixture_research")
    return boundary, output, authority, scope, actual_live, owner


class SimulatedSpotOneBoundaryTests(unittest.TestCase):
    def test_valid_spotone_frame_is_null_output_only(self):
        guard, out, auth, scope, evidence, token = session()
        self.assertEqual(out.last, bytes(512))
        sent = guard.submit(token, frame(), evidence)
        self.assertEqual(sent, out.last)
        self.assertEqual(sent[:4], bytes((90,10,120,20)))
        self.assertFalse(guard.blackout_latched)
        self.assertTrue(auth.armed)
        self.assertEqual(sent[11:], bytes(501))

    def test_real_backend_or_subclass_rejected_even_if_it_looks_like_null(self):
        class FakeOutput:
            def __init__(self): self.last = bytes(512)
            def send(self, data): raise AssertionError("hardware written")
        class FakeNull(NullOutput): pass
        scope = binding()
        auth = LocalSessionAuthorization(lambda _: "operator")
        for fake in (FakeOutput(), FakeNull()):
            with self.subTest(fake=type(fake)):
                with self.assertRaises(SpotOneBoundaryDenied):
                    SimulatedSpotOneBoundary(output=fake,authority=auth,scope=scope)

    def test_every_unsafe_channel_or_out_of_scope_data_latches_dark(self):
        modifications = (
            {"5":5}, {"6":1}, {"7":1}, {"8":26},
            {"9":254}, {"10":1}, {"11":255}, {"12":1}, {"53":1},
        )
        for changes in modifications:
            with self.subTest(changes=changes):
                guard, out, auth, scope, evidence, owner = session()
                with self.assertRaises(SpotOneBoundaryDenied):
                    guard.submit(owner, frame(**changes), evidence)
                self.assertTrue(guard.blackout_latched)
                self.assertFalse(auth.armed)
                self.assertEqual(out.last,bytes(512))
                with self.assertRaises(SpotOneBoundaryDenied):
                    guard.submit(owner, frame(), evidence)

    def test_wrong_frame_type_or_length_latches(self):
        for wrong in (bytearray(512), bytes(511), bytes(513), [], None):
            with self.subTest(wrong=type(wrong)):
                guard, out, _, _, evidence, token = session()
                with self.assertRaises(SpotOneBoundaryDenied):
                    guard.submit(token, wrong, evidence)
                self.assertTrue(guard.blackout_latched)
                self.assertEqual(out.last, bytes(512))

    def test_blackout_preserves_last_transmitted_pan_tilt_but_goes_dark(self):
        guard, out, auth, _, evidence, token = session()
        guard.submit(token, frame(), evidence)
        guard.assert_blackout()
        self.assertTrue(guard.blackout_latched)
        self.assertFalse(auth.armed)
        dark = out.last
        self.assertEqual(dark[:4], frame()[:4])
        self.assertEqual(dark[4:], bytes(508))
        guard.assert_blackout()
        self.assertEqual(out.last, dark)
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.submit(token, frame(), evidence)

    def test_wrong_owner_latches_and_cannot_steal(self):
        guard, out, _, _, evidence, token = session()
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.submit(object(), frame(), evidence)
        self.assertTrue(guard.blackout_latched)
        self.assertEqual(out.last, bytes(512))
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.acquire(token, owner_name="fixture_research")

    def test_new_owner_conflict_denied_without_auto_resumption(self):
        guard, out, _, _, evidence, token = session()
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.acquire(object(), owner_name="fixture_research")
        self.assertTrue(guard.blackout_latched)
        self.assertEqual(out.last, bytes(512))

    def test_missing_approval_rejected_then_latched(self):
        scope = binding()
        auth = LocalSessionAuthorization()
        guard = SimulatedSpotOneBoundary(
            output=NullOutput(),authority=auth,scope=scope)
        token = object()
        guard.acquire(token,owner_name="fixture_research")
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.submit(token,frame(),live(scope))
        self.assertTrue(guard.blackout_latched)

    def test_blackout_or_identity_drift_after_arm_is_fail_closed(self):
        for changes in (
            {"blackout": True},
            {"blackout_epoch": 1},
            {"bridge_verified": False},
            {"output_owner": "normal_show"},
            {"camera_verified": False},
            {"mechanical_clearance": False},
        ):
            with self.subTest(changes=changes):
                guard, out, auth, scope, evidence, token = session()
                with self.assertRaises(SpotOneBoundaryDenied):
                    guard.submit(token,frame(),replace(evidence,**changes))
                self.assertTrue(guard.blackout_latched)
                self.assertFalse(auth.armed)
                self.assertEqual(out.last,bytes(512))

    def test_release_latches_safe_dark_without_implicit_resume(self):
        guard, out, auth, _, evidence, token = session()
        guard.submit(token, frame(), evidence)
        guard.safe_dark_and_release()
        self.assertEqual(out.last[:4],frame()[:4])
        self.assertEqual(out.last[4:],bytes(508))
        self.assertFalse(auth.armed)
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.acquire(token,owner_name="fixture_research")

    def test_owner_and_blackout_serialized_with_simulated_send(self):
        guard,out,auth,_,evidence,token = session()
        sender_started=threading.Event()
        sender_finish=threading.Event()
        real_null_send=NullOutput.send
        exceptions=[]
        def controlled_send(sink, data):
            sender_started.set()
            if not sender_finish.wait(2):
                raise TimeoutError("send control fixture timed out")
            real_null_send(sink, data)
        def send():
            try: guard.submit(token,frame(),evidence)
            except Exception as ex: exceptions.append(type(ex).__name__)
        with patch("JoLight.lab_spotone_boundary._NULL_SINK_SEND",side_effect=controlled_send):
            worker=threading.Thread(target=send)
            worker.start()
            self.assertTrue(sender_started.wait(2))
            blackout=threading.Thread(target=guard.assert_blackout)
            blackout.start()
            sender_finish.set()
            worker.join(3)
            blackout.join(3)
        self.assertFalse(worker.is_alive())
        self.assertFalse(blackout.is_alive())
        self.assertEqual(exceptions,[])
        self.assertTrue(guard.blackout_latched)
        self.assertEqual(out.last[:4],frame()[:4])
        self.assertEqual(out.last[4:],bytes(508))

    def test_simulated_send_exception_revoke_cannot_resume(self):
        guard, out, authority, scope, evidence, token = session()
        with patch("JoLight.lab_spotone_boundary._NULL_SINK_SEND",side_effect=OSError("mock simulated sender failed")):
            with self.assertRaises(SpotOneBoundaryDenied):
                guard.submit(token,frame(),evidence)
        self.assertTrue(guard.blackout_latched)
        self.assertFalse(authority.armed)
        self.assertEqual(out.last,bytes(512))
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.submit(token,frame(),evidence)

    def test_scope_mismatch_and_no_pan_tilt_permission_rejected_on_creation(self):
        invalids=(
            {"dmx_last":12},
            {"dmx_first":2},
            {"fixture_ids":("one","two")},
            {"allow_pan_tilt":False},
            {"max_dimmer_percent":11},
            {"allow_real_output":False,"allow_power":True},
            {"allow_power":True},
        )
        for changed in invalids:
            with self.subTest(changed=changed):
                scope=binding(**changed)
                with self.assertRaises((SpotOneBoundaryDenied,PermissionError)):
                    SimulatedSpotOneBoundary(
                        output=NullOutput(),
                        authority=LocalSessionAuthorization(lambda _:"operator"),
                        scope=scope)

    def test_rebinding_nulloutput_instance_sender_cannot_escape_to_hardware(self):
        guard, out, auth, _, evidence, token = session()
        calls = []
        def forbidden(*args):
            calls.append(args)
            raise AssertionError("Never invoke caller-supplied sender")
        out.send = forbidden
        accepted = guard.submit(token, frame(), evidence)
        self.assertEqual(accepted, out.last)
        guard.assert_blackout()
        self.assertEqual(calls, [])
        self.assertEqual(out.last[:4], frame()[:4])
        self.assertEqual(out.last[4:], bytes(508))
        self.assertFalse(auth.armed)

    def test_multiple_boundaries_cannot_share_sink_or_authority(self):
        guard, out, auth, scope, evidence, token = session()
        with self.assertRaises(SpotOneBoundaryDenied):
            SimulatedSpotOneBoundary(output=out, authority=auth, scope=scope)
        with self.assertRaises(SpotOneBoundaryDenied):
            SimulatedSpotOneBoundary(
                output=NullOutput(), authority=auth, scope=scope)
        another_authority = LocalSessionAuthorization(lambda _:"operator2")
        with self.assertRaises(SpotOneBoundaryDenied):
            SimulatedSpotOneBoundary(
                output=out, authority=another_authority, scope=scope)
        self.assertFalse(guard.blackout_latched)
        guard.submit(token, frame(), evidence)

    def test_direct_authority_blackout_revocation_also_latches_dark(self):
        guard, out, auth, scope, evidence, token = session()
        guard.submit(token, frame(), evidence)
        auth.notify_blackout_asserted()
        self.assertTrue(guard.blackout_latched)
        self.assertFalse(auth.armed)
        self.assertEqual(out.last[:4], frame()[:4])
        self.assertEqual(out.last[4:], bytes(508))
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.submit(token, frame(), evidence)

    def test_direct_revocation_serializes_with_simulated_dispatch(self):
        guard, out, auth, scope, evidence, token = session()
        inside_send = threading.Event()
        can_finish = threading.Event()
        revoke_returned = threading.Event()
        original_send = NullOutput.send
        errors = []

        def controlled(sink, payload):
            if not inside_send.is_set():
                inside_send.set()
                if not can_finish.wait(3):
                    raise TimeoutError("synthetic send stuck")
            original_send(sink, payload)

        def dispatcher():
            try:
                guard.submit(token, frame(), evidence)
            except Exception as exc:
                errors.append(type(exc).__name__)

        with patch("JoLight.lab_spotone_boundary._NULL_SINK_SEND",
                   side_effect=controlled):
            worker = threading.Thread(target=dispatcher)
            worker.start()
            self.assertTrue(inside_send.wait(2))
            def revoker():
                auth.notify_blackout_asserted()
                revoke_returned.set()
            stopper = threading.Thread(target=revoker)
            stopper.start()
            self.assertFalse(revoke_returned.wait(.05))
            can_finish.set()
            worker.join(3)
            stopper.join(3)
        self.assertFalse(worker.is_alive())
        self.assertFalse(stopper.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(guard.blackout_latched)
        self.assertFalse(auth.armed)
        self.assertEqual(out.last[:4], frame()[:4])
        self.assertEqual(out.last[4:], bytes(508))

    def test_reentrant_blackout_in_clock_during_second_action_check(self):
        # Codex P1: clock callback can revoke the lease reentrantly while
        # pan_tilt check is inside the same thread's RLock.
        scope = binding()
        safety = live(scope)
        calls = [0]
        holder = {}

        def clock():
            calls[0] += 1
            if calls[0] == 3:
                holder["authority"].notify_blackout_asserted()
            return 100.0

        authority = LocalSessionAuthorization(
            lambda _:"local-operator", clock=clock)
        holder["authority"] = authority
        authority.arm(scope, safety)
        out = NullOutput()
        guard = SimulatedSpotOneBoundary(
            output=out, authority=authority, scope=scope)
        token = object()
        guard.acquire(token, owner_name="fixture_research")
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.submit(token, frame(), safety)
        self.assertEqual(calls[0], 3)
        self.assertTrue(guard.blackout_latched)
        self.assertFalse(authority.armed)
        self.assertEqual(out.last, bytes(512))
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.submit(token, frame(), safety)

    def test_reentrant_blackout_in_clock_during_first_check(self):
        for target in (2, 3):
            with self.subTest(target=target):
                scope = binding()
                safety = live(scope)
                calls = [0]
                ref = {}
                def clock():
                    calls[0] += 1
                    if calls[0] == target:
                        ref["auth"].notify_blackout_asserted()
                    return 200.0

                auth = LocalSessionAuthorization(lambda _:"operator", clock=clock)
                ref["auth"] = auth
                auth.arm(scope, safety)
                out = NullOutput()
                boundary = SimulatedSpotOneBoundary(
                    output=out, authority=auth, scope=scope)
                token = object()
                boundary.acquire(token,owner_name="fixture_research")
                with self.assertRaises(SpotOneBoundaryDenied):
                    boundary.submit(token,frame(),safety)
                self.assertTrue(boundary.blackout_latched)
                self.assertEqual(out.last,bytes(512))

    def test_no_serializing_live_boundary(self):
        guard, *_ = session()
        with self.assertRaises(TypeError):
            pickle.dumps(guard)

    def test_first_position_requires_clearance_even_for_zero_values(self):
        guard, out, auth, scope, evidence, token = session()
        with self.assertRaises(SpotOneBoundaryDenied):
            guard.submit(token,frame(),replace(evidence,mechanical_clearance=False))
        self.assertEqual(out.last,bytes(512))


if __name__=="__main__":
    unittest.main()
