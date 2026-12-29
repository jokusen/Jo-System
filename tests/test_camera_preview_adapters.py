"""Public camera adapters: synthetic images and SDK/HTTP boundaries only."""
from contextlib import contextmanager
import io
import struct
import threading
import time
import unittest
from unittest.mock import patch, Mock

import numpy as np
from JoLight import calcam_http, sony_camera_client, vision
try:
    from JoLight import camera_capture as capture
    from JoLight import calcam_capture
    from JoLight import sony_preview
except ImportError:
    capture = calcam_capture = sony_preview = None


def jpeg(width=2, height=2):
    # Marker-bounded synthetic JPEG; decoder is substituted only in unit tests.
    sof = b"\xff\xc0\x00\x11\x08" + struct.pack(">HH",height,width) + b"\x03\x01\x11\x00\x02\x11\x00\x03\x11\x00"
    sos = b"\xff\xda\x00\x0c\x03\x01\x00\x02\x00\x03\x00\x00\x3f\x00"
    return b"\xff\xd8"+sof+sos+b"x"*100+b"\xff\xd9"


def frame(value=4):
    return np.full((2,2,3), value, dtype=np.uint8)


def status(**kw):
    return {"protocol":"jolight-calcam-v1","camera_ready":True,"fresh_lock_required":False,
            "stream_port":80,"aec":0,"agc":0,"awb":0,"awb_gain":0,"mode":"preview",
            "width":640,"height":480,"gain":4,"agc_gain":4,"exposure":20,
            "aec_value":20,"jpeg_quality":12,**kw}


class FrameAndUvcTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(capture, "camera acquisition adapter absent")

    def test_real_opencv_decodes_synthetic_image_when_available(self):
        if capture.cv2 is None:
            self.skipTest("OpenCV unavailable locally; installed by public CI")
        sample=np.full((24,32,3),100,dtype=np.uint8)
        ok,encoded=capture.cv2.imencode(".jpg",sample)
        self.assertTrue(ok)
        result=capture.decode_jpeg(encoded.tobytes())
        self.assertEqual(result.shape,sample.shape)
        self.assertEqual(result.dtype,np.uint8)

    def test_jpeg_pixel_limit_precedes_decode(self):
        backend=Mock(IMREAD_COLOR=1,IMREAD_IGNORE_ORIENTATION=128)
        backend.imdecode.return_value=frame()
        with patch.object(capture,"cv2",backend):
            self.assertEqual(capture.decode_jpeg(jpeg()).shape,(2,2,3))
            with self.assertRaises(ValueError):
                capture.decode_jpeg(jpeg(65535,65535))
        self.assertEqual(backend.imdecode.call_count,1)

    def test_jpeg_rejects_wrong_decoded_shape_and_trailing_data(self):
        backend=Mock(IMREAD_COLOR=1,IMREAD_IGNORE_ORIENTATION=128)
        backend.imdecode.return_value=np.zeros((1,1,3),dtype=np.uint8)
        with patch.object(capture,"cv2",backend):
            self.assertRaises(ValueError,capture.decode_jpeg,jpeg())
            self.assertRaises(ValueError,capture.decode_jpeg,jpeg()+jpeg())
        self.assertEqual(backend.imdecode.call_count,1)

    def test_duplicate_sof_cannot_hide_oversized_second_header(self):
        second=jpeg(65535,65535)[2:21]
        good=jpeg()
        malformed=good[:21]+second+good[21:]
        backend=Mock(IMREAD_COLOR=1,IMREAD_IGNORE_ORIENTATION=128)
        backend.imdecode.return_value=frame()
        with patch.object(capture,"cv2",backend):
            self.assertRaises(ValueError,capture.decode_jpeg,malformed)
        backend.imdecode.assert_not_called()

    def test_frame_buffer_copy_freshness_clear_and_release(self):
        clock=[100.]
        b=capture.LatestFrame(clock=lambda:clock[0],max_age=1)
        image=frame()
        b.publish(image)
        image[:]=0
        ok,out=b.read()
        self.assertTrue(ok)
        self.assertTrue((out==4).all())
        out[:]=0
        self.assertTrue((b.read()[1]==4).all())
        ID=b.frame_id
        b.clear()
        self.assertFalse(b.read()[0])
        b.publish(frame(7))
        self.assertEqual(b.read_fresh(after_frame_id=ID,timeout=.01)[2],ID+1)
        clock[0]+=2
        self.assertFalse(b.read()[0])
        b.close()
        self.assertFalse(b.publish(frame()))
        self.assertFalse(b.read_fresh(after_frame_id=ID,timeout=.01)[0])

    def test_uvc_explicit_index_and_release_failed_backends(self):
        fake=Mock(CAP_ANY=0,CAP_MSMF=10,CAP_DSHOW=11,CAP_PROP_FRAME_WIDTH=1,
                  CAP_PROP_FRAME_HEIGHT=2,CAP_PROP_BUFFERSIZE=3)
        bad=Mock();bad.isOpened.return_value=False
        good=Mock();good.isOpened.return_value=True
        fake.VideoCapture.side_effect=[bad,good]
        with patch.object(capture,"cv2",fake),patch.object(capture,"_local_camera_backends",return_value=[10,11]):
            self.assertIs(capture.open_camera(2),good)
            bad.release.assert_called_once()
            self.assertEqual(fake.VideoCapture.call_count,2)
            for value in ("rtsp://192.168.0.2/stream",True,-1,999):
                self.assertRaises(ValueError,capture.open_camera,value)
        self.assertEqual(fake.VideoCapture.call_count,2)

    def test_uvc_discovery_releases_every_handle(self):
        fake=Mock(CAP_ANY=0); good=Mock(); bad=Mock()
        good.isOpened.return_value=True;bad.isOpened.return_value=False
        fake.VideoCapture.side_effect=[good,bad]
        with patch.object(capture,"cv2",fake),patch.object(capture,"_local_camera_backends",return_value=[0]):
            self.assertEqual(capture.discover_cameras(2),[0])
            self.assertRaises(ValueError,capture.discover_cameras,500)
        good.release.assert_called_once();bad.release.assert_called_once()

    def test_vision_legacy_openers_exported(self):
        self.assertIs(vision.open_camera,capture.open_camera)
        self.assertIs(vision.discover_cameras,capture.discover_cameras)


class CalCamTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(calcam_capture, "CalCam live capture absent")

    def control(self):
        c=calcam_capture.CalCamController("192.168.0.2")
        c._control_json=Mock(return_value={"ok":True})
        c.read_status=Mock(return_value=status())
        return c

    def test_controls_fixed_paths_exact_state_and_no_false_success(self):
        c=self.control()
        self.assertEqual(c.lock_measurement()["camera_ready"],True)
        c._control_json.assert_called_with("POST","/api/v1/calbox/lock")
        for bad in (status(awb_gain=1),status(fresh_lock_required=True),status(camera_ready=False)):
            c.read_status.return_value=bad
            self.assertRaises(calcam_http.CalCamError,c.lock_measurement)
        auto=status(aec=1,agc=1,awb=1,awb_gain=1)
        c.read_status.return_value=auto
        c.enable_auto()
        c._control_json.assert_called_with("POST","/api/v1/calbox/auto")

    def test_numeric_domains_and_alias_readback(self):
        c=self.control()
        c.set_control("gain",4)
        c._control_json.assert_called_with("GET","/api/v1/control?var=gain&val=4")
        c.read_status.return_value=status(gain=5)
        self.assertRaises(calcam_http.CalCamError,c.set_control,"gain",4)
        n=c._control_json.call_count
        for var,value in (("wifi","secret"),("quality",64),("awb",True),("gain",-1),
                          ("mode","bad"),("framesize","QVGA"),("aec", "1")):
            self.assertRaises(ValueError,c.set_control,var,value)
        self.assertEqual(c._control_json.call_count,n)

    def test_false_ack_does_not_read_back_as_success(self):
        c=self.control();c._control_json.return_value={"ok":False}
        self.assertRaises(calcam_http.CalCamError,c.lock_measurement)
        c.read_status.assert_not_called()

    def test_explicit_address_and_no_arbitrary_route(self):
        for addr in ("https://192.168.0.2","http://user:pass@192.168.0.2",
                     "http://192.168.0.2/api/v1/wifi","8.8.8.8","camera.local"):
            self.assertRaises(ValueError,calcam_capture.make_controller,addr)
        c=calcam_capture.make_controller("http://192.168.0.2:8080/api/v1/status")
        self.assertEqual((c._host,c._status_port),("192.168.0.2",8080))
        with patch("JoLight.calcam_capture.HTTPConnection") as conn:
            self.assertRaises(ValueError,c._control_json,"POST","/api/v1/wifi")
            self.assertRaises(ValueError,c._control_json,"GET","/api/v1/control?var=wifi&val=1")
            conn.assert_not_called()

    def test_worker_nonblocking_and_no_frame_after_release(self):
        ctrl=Mock()
        ctrl.read_status.return_value=status()
        ctrl.capture.return_value=calcam_http.CapturedJpeg(jpeg(),"snapshot",1,2,"2026-01-01",True,0)
        ctrl.lock_measurement.return_value=status()
        with patch.object(calcam_capture,"make_controller",return_value=ctrl),patch.object(calcam_capture,"decode_jpeg",return_value=frame()),patch.object(calcam_capture,"camera_available",return_value=True):
            cam=calcam_capture.CalCamStream("192.168.0.2")
            try:
                self.assertTrue(cam.read()[0])
                ID=cam.frame_id
                cam.lock_measurement()
                self.assertTrue(cam.read_fresh(after_frame_id=ID,timeout=1)[0])
                self.assertTrue(cam.isOpened())
            finally:cam.release()
            n=ctrl.capture.call_count
            self.assertFalse(cam.read()[0])
            self.assertFalse(cam.isOpened())
            time.sleep(.15)
            self.assertEqual(ctrl.capture.call_count,n)

    def test_status_not_ready_invalidates_latest_image(self):
        ctrl=Mock()
        ctrl.read_status.return_value=status()
        ctrl.capture.return_value=calcam_http.CapturedJpeg(jpeg(),"snapshot",1,2,"2026-01-01",True,0)
        with patch.object(calcam_capture,"make_controller",return_value=ctrl),patch.object(calcam_capture,"decode_jpeg",return_value=frame()),patch.object(calcam_capture,"camera_available",return_value=True):
            cam=calcam_capture.CalCamStream("192.168.0.2")
            try:
                self.assertTrue(cam.read()[0])
                ctrl.read_status.return_value=status(camera_ready=False,fresh_lock_required=True)
                cam.device_status()
                self.assertFalse(cam.read()[0])
                self.assertFalse(cam.read_fresh(after_frame_id=0,timeout=.01)[0])
            finally:cam.release()

    def test_inflight_frame_never_published_while_control_waits(self):
        ctrl=Mock()
        ctrl.read_status.return_value=status()
        candidate=calcam_http.CapturedJpeg(jpeg(),"snapshot",1,2,"2026-01-01",True,0)
        entered=threading.Event();proceed=threading.Event();control_entered=threading.Event();control_proceed=threading.Event()
        calls=[0]
        def get():
            calls[0]+=1
            if calls[0]>1:
                entered.set();proceed.wait(2)
            return candidate
        def control():
            control_entered.set();control_proceed.wait(2)
            return status()
        ctrl.capture.side_effect=get;ctrl.lock_measurement.side_effect=control
        with patch.object(calcam_capture,"make_controller",return_value=ctrl),patch.object(calcam_capture,"decode_jpeg",return_value=frame()),patch.object(calcam_capture,"camera_available",return_value=True):
            cam=calcam_capture.CalCamStream("192.168.0.2")
            errors=[]
            def run():
                try:cam.lock_measurement()
                except Exception as exc:errors.append(exc)
            worker=threading.Thread(target=run)
            try:
                self.assertTrue(entered.wait(1))
                worker.start()
                self.assertTrue(cam._paused.wait(1))
                before=cam.frame_id
                proceed.set()
                self.assertTrue(control_entered.wait(1))
                self.assertEqual(cam.frame_id,before)
                self.assertFalse(cam.read()[0])
            finally:
                proceed.set();control_proceed.set()
                if worker.ident:worker.join(2)
                cam.release()
            self.assertFalse(errors)

    def test_failed_control_blocks_preview_until_confirmed_lock(self):
        ctrl=Mock()
        ctrl.read_status.return_value=status()
        ctrl.capture.return_value=calcam_http.CapturedJpeg(jpeg(),"snapshot",1,2,"2026-01-01",True,0)
        ctrl.set_control.side_effect=calcam_http.CalCamError("uncertain")
        ctrl.lock_measurement.return_value=status()
        with patch.object(calcam_capture,"make_controller",return_value=ctrl),patch.object(calcam_capture,"decode_jpeg",return_value=frame()),patch.object(calcam_capture,"camera_available",return_value=True):
            cam=calcam_capture.CalCamStream("192.168.0.2")
            try:
                with self.assertRaises(calcam_http.CalCamError):cam.set_control("gain",4)
                n=ctrl.capture.call_count;time.sleep(.12)
                self.assertFalse(cam.read()[0]);self.assertEqual(ctrl.capture.call_count,n)
                ID=cam.frame_id
                cam.lock_measurement()
                self.assertTrue(cam.read_fresh(after_frame_id=ID,timeout=1)[0])
            finally:cam.release()


