import json
import struct
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from JoLight import sony_camera_client as sony


def packet(kind=1, payload=b"\xff\xd8synthetic\xff\xd9"):
    header = bytearray(128)
    struct.pack_into("!I", header, 0, 0x24356879)
    header[4:7] = len(payload).to_bytes(3, "big")
    return struct.pack("!BBHI", 255, kind, 3, 42) + header + payload


@contextmanager
def camera(*, start=None, stop=None, stream=None, capabilities=None):
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_POST(self):
            doc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, doc, self.client_address[0]))
            method = doc["method"]
            replies = {
                "getAvailableApiList": capabilities if capabilities is not None else
                {"id": 1, "result": [["getAvailableApiList", "startLiveview"]]},
                "startLiveview": start if start is not None else
                {"id": 1, "result": [f"http://127.0.0.1:{self.server.server_port}/live"]},
                "stopLiveview": stop if stop is not None else {"id": 1, "result": [0]},
            }
            data = json.dumps(replies[method]).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def do_GET(self):
            calls.append((self.path, None, self.client_address[0]))
            data = packet() if stream is None else stream
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/sony/camera", calls
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


class SonyClientTests(unittest.TestCase):
    def test_api_list_uses_original_rpc_and_selected_source(self):
        with camera() as (endpoint, calls):
            api = sony.SonyClient(endpoint, source_ip="127.0.0.1")
            self.assertEqual(api.available_apis(), {"getAvailableApiList", "startLiveview"})
            self.assertEqual(calls, [("/sony/camera", {"method": "getAvailableApiList",
                "params": [], "id": 1, "version": "1.0"}, "127.0.0.1")])

    def test_capture_is_single_frame_and_stops(self):
        with camera(stream=packet(2, b"") + packet()) as (endpoint, calls):
            candidate = sony.SonyClient(endpoint).capture_exclusive()
            self.assertEqual(candidate.jpeg, b"\xff\xd8synthetic\xff\xd9")
            self.assertEqual(candidate.sequence, 3)
            self.assertEqual([x[1]["method"] if x[1] else x[0] for x in calls],
                             ["getAvailableApiList", "startLiveview", "/live", "stopLiveview"])

    def test_wrong_host_never_followed_but_start_cleaned_up(self):
        with camera(start={"id": 1, "result": ["http://192.0.2.1:99/live"]}) as (endpoint, calls):
            with self.assertRaises(sony.SonyCameraError):
                sony.SonyClient(endpoint).capture_exclusive()
            self.assertEqual([x[1]["method"] for x in calls],
                             ["getAvailableApiList", "startLiveview", "stopLiveview"])

    def test_malformed_stream_still_stops(self):
        with camera(stream=b"bad") as (endpoint, calls):
            with self.assertRaises(sony.SonyCameraError):
                sony.SonyClient(endpoint).capture_exclusive()
            self.assertEqual(calls[-1][1]["method"], "stopLiveview")

    def test_failed_stop_not_reported_as_success(self):
        with camera(stop={"id": 1, "error": [1, "testing"]}) as (endpoint, calls):
            with self.assertRaisesRegex(sony.SonyCameraError, "cleanup unconfirmed"):
                sony.SonyClient(endpoint).capture_exclusive()
            self.assertEqual(calls[-1][1]["method"], "stopLiveview")

    def test_no_start_when_record_mode_required(self):
        with camera(capabilities={"id": 1, "result": [["startRecMode"]]}) as (endpoint, calls):
            with self.assertRaises(sony.SonyCameraError):
                sony.SonyClient(endpoint).capture_exclusive()
            self.assertEqual(len(calls), 1)

    def test_invalid_api_response(self):
        for invalid in ({"id": 2, "result": [["startLiveview"]]},
                        {"id": 1, "result": ["startLiveview"]},
                        {"id": 1, "result": [[1]]}):
            with self.subTest(invalid=invalid), camera(capabilities=invalid) as (endpoint, calls):
                with self.assertRaises(sony.SonyCameraError):
                    sony.SonyClient(endpoint).available_apis()

    def test_reject_unsafe_endpoint(self):
        for url in ("http://example.invalid/sony/camera",
                    "http://127.0.0.1:0/sony/camera",
                    "http://user@127.0.0.1/sony/camera",
                    "http://127.0.0.1/sony/camera?secret=1",
                    "http://127.0.0.1/other"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                sony.SonyClient(url)

    def test_start_malformed_result_cleanup(self):
        with camera(start={"id": 1, "result": []}) as (endpoint, calls):
            with self.assertRaises(sony.SonyCameraError):
                sony.SonyClient(endpoint).capture_exclusive()
            self.assertEqual(calls[-1][1]["method"], "stopLiveview")


if __name__ == "__main__":
    unittest.main()
