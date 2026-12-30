# SPDX-License-Identifier: EUPL-1.2
"""Synthetic adaptation of the original three-camera provider tests."""
from dataclasses import replace
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import json
import time
import unittest

import cv2
import numpy as np

from JoLight.camera_observation import ResultState, fuse_observations
from JoLight.kicam_transport import UnifiedFrame, InvokeRecoveryError, FallbackKiCamTransport, KiCamNetworkTransport
from JoLight.three_camera_provider import ThreeCameraObservationProvider

IDS = {"calcam":"synthetic-calcam","kicam_left":"synthetic-left","kicam_right":"synthetic-right"}
ROLES = ("calcam","kicam_left","kicam_right")


class Preview:
    def __init__(self,calls):
        self.calls=calls
        self.camera_identity=IDS["calcam"]
        self.frame_id=1
        self.closed=0
        self.stale=False
        self.fail=False
        self.value=128

    def read(self):
        raise AssertionError("provider must not use a cached preview")

    def read_fresh(self,*,after_frame_id,timeout):
        self.calls.append("calcam")
        if self.fail:
            return False,None,after_frame_id
        if not self.stale:
            self.frame_id+=1
        return True,np.full((24,32,3),self.value,np.uint8),self.frame_id

    def release(self):
        self.closed+=1


class KiCam:
    def __init__(self,role,calls):
        self.role=role
        self.identity=IDS[role]
        self.calls=calls
        self.closed=0
        self.seq=0
        self.value=64 if role=="kicam_left" else 192
        self.modify=lambda frame:frame
        self.error=None
        self.transport_name="serial"
        self.route_state="usb_primary"
        self.last_primary_error=None

    def identify(self):
        raise AssertionError("existing transport owns its identity checks; no duplicate probe")

    def inference(self):
        self.calls.append(self.role)
        if self.error:
            raise self.error
        start=time.monotonic_ns()
        self.seq+=1
        ok,jpeg=cv2.imencode(".jpg",np.full((24,32,3),self.value,np.uint8))
        assert ok
        frame=UnifiedFrame(self.identity,self.role,"2026-01-01T00:00:00Z",
                           start,time.monotonic_ns(),jpeg.tobytes(),32,24,
                           sequence=self.seq,inference=({"x":1},),perf=(9,),
                           transport=self.transport_name)
        return self.modify(frame)

    def close(self):
        self.closed+=1


