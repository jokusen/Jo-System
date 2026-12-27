import os
import queue
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np
from JoLight import rtsp_capture as rtsp


URL = "rtsp://127.0.0.1:8554/synthetic"


class SyntheticDecoder:
    def __init__(self):
        self.items = queue.Queue()
        self.released = threading.Event()
        self.reading = threading.Event()

    def isOpened(self):
        return True

    def read(self):
        self.reading.set()
        return self.items.get(timeout=2)

    def release(self):
        self.released.set()


class CaptureTests(unittest.TestCase):
    def make_capture(self, decoder, **kwargs):
        cap = rtsp.NetworkCameraCapture(URL, _opener=lambda _: decoder,
                                        reconnects=0, **kwargs)
        self.addCleanup(lambda: (decoder.items.put((False, None)), cap.release(2)))
        return cap

    def test_ui_read_is_nonblocking_and_returns_independent_copy(self):
        decoder = SyntheticDecoder()
        cap = self.make_capture(decoder)
        self.assertTrue(decoder.reading.wait(1))
        self.assertEqual(cap.read(), (False, None))
        raw = np.full((2, 3, 3), 12, dtype=np.uint8)
        decoder.items.put((True, raw))
        self.assertTrue(cap.wait_ready(1))
        ok, image = cap.read()
        self.assertTrue(ok)
        raw[:] = 99
        image[:] = 44
        self.assertTrue(np.all(cap.read()[1] == 12))

    def test_disconnect_invalidates_previous_image(self):
        decoder = SyntheticDecoder()
        cap = self.make_capture(decoder)
        decoder.items.put((True, np.zeros((2, 3, 3), dtype=np.uint8)))
        self.assertTrue(cap.wait_ready(1))
        decoder.items.put((False, None))
        self.assertTrue(decoder.released.wait(1))
        self.assertFalse(cap.wait_ready(0))
        self.assertFalse(cap.isOpened())
        self.assertEqual(cap.read(), (False, None))

    def test_stale_frame_not_ready(self):
        decoder = SyntheticDecoder()
        cap = self.make_capture(decoder, max_age=0.02)
        decoder.items.put((True, np.zeros((2, 3, 3), dtype=np.uint8)))
        self.assertTrue(cap.wait_ready(1))
        time.sleep(0.06)
        self.assertFalse(cap.wait_ready(0))
        self.assertEqual(cap.read(), (False, None))

    def test_close_cannot_publish_frame_returned_after_stop(self):
        decoder = SyntheticDecoder()
        cap = self.make_capture(decoder)
        self.assertTrue(decoder.reading.wait(1))
        self.assertFalse(cap.release(0))
        self.assertEqual(cap.status, "closing")
        decoder.items.put((True, np.zeros((2, 3, 3), dtype=np.uint8)))
        self.assertTrue(cap.release(1))
        self.assertEqual(cap.status, "closed")
        self.assertEqual(cap.read(), (False, None))
        self.assertTrue(decoder.released.is_set())

    def test_reconnect_after_failure_does_not_reuse_frame(self):
        first, second = SyntheticDecoder(), SyntheticDecoder()
        decoders = iter((first, second))
        cap = rtsp.NetworkCameraCapture(URL, _opener=lambda _: next(decoders),
                                        reconnects=1)
        self.addCleanup(lambda: (first.items.put((False,None)), second.items.put((False,None)), cap.release(2)))
        first.items.put((True, np.full((2, 3, 3), 1, dtype=np.uint8)))
        self.assertTrue(cap.wait_ready(1))
        first.items.put((False, None))
        self.assertTrue(second.reading.wait(2))
        self.assertEqual(cap.read(), (False,None))
        second.items.put((True, np.full((2, 3, 3), 2, dtype=np.uint8)))
        self.assertTrue(cap.wait_ready(1))
        self.assertTrue(np.all(cap.read()[1] == 2))

    def test_failed_release_never_reconnects(self):
        class Broken(SyntheticDecoder):
            def release(self):
                self.released.set()
                raise RuntimeError("private URL")
        decoder = Broken()
        calls = []
        def opener(_):
            calls.append(1)
            return decoder
        cap = rtsp.NetworkCameraCapture(URL, _opener=opener, reconnects=2)
        decoder.items.put((False,None))
        self.assertTrue(decoder.released.wait(1))
        cap.release(1)
        self.assertEqual(calls, [1])
        self.assertEqual(cap.status, "cleanup_failed")
        self.assertNotIn("private URL", cap.last_error)

    def test_invalid_frame_is_not_delivered(self):
        decoder = SyntheticDecoder()
        cap = self.make_capture(decoder)
        decoder.items.put((True, np.zeros((0, 0, 3), dtype=np.uint8)))
        self.assertTrue(decoder.released.wait(1))
        self.assertEqual(cap.read(), (False,None))

    def test_reject_unsafe_and_ambiguous_urls(self):
        for url in ("http://127.0.0.1/x", "rtsp://example.com/x",
                    "rtsp://8.8.8.8/x", "rtsp://user:pw@127.0.0.1/x",
                    "rtsp://127.0.0.1:0/x", "rtsp://127.0.0.1/x?token=y",
                    "rtsp://127.0.0.1/x#fragment"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                rtsp.NetworkCameraCapture(url)

    def test_real_opencv_decodes_synthetic_video_into_worker(self):
        import cv2
        with TemporaryDirectory() as folder:
            path = str(Path(folder) / "synthetic.avi")
            writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"),
                                     5, (32, 24))
            self.assertTrue(writer.isOpened())
            try:
                writer.write(np.full((24, 32, 3), 60, dtype=np.uint8))
            finally:
                writer.release()
            proceed = threading.Event()
            decoder = rtsp._open_capture(path)
            self.assertTrue(decoder.isOpened())
            class GatedDecoder:
                read_count = 0
                def isOpened(self):
                    return decoder.isOpened()
                def read(self):
                    self.read_count += 1
                    if self.read_count > 1:
                        proceed.wait(2)
                    return decoder.read()
                def release(self):
                    decoder.release()
            cap = rtsp.NetworkCameraCapture(URL, reconnects=0,
                                             _opener=lambda _: GatedDecoder())
            try:
                self.assertTrue(cap.wait_ready(1))
                ok, image = cap.read()
                self.assertTrue(ok)
                self.assertEqual(image.shape, (24, 32, 3))
                self.assertLess(abs(float(image.mean()) - 60), 3)
            finally:
                proceed.set()
                self.assertTrue(cap.release(2))
            self.assertFalse(decoder.isOpened())

    def test_native_opener_pins_ffmpeg_without_environment_mutation(self):
        from types import SimpleNamespace
        calls = []
        def open_native(*args):
            calls.append((args, os.environ.get("OPENCV_FFMPEG_CAPTURE_OPTIONS")))
            return object()
        backend = SimpleNamespace(CAP_FFMPEG=1900,
                CAP_PROP_OPEN_TIMEOUT_MSEC=53, CAP_PROP_READ_TIMEOUT_MSEC=54,
                VideoCapture=open_native)
        before = os.environ.get("OPENCV_FFMPEG_CAPTURE_OPTIONS")
        with patch.dict("sys.modules", {"cv2": backend}):
            rtsp._open_capture(URL)
        self.assertEqual(calls, [((URL,1900,[53,5000,54,3000]),before)])
        self.assertEqual(os.environ.get("OPENCV_FFMPEG_CAPTURE_OPTIONS"), before)


if __name__ == "__main__":
    unittest.main()
