import json
import unittest
from JoLight.camera_observation import CameraObservation, ResultState, fuse_observations
from JoLight.kicam_transport import UnifiedFrame


def frame(role="kicam_left", device="synthetic-left", transport="serial", recovered=False):
    return UnifiedFrame(device, role, "2026-09-27T00:00:00Z", 1, 2,
        b"\xff\xd8data\xff\xd9", 640, 480, 1, ({"x":1},), perf=(10,),
        transport=transport, attempts=2 if recovered else 1,
        timeout_count=1 if recovered else 0, recovered=recovered)


def observation(role, device, features, state=ResultState.VALID):
    if state is ResultState.CAMERA_ERROR:
        return CameraObservation.camera_error(observation_id="o-"+role,measurement_id="p1",
            camera_role=role,camera_device_id=device,source_type=role,transport="serial",
            session_id="s1",software_provenance="git",error="timeout",timeout_count=1)
    item=CameraObservation.from_frame(frame(role,device),observation_id="o-"+role,
        measurement_id="p1",session_id="s1",software_provenance="git",features=features)
    return item


class CameraObservationTests(unittest.TestCase):
    def test_calcam_and_both_kicams_share_contract_and_stable_identity(self):
        values=[observation("calcam","calcam-1",{"light_on":True}),
                observation("kicam_left","synthetic-left",{"light_on":True}),
                observation("kicam_right","synthetic-right",{"light_on":True})]
        self.assertEqual([x.camera_role for x in values],["calcam","kicam_left","kicam_right"])
        self.assertEqual(values[1].camera_device_id,"synthetic-left")
        self.assertEqual(values[1].contract,"jolight-camera-observation-v1")


    def test_recovered_frame_preserves_transport_provenance(self):
        item=CameraObservation.from_frame(frame(recovered=True),observation_id="o",measurement_id="p",
            session_id="s",software_provenance="git")
        self.assertTrue(item.recovered); self.assertEqual(item.timeout_count,1)
        self.assertEqual(item.transport,"serial")


    def test_three_agree_strengthens_evidence(self):
        values=[observation("calcam","c",{"light_on":True})]
        one=fuse_observations(values)
        values += [observation("kicam_left","l",{"light_on":True}),observation("kicam_right","r",{"light_on":True})]
        three=fuse_observations(values)
        self.assertEqual(three.state,ResultState.VALID); self.assertGreater(three.confidence,one.confidence)


    def test_raw_metric_only_camera_does_not_strengthen_semantic_claim(self):
        calcam = observation("calcam", "c", {"fixture_response": True, "brightness": .2})
        baseline = fuse_observations([calcam])
        with_metrics = fuse_observations([
            calcam, observation("kicam_left", "l", {"brightness": .9, "sharpness": .8})])
        self.assertEqual(with_metrics.confidence, baseline.confidence)


    def test_nearby_numeric_metrics_are_averaged_with_tolerance(self):
        fused=fuse_observations([
            observation("calcam","c",{"brightness":0.50,"centroid_x":120.0}),
            observation("kicam_left","l",{"brightness":0.51,"centroid_x":121.0})])
        self.assertEqual(fused.state,ResultState.UNCLEAR)
        self.assertAlmostEqual(fused.features["camera_metrics"]["calcam"]["brightness"], .50)
        self.assertAlmostEqual(fused.features["camera_metrics"]["kicam_left"]["centroid_x"], 121.0)


    def test_materially_different_numeric_metrics_conflict(self):
        fused=fuse_observations([observation("calcam","c",{"brightness":0.2}),
                                 observation("kicam_left","l",{"brightness":0.8})])
        self.assertEqual(fused.state,ResultState.UNCLEAR)
        self.assertEqual(fused.features["camera_metrics"]["calcam"]["brightness"], .2)
        self.assertEqual(fused.features["camera_metrics"]["kicam_left"]["brightness"], .8)


    def test_semantic_fixture_claims_can_still_conflict(self):
        fused=fuse_observations([observation("calcam","c",{"fixture_response":True}),
                                 observation("kicam_left","l",{"fixture_response":False})])
        self.assertEqual(fused.state,ResultState.CONFLICTING)


    def test_mixed_sessions_and_invalid_frames_fail_closed(self):
        values=[observation("calcam","c",{"fixture_response":True}),
                observation("kicam_left","l",{"fixture_response":True})]
        object.__setattr__(values[1], "session_id", "other")
        with self.assertRaisesRegex(ValueError, "sessions"):
            fuse_observations(values)
        invalid=observation("calcam","c",{"fixture_response":True})
        object.__setattr__(invalid, "frame_valid", False)
        self.assertEqual(fuse_observations([invalid]).state, ResultState.CAMERA_ERROR)


    def test_conflict_and_missing_or_error_are_not_fixture_no_response(self):
        conflict=fuse_observations([observation("calcam","c",{"light_on":True}),observation("kicam_left","l",{"light_on":False})])
        self.assertEqual(conflict.state,ResultState.CONFLICTING)
        remaining=fuse_observations([observation("calcam","c",{"light_on":True}),observation("kicam_left","l",{},ResultState.CAMERA_ERROR)])
        self.assertEqual(remaining.state,ResultState.VALID); self.assertFalse(remaining.fixture_no_response)
        error=fuse_observations([observation("kicam_left","l",{},ResultState.CAMERA_ERROR)])
        self.assertEqual(error.state,ResultState.CAMERA_ERROR); self.assertFalse(error.fixture_no_response)


    def test_no_credentials_are_part_of_observation_report(self):
        text=json.dumps(observation("kicam_left","l",{"beam":True}).to_dict())
        self.assertNotIn("password",text.casefold()); self.assertNotIn("ssid",text.casefold())



    def test_observation_route_provenance_is_backward_compatible_and_secret_free(self):
        item=CameraObservation.from_frame(frame(),observation_id="o",measurement_id="m",
            session_id="s",software_provenance="git",route_state="usb_fallback",
            transport_diagnostics={"primary_error":"network timeout","password":"secret"})
        data=item.to_dict()
        self.assertEqual(data["route_state"],"usb_fallback")
        self.assertEqual(data["transport_diagnostics"]["primary_error"],"network timeout")
        self.assertNotIn("password",json.dumps(data).casefold())
        legacy=CameraObservation.from_frame(frame(),observation_id="legacy",measurement_id="m",
            session_id="s",software_provenance="git")
        self.assertIsNone(legacy.route_state)



    def test_transport_diagnostics_redact_secret_bearing_values(self):
        item=CameraObservation.from_frame(frame(),observation_id="secret",measurement_id="m",
            session_id="s",software_provenance="git",
            transport_diagnostics={"error":"password=hidden", "url":"http://user:hidden@camera.local"})
        text=json.dumps(item.to_dict()).casefold()
        self.assertNotIn("hidden",text)
        self.assertIn("redacted transport diagnostic",text)