class ThreeCameraTests(unittest.TestCase):
    def make(self):
        calls=[]
        cal=Preview(calls)
        left,right=[KiCam(role,calls) for role in ROLES[1:]]
        provider=ThreeCameraObservationProvider(IDS,calcam=cal,
            kicams={"kicam_left":left,"kicam_right":right})
        self.addCleanup(provider.close)
        return provider,cal,left,right,calls

    def test_explicit_capture_order_and_independent_image_metrics(self):
        provider,cal,left,right,calls=self.make()
        self.assertEqual(calls,[])
        first=provider.capture(measurement_id="m1",session_id="s")
        self.assertEqual([x.camera_role for x in first],list(ROLES))
        self.assertTrue(all(x.frame_valid for x in first))
        self.assertEqual([x.camera_device_id for x in first],list(IDS.values()))
        self.assertEqual(calls,list(ROLES))
        self.assertEqual(first[0].raw_inference["frame_hash_kind"],"bgr_uint8")
        self.assertEqual(first[1].raw_inference["frame_hash_kind"],"jpeg")
        self.assertEqual(first[1].boxes,({"x":1},))
        self.assertTrue(all(x.features["motion"]==0 for x in first))
        self.assertLess(first[1].features["brightness"],first[2].features["brightness"])
        calls.clear()
        second=provider.capture(measurement_id="m2",session_id="s")
        self.assertEqual(calls,["calcam","kicam_right","kicam_left"])
        self.assertEqual([x.camera_role for x in second],list(ROLES))
        self.assertTrue(all(x.features["motion"]==0 for x in second))
        fused=fuse_observations(list(second))
        self.assertEqual(fused.state,ResultState.UNCLEAR)
        self.assertFalse(fused.fixture_no_response)

    def test_one_camera_failure_does_not_hide_other_evidence(self):
        provider,cal,left,right,calls=self.make()
        left.error=InvokeRecoveryError("secret server path",attempts=2,timeout_count=1,
                                     health_state="bad",retry_delays=())
        obs=provider.capture(measurement_id="m",session_id="s")
        self.assertTrue(obs[0].frame_valid and obs[2].frame_valid)
        self.assertEqual(obs[1].result_state,ResultState.CAMERA_ERROR)
        self.assertEqual((obs[1].attempts,obs[1].timeout_count),(2,1))
        self.assertNotIn("secret",json.dumps([o.to_dict() for o in obs]))
        self.assertEqual(calls,list(ROLES))

    def test_stale_calcam_and_mismatched_kicam_metadata_are_errors(self):
        provider,cal,left,right,_=self.make()
        cal.stale=True
        left.modify=lambda f:replace(f,role="kicam_right")
        right.modify=lambda f:replace(f,width=99)
        obs=provider.capture(measurement_id="m",session_id="s")
        self.assertTrue(all(o.result_state is ResultState.CAMERA_ERROR for o in obs))
        self.assertTrue(all(not o.frame_valid for o in obs))
        self.assertEqual([o.error for o in obs],["calcam_fresh_preview_unconfirmed",
                         "kicam_identity_unconfirmed","kicam_geometry_unconfirmed"])

    def test_calcam_returned_id_must_exist_in_preview_counter(self):
        provider,cal,_,_,_=self.make()
        cal.read_fresh=lambda **kwargs: (True,np.zeros((24,32,3),np.uint8),999)
        obs=provider.capture(measurement_id="m",session_id="s")
        self.assertEqual(obs[0].result_state,ResultState.CAMERA_ERROR)
        self.assertTrue(obs[1].frame_valid and obs[2].frame_valid)

    def test_stale_timestamp_and_sequence_fail_closed(self):
        provider,cal,left,right,_=self.make()
        first=provider.capture(measurement_id="m1",session_id="s")
        self.assertTrue(all(o.frame_valid for o in first))
        left.modify=lambda f:replace(f,request_monotonic_ns=1,receive_monotonic_ns=2)
        right.modify=lambda f:replace(f,sequence=1)
        second=provider.capture(measurement_id="m2",session_id="s")
        self.assertTrue(second[0].frame_valid)
        self.assertTrue(all(o.result_state is ResultState.CAMERA_ERROR for o in second[1:]))

    def test_malformed_jpeg_does_not_reach_analyzer(self):
        provider,_,left,_,_=self.make()
        left.modify=lambda f:replace(f,jpeg=b"\xff\xd8invalid\xff\xd9")
        obs=provider.capture(measurement_id="m",session_id="s")
        self.assertEqual(obs[1].result_state,ResultState.CAMERA_ERROR)
        self.assertEqual(obs[1].features,{})
        self.assertEqual(obs[1].error,"kicam_jpeg_unconfirmed")

    def test_absent_sources_and_invalid_assignments(self):
        calls=[]
        right=KiCam("kicam_right",calls)
        p=ThreeCameraObservationProvider(IDS,kicams={"kicam_right":right})
        self.addCleanup(p.close)
        obs=p.capture(measurement_id="m",session_id="s")
        self.assertEqual(calls,["kicam_right"])
        self.assertEqual([o.result_state for o in obs],
                         [ResultState.CAMERA_ERROR,ResultState.CAMERA_ERROR,ResultState.VALID])
        with self.assertRaises(ValueError):
            ThreeCameraObservationProvider({**IDS,"kicam_left":IDS["kicam_right"]})
        with self.assertRaises(ValueError):
            ThreeCameraObservationProvider(IDS,kicams={"kicam_right":right,"kicam_left":right})

    def test_session_and_missing_capture_reset_motion_history(self):
        provider,cal,left,right,_=self.make()
        provider.capture(measurement_id="m1",session_id="s")
        left.value=250
        second=provider.capture(measurement_id="m2",session_id="new")
        self.assertEqual(second[1].features["motion"],0)
        left.error=TimeoutError("private diagnostic")
        provider.capture(measurement_id="m3",session_id="new")
        left.error=None
        left.value=10
        fourth=provider.capture(measurement_id="m4",session_id="new")
        self.assertEqual(fourth[1].features["motion"],0)

    def test_close_releases_every_binding_once_and_disables_capture(self):
        provider,cal,left,right,calls=self.make()
        provider.close()
        provider.close()
        self.assertEqual((cal.closed,left.closed,right.closed),(1,1,1))
        with self.assertRaises(RuntimeError):
            provider.capture(measurement_id="m",session_id="s")
        self.assertEqual(calls,[])

    def test_actual_loopback_gateway_frame_is_decoded_and_bracketed(self):
        requests=[]
        ok,jpeg=cv2.imencode(".jpg",np.full((24,32,3),80,np.uint8))
        self.assertTrue(ok)
        identity={"device_id":IDS["kicam_left"],"role":"kicam_left"}
        responses={
            "/v1/identify":identity,
            "/v1/inference":{**identity,"jpeg":base64.b64encode(jpeg.tobytes()).decode(),
                             "width":32,"height":24,"sequence":1},
        }
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                requests.append(self.path)
                if self.path not in responses:
                    self.send_error(404)
                    return
                raw=json.dumps(responses[self.path]).encode()
                self.send_response(200)
                self.send_header("Content-Length",str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.addCleanup(server.server_close)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        self.addCleanup(server.shutdown)
        camera=KiCamNetworkTransport(f"http://127.0.0.1:{server.server_port}",
                                      IDS["kicam_left"],"kicam_left")
        provider=ThreeCameraObservationProvider(IDS,kicams={"kicam_left":camera})
        self.addCleanup(provider.close)
        self.assertEqual(requests,[])
        result=provider.capture(measurement_id="m",session_id="s")[1]
        self.assertTrue(result.frame_valid)
        self.assertEqual(result.transport,"network")
        self.assertEqual((result.width,result.height),(32,24))
        self.assertAlmostEqual(result.features["brightness"],80/255,places=5)
        self.assertTrue(result.raw_inference["frame_identity_reported"])
        self.assertFalse(result.raw_inference["device_authenticated"])
        self.assertEqual(requests,["/v1/identify","/v1/inference","/v1/identify"])

    def test_existing_fallback_adapter_is_reused_and_closed_once(self):
        calls=[]
        class Network(KiCam):
            def identify(self):
                calls.append("network-identify")
                raise TimeoutError("private address")
        class Usb(KiCam):
            def identify(self):
                calls.append("usb-identify")
                return {"device_id":self.identity,"role":self.role}
        network=Network("kicam_left",calls)
        usb=Usb("kicam_left",calls)
        fallback=FallbackKiCamTransport(network,usb,IDS["kicam_left"],"kicam_left")
        p=ThreeCameraObservationProvider(IDS,kicams={"kicam_left":fallback})
        self.addCleanup(p.close)
        obs=p.capture(measurement_id="m",session_id="s")[1]
        self.assertTrue(obs.frame_valid)
        self.assertEqual(obs.route_state,"usb_fallback")
        self.assertEqual(obs.transport,"serial")
        self.assertEqual(obs.transport_diagnostics,{"primary_error":"network timeout"})
        self.assertEqual(calls,["network-identify","usb-identify","kicam_left","usb-identify"])
        p.close()
        self.assertEqual((network.closed,usb.closed),(1,1))

    def test_broken_diagnostic_property_does_not_hide_other_cameras(self):
        calls=[]
        cal,right=Preview(calls),KiCam("kicam_right",calls)
        class Broken(KiCam):
            @property
            def route_state(self):
                raise RuntimeError("private diagnostic")
            @route_state.setter
            def route_state(self,value):
                pass
        broken=Broken("kicam_left",[])
        broken.error=TimeoutError("secret")
        provider=ThreeCameraObservationProvider(IDS,calcam=cal,kicams={"kicam_left":broken,"kicam_right":right})
        self.addCleanup(provider.close)
        obs=provider.capture(measurement_id="m",session_id="s")
        self.assertTrue(obs[0].frame_valid and obs[2].frame_valid)
        self.assertEqual(obs[1].timeout_count,1)
        self.assertEqual(obs[1].result_state,ResultState.CAMERA_ERROR)

    def test_close_continues_after_one_unconfirmed_release(self):
        provider,cal,left,right,_=self.make()
        def fail():
            cal.closed+=1
            raise RuntimeError("private")
        cal.release=fail
        with self.assertRaisesRegex(RuntimeError,"releases unconfirmed"):
            provider.close()
        self.assertEqual((cal.closed,left.closed,right.closed),(1,1,1))
        self.assertFalse(provider.status()["release_calls_ok"])
        provider.close()

    def test_explicit_false_release_is_unconfirmed(self):
        provider,cal,left,right,_=self.make()
        def fail():
            cal.closed+=1
            return False  # Actual CalCamStream.release() timeout contract.
        cal.release=fail
        with self.assertRaisesRegex(RuntimeError,"releases unconfirmed"):
            provider.close()
        self.assertEqual((cal.closed,left.closed,right.closed),(1,1,1))
        self.assertFalse(provider.status()["release_calls_ok"])

    def test_concurrent_capture_and_close_are_not_interleaved(self):
        provider,cal,left,right,calls=self.make()
        entered,finish=threading.Event(),threading.Event()
        original=cal.read_fresh
        def delayed(**kwargs):
            entered.set()
            if not finish.wait(3):
                raise TimeoutError("test wait")
            return original(**kwargs)
        cal.read_fresh=delayed
        out=[]
        worker=threading.Thread(target=lambda:out.append(
            provider.capture(measurement_id="m1",session_id="s")))
        worker.start()
        self.assertTrue(entered.wait(2))
        try:
            with self.assertRaises(RuntimeError):
                provider.capture(measurement_id="m2",session_id="s")
            with self.assertRaises(RuntimeError):
                provider.close()
        finally:
            finish.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(out),1)
        self.assertEqual(calls,list(ROLES))
        self.assertTrue(all(o.frame_valid for o in out[0]))

    def test_invalid_capture_parameters_do_not_touch_sources(self):
        provider,_,_,_,calls=self.make()
        with self.assertRaises(ValueError):
            provider.capture(measurement_id="",session_id="s")
        with self.assertRaises(ValueError):
            provider.capture(measurement_id="m",session_id="s",pair_index=-1)
        self.assertFalse(calls)