def sony_packet(payload):
    common=struct.pack("!BBHI",0xff,1,1,0)
    header=struct.pack("!I",0x24356879)+len(payload).to_bytes(3,"big")+b"\x00"+bytes(120)
    return common+header+payload


class _Response:
    def __init__(self,data):self.bio=io.BytesIO(data)
    def read1(self,n):return self.bio.read(n)


class SonyTests(unittest.TestCase):
    def client(self,url="http://192.168.0.2:8080/live"):
        c=sony_camera_client.SonyClient("http://192.168.0.2:8080/sony/camera")
        c._post=Mock(side_effect=lambda m:{"getAvailableApiList":[["startLiveview","stopLiveview"]],"startLiveview":[url],"stopLiveview":[0]}[m])
        c._response=Mock(return_value=contextmanager(lambda: (yield _Response(sony_packet(jpeg())*2)))())
        return c

    def test_same_owned_session_multiple_packets_and_confirmed_stop(self):
        c=self.client()
        self.assertTrue(hasattr(c,"preview_exclusive"))
        with c.preview_exclusive() as read:
            self.assertEqual(read().jpeg,jpeg())
            self.assertEqual(read().jpeg,jpeg())
        self.assertEqual([x.args[0] for x in c._post.call_args_list],["getAvailableApiList","startLiveview","stopLiveview"])
        self.assertEqual(c._response.call_count,1)

    def test_foreign_stream_refused_and_owned_session_stopped(self):
        c=self.client("http://192.168.0.99:8080/live")
        self.assertTrue(hasattr(c,"preview_exclusive"))
        with self.assertRaises(sony_camera_client.SonyCameraError):
            with c.preview_exclusive():pass
        c._response.assert_not_called()
        self.assertEqual(c._post.call_args_list[-1].args[0],"stopLiveview")

    def test_sony_worker_releases_owned_session_without_restarting(self):
        started=[];stopped=[]
        client=Mock()
        from types import SimpleNamespace
        @contextmanager
        def owned():
            started.append(True)
            def read():
                time.sleep(.015)
                return SimpleNamespace(jpeg=jpeg())
            try:yield read
            finally:stopped.append(True)
        client.preview_exclusive=owned
        with patch.object(sony_preview,"SonyClient",return_value=client),patch.object(sony_preview,"camera_available",return_value=True),patch.object(sony_preview,"decode_jpeg",return_value=frame()):
            cam=sony_preview.open_sony_wifi_camera("http://192.168.0.2:8080/sony/camera")
            try:
                self.assertTrue(cam.read_fresh(after_frame_id=0,timeout=1)[0])
            finally:cam.release()
            self.assertFalse(cam.read()[0])
            self.assertFalse(cam.isOpened())
            self.assertEqual((len(started),len(stopped)),(1,1))

    def test_explicit_endpoint_required_no_discovery(self):
        self.assertIsNotNone(sony_preview)
        with self.assertRaises(ValueError):sony_preview.open_sony_wifi_camera()

if __name__=="__main__":
    unittest.main()