class FusionInputRegressionTests(unittest.TestCase):
    def test_non_boolean_frame_valid_is_refused(self):
        from dataclasses import replace
        item = observation("calcam", "c", {"fixture_response": False})
        with self.assertRaises(ValueError):
            replace(item, frame_valid="false")

    def test_duplicate_roles_devices_and_observation_ids_cannot_inflate_evidence(self):
        from dataclasses import replace
        first = observation("calcam", "c", {"fixture_response": True})
        second = observation("kicam_left", "l", {"fixture_response": True})
        for item in (replace(second, camera_device_id="c"),
                     replace(second, camera_role="calcam"),
                     replace(second, observation_id=first.observation_id)):
            with self.subTest(item=item.observation_id), self.assertRaises(ValueError):
                fuse_observations([first, item])

    def test_semantic_pair_agreement_is_order_independent(self):
        values = [observation("calcam", "c", {"semantic_delta": .50}),
                  observation("kicam_left", "l", {"semantic_delta": .519}),
                  observation("kicam_right", "r", {"semantic_delta": .538})]
        first = fuse_observations(values)
        second = fuse_observations([values[1], values[0], values[2]])
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(first.state, ResultState.CONFLICTING)

    def test_unclear_frame_is_not_camera_failure(self):
        from dataclasses import replace
        item = replace(observation("calcam", "c", {}), result_state=ResultState.UNCLEAR)
        result = fuse_observations([item])
        self.assertEqual(result.state, ResultState.UNCLEAR)
        self.assertFalse(result.fixture_no_response)

    def test_unrelated_singleton_claims_do_not_strengthen_confidence(self):
        first = observation("calcam", "c", {"fixture_response": True})
        unrelated = [
            observation("kicam_left", "l", {"color": "red"}),
            observation("kicam_right", "r", {"gobo": "open"}),
        ]
        self.assertEqual(fuse_observations([first] + unrelated).confidence,
                         fuse_observations([first]).confidence)

    def test_explicit_reported_conflict_survives_fusion(self):
        from dataclasses import replace
        conflicting = replace(observation("calcam", "c", {"fixture_response": True}),
                              result_state=ResultState.CONFLICTING)
        other = observation("kicam_left", "l", {"fixture_response": True})
        for items in ([conflicting], [conflicting, other]):
            result = fuse_observations(items)
            self.assertEqual(result.state, ResultState.CONFLICTING)
            self.assertFalse(result.fixture_no_response)
            self.assertEqual(result.camera_errors, ())

    def test_unknown_claims_cannot_produce_valid_evidence(self):
        for items in (
                [observation("calcam", "c", {"fixture_response": None})],
                [observation("calcam", "c", {"color": None}),
                 observation("kicam_left", "l", {"color": None})]):
            with self.subTest(items=len(items)):
                result = fuse_observations(items)
                self.assertEqual(result.state, ResultState.UNCLEAR)
                self.assertFalse(result.fixture_no_response)
                self.assertEqual(set(result.features), {"camera_metrics"})

    def test_unknown_camera_does_not_conflict_or_inflate_confidence(self):
        for response in (True, False):
            with self.subTest(response=response):
                first = observation("calcam", "c", {"fixture_response": response})
                unknown = observation("kicam_left", "l", {"fixture_response": None})
                result = fuse_observations([first, unknown])
                self.assertEqual(result.state, ResultState.VALID)
                self.assertEqual(result.confidence, fuse_observations([first]).confidence)
                self.assertIs(result.features["fixture_response"], response)
                self.assertIs(result.fixture_no_response, not response)

    def test_malformed_fixture_response_never_corroborates(self):
        for invalid in (0, 1, "false", [], {}):
            with self.subTest(invalid=invalid):
                one = observation("calcam", "c", {"fixture_response": invalid})
                two = observation("kicam_left", "l", {"fixture_response": invalid})
                false = observation("kicam_right", "r", {"fixture_response": False})
                for observations in ([one, two], [one, false]):
                    result = fuse_observations(observations)
                    self.assertEqual(result.state, ResultState.CONFLICTING)
                    self.assertFalse(result.fixture_no_response)
