#!/usr/bin/env python3
"""Non-destructive JoLight CalCam bench/smoke test.

Uses only the Python standard library. It validates the HTTP/API contract,
finite JPEG capture, dedicated MJPEG stream concurrency and cleanup, UDP
protocol response, Preview/Research switching, AUTO/LOCK behavior, the exact
JoLight manual-control aliases, malformed-control rejection, and slow-client
isolation.

The script never flashes firmware, erases flash, changes eFuses, or writes
Wi-Fi credentials. At exit it best-effort restores Preview + AUTO.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import http.client
import ipaddress
import json
import socket
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

PROTOCOL = "jolight-calcam-v1"
DISCOVERY_PORT = 38741
DISCOVERY_REQUEST = b"JOLIGHT_CALCAM_DISCOVER_V1"
JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"
KNOWN_SENSORS = {"OV2640", "OV3660", "OV5640"}
PARALLEL_HTTP_WORKERS = 6


class BenchFailure(RuntimeError):
    pass


@dataclass
class Result:
    name: str
    ok: bool
    detail: str


class Bench:
    def __init__(self, host: str, timeout: float, stream_frames: int) -> None:
        self.host = host
        self.timeout = timeout
        self.stream_frames = max(3, stream_frames)
        self.results: list[Result] = []
        self.initial_status: dict[str, Any] | None = None
        self.final_status: dict[str, Any] | None = None

    def record(self, name: str, ok: bool, detail: str) -> None:
        self.results.append(Result(name, ok, detail))
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {name}: {detail}", flush=True)
        if not ok:
            raise BenchFailure(f"{name}: {detail}")

    def request(
        self,
        method: str,
        path: str,
        *,
        port: int = 80,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection(self.host, port, timeout=self.timeout)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            data = response.read()
            response_headers = {k.lower(): v for k, v in response.getheaders()}
            return response.status, response_headers, data
        finally:
            conn.close()

    def json_request(self, method: str, path: str, *, port: int = 80) -> dict[str, Any]:
        status, headers, data = self.request(method, path, port=port)
        if status < 200 or status >= 300:
            raise BenchFailure(f"HTTP {status} for {method} {path}: {data[:200]!r}")
        content_type = headers.get("content-type", "")
        if "application/json" not in content_type:
            raise BenchFailure(f"Unexpected content-type for {path}: {content_type!r}")
        try:
            doc = json.loads(data.decode("utf-8"))
        except Exception as exc:
            raise BenchFailure(f"Invalid JSON from {path}: {exc}") from exc
        if not isinstance(doc, dict):
            raise BenchFailure(f"JSON from {path} is not an object")
        return doc

    def expect_http_error(self, method: str, path: str, expected: int, label: str) -> None:
        status, headers, data = self.request(method, path)
        content_type = headers.get("content-type", "")
        ok = status == expected and "application/json" in content_type
        detail = f"HTTP {status}, expected={expected}, body={data[:120]!r}"
        self.record(label, ok, detail)

    def get_status(self) -> dict[str, Any]:
        return self.json_request("GET", "/api/v1/status")

    def check_status(self, label: str) -> dict[str, Any]:
        doc = self.get_status()
        protocol = doc.get("protocol")
        ready = bool(doc.get("camera_ready"))
        sensor = str(doc.get("sensor_name") or "unknown")
        stream_port = doc.get("stream_port")
        try:
            stream_port_int = int(stream_port)
        except (TypeError, ValueError):
            stream_port_int = 0
        ok = (
            protocol == PROTOCOL
            and ready
            and sensor in KNOWN_SENSORS
            and 1 <= stream_port_int <= 65535
        )
        detail = (
            f"protocol={protocol!r}, ready={ready}, sensor={sensor}, "
            f"fw={doc.get('fw')}, stream_port={stream_port_int}"
        )
        self.record(label, ok, detail)
        return doc

    def capture_jpeg(self, label: str) -> bytes:
        status, headers, data = self.request("GET", "/capture.jpg")
        content_type = headers.get("content-type", "")
        ok = (
            status == 200
            and "image/jpeg" in content_type
            and len(data) >= 128
            and data.startswith(JPEG_SOI)
            and data.endswith(JPEG_EOI)
        )
        self.record(label, ok, f"HTTP {status}, {len(data)} bytes, type={content_type!r}")
        return data

    def discovery_unicast(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(self.timeout)
            sock.sendto(DISCOVERY_REQUEST, (self.host, DISCOVERY_PORT))
            data, peer = sock.recvfrom(2048)
            doc = json.loads(data.decode("utf-8"))
            advertised = str(doc.get("ip") or "")
            address = ipaddress.ip_address(advertised)
            expected = {peer[0]}
            expected.update(info[4][0] for info in socket.getaddrinfo(
                self.host, None, family=socket.AF_INET, type=socket.SOCK_DGRAM
            ))
            ok = (
                doc.get("protocol") == PROTOCOL
                and not address.is_unspecified
                and not address.is_multicast
                and advertised in expected
            )
            self.record(
                "UDP discovery",
                ok,
                f"reply from {peer[0]} model={doc.get('model')} fw={doc.get('fw')} ip={doc.get('ip')}",
            )
        except Exception as exc:
            self.record("UDP discovery", False, str(exc))
        finally:
            sock.close()

    @staticmethod
    def _extract_jpegs(buf: bytearray) -> int:
        count = 0
        while True:
            start = buf.find(JPEG_SOI)
            if start < 0:
                if len(buf) > 2_000_000:
                    del buf[:-2]
                return count
            if start > 0:
                del buf[:start]
            end = buf.find(JPEG_EOI, 2)
            if end < 0:
                if len(buf) > 2_000_000:
                    del buf[:2]
                return count
            del buf[: end + 2]
            count += 1

    def stream_concurrency(self, stream_port: int) -> None:
        if stream_port == 80:
            # Port 80 truthfully advertises the finite snapshot fallback when
            # the optional dedicated MJPEG server could not be started.
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=PARALLEL_HTTP_WORKERS
            ) as pool:
                jobs = [pool.submit(self.capture_jpeg, f"Snapshot fallback #{i}")
                        for i in range(1, PARALLEL_HTTP_WORKERS + 1)]
                outcomes = [job.result(timeout=self.timeout * 3) for job in jobs]
            self.record("Advertised snapshot fallback", len(outcomes) == PARALLEL_HTTP_WORKERS,
                        f"port=80, {len(outcomes)}/{PARALLEL_HTTP_WORKERS} JPEG captures")
            return

        first_frame = threading.Event()
        stop = threading.Event()
        errors: list[str] = []
        state = {"frames": 0, "content_type": ""}
        holder: dict[str, Any] = {}

        def worker() -> None:
            conn = http.client.HTTPConnection(self.host, stream_port, timeout=self.timeout)
            holder["conn"] = conn
            try:
                conn.request("GET", "/stream")
                response = conn.getresponse()
                state["content_type"] = response.getheader("Content-Type", "")
                if response.status != 200:
                    raise BenchFailure(f"stream HTTP {response.status}")
                if "multipart/x-mixed-replace" not in state["content_type"]:
                    raise BenchFailure(f"stream content-type {state['content_type']!r}")
                if conn.sock is not None:
                    conn.sock.settimeout(1.0)
                buf = bytearray()
                deadline = time.monotonic() + max(8.0, self.timeout * 4)
                while not stop.is_set() and time.monotonic() < deadline:
                    try:
                        chunk = response.read(4096)
                    except socket.timeout:
                        continue
                    if not chunk:
                        raise BenchFailure("stream ended before requested frames")
                    buf.extend(chunk)
                    found = self._extract_jpegs(buf)
                    if found:
                        state["frames"] += found
                        first_frame.set()
                    if state["frames"] >= self.stream_frames:
                        while not stop.is_set() and time.monotonic() < deadline:
                            time.sleep(0.05)
                        return
                if not stop.is_set() and state["frames"] < self.stream_frames:
                    raise BenchFailure(f"only {state['frames']} frames before stream deadline")
            except Exception as exc:
                if not stop.is_set():
                    errors.append(str(exc))
            finally:
                conn.close()

        thread = threading.Thread(target=worker, name="CalCam-bench-stream", daemon=True)
        thread.start()
        if not first_frame.wait(timeout=max(5.0, self.timeout * 2)):
            stop.set()
            conn = holder.get("conn")
            if conn is not None:
                conn.close()
            thread.join(timeout=2.0)
            detail = errors[0] if errors else "no MJPEG frame received"
            self.record("MJPEG first frame", False, detail)
            return

        self.record("MJPEG first frame", True, f"port={stream_port}, type={state['content_type']!r}")

        # Keep six requests genuinely concurrent while processing the complete
        # 20-status/10-capture workload. This stays below the server's seven
        # admitted control sockets and still exercises mixed parallel load.
        start = threading.Event()

        def status_request(index: int) -> str:
            start.wait()
            doc = self.get_status()
            if doc.get("protocol") != PROTOCOL or not bool(doc.get("camera_ready")):
                raise BenchFailure(f"status #{index} invalid: {doc!r}")
            return f"#{index} frames={doc.get('frames_captured')}"

        def capture_request(index: int) -> str:
            start.wait()
            status, headers, data = self.request("GET", "/capture.jpg")
            if not (status == 200 and "image/jpeg" in headers.get("content-type", "")
                    and len(data) >= 128 and data.startswith(JPEG_SOI) and data.endswith(JPEG_EOI)):
                raise BenchFailure(f"capture #{index} invalid: HTTP {status}, {len(data)} bytes")
            return f"#{index} bytes={len(data)}"

        jobs: list[concurrent.futures.Future[str]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=PARALLEL_HTTP_WORKERS) as pool:
            jobs.extend(pool.submit(status_request, i) for i in range(1, 21))
            jobs.extend(pool.submit(capture_request, i) for i in range(1, 11))
            start.set()
            outcomes = [job.result(timeout=self.timeout * 3) for job in jobs]
        self.record("Parallel HTTP during stream", len(outcomes) == 30,
                    "20/20 status and 10/10 valid JPEG captures")

        deadline = time.monotonic() + max(5.0, self.timeout * 2)
        while state["frames"] < self.stream_frames and time.monotonic() < deadline and not errors:
            time.sleep(0.05)
        self.record(
            "MJPEG frame run",
            not errors and state["frames"] >= self.stream_frames,
            f"received={state['frames']} target={self.stream_frames}" + (f" error={errors[0]}" if errors else ""),
        )

        # Abrupt client close on purpose; server must clean up and keep port 80 alive.
        stop.set()
        conn = holder.get("conn")
        if conn is not None:
            conn.close()
        thread.join(timeout=2.0)
        time.sleep(0.15)
        self.check_status("Status after stream disconnect")
        self.capture_jpeg("Capture after stream disconnect")

    def slow_client_isolation(self, stream_port: int) -> None:
        """Open MJPEG but deliberately stop reading it while control port is used."""
        if stream_port == 80:
            self.capture_jpeg("Snapshot fallback remains available")
            return
        conn = http.client.HTTPConnection(self.host, stream_port, timeout=self.timeout)
        try:
            conn.request("GET", "/stream")
            response = conn.getresponse()
            content_type = response.getheader("Content-Type", "")
            self.record(
                "Slow-client stream open",
                response.status == 200 and "multipart/x-mixed-replace" in content_type,
                f"HTTP {response.status}, type={content_type!r}",
            )
            # Do not consume the response body. Give the camera time to queue/send
            # data to a client that is not draining the TCP receive buffer.
            time.sleep(2.0)
            doc = self.get_status()
            self.record(
                "Status with non-reading stream client",
                doc.get("protocol") == PROTOCOL and bool(doc.get("camera_ready")),
                f"frames_captured={doc.get('frames_captured')} drops={doc.get('frames_dropped')}",
            )
            self.capture_jpeg("Capture with non-reading stream client")
        finally:
            conn.close()
        time.sleep(0.15)
        self.check_status("Status after slow-client close")

    def set_control(self, var: str, value: str) -> dict[str, Any]:
        query = urlencode({"var": var, "val": value})
        return self.json_request("GET", f"/api/v1/control?{query}")

    def post_mode(self, path: str) -> dict[str, Any]:
        return self.json_request("POST", path)

    def controls(self) -> None:
        auto = self.post_mode("/api/v1/calbox/auto")
        auto_ok = all(bool(auto.get(k)) for k in ("aec", "agc", "awb", "awb_gain"))
        self.record("AUTO enable", auto_ok, f"aec={auto.get('aec')} agc={auto.get('agc')} "
                    f"awb={auto.get('awb')} awb_gain={auto.get('awb_gain')}")
        time.sleep(1.0)

        locked = self.post_mode("/api/v1/calbox/lock")
        lock_ok = all(not bool(locked.get(k, 1)) for k in ("aec", "agc", "awb", "awb_gain"))
        self.record(
            "AUTO lock",
            lock_ok,
            f"aec={locked.get('aec')} agc={locked.get('agc')} awb={locked.get('awb')} "
            f"awb_gain={locked.get('awb_gain')} "
            f"aec_value={locked.get('aec_value', locked.get('exposure'))} "
            f"agc_gain={locked.get('agc_gain', locked.get('gain'))}",
        )

        locked_status = self.get_status()
        aliases_ok = (
            "aec_value" in locked_status
            and "agc_gain" in locked_status
            and "exposure" in locked_status
            and "gain" in locked_status
            and int(locked_status["aec_value"]) == int(locked_status["exposure"])
            and int(locked_status["agc_gain"]) == int(locked_status["gain"])
        )
        self.record(
            "JoLight sensor aliases",
            aliases_ok,
            f"aec_value={locked_status.get('aec_value')} exposure={locked_status.get('exposure')} "
            f"agc_gain={locked_status.get('agc_gain')} gain={locked_status.get('gain')}",
        )
        # AUTO readback fields on OV3660 are not guaranteed to be the live
        # values selected by AEC/AGC. Never write them back during acceptance:
        # doing so would replace the exposure that LOCK is intended to freeze.

        self.expect_http_error(
            "GET",
            "/api/v1/control?var=aec&val=not-a-number",
            400,
            "Malformed numeric control rejected",
        )
        self.capture_jpeg("Capture while locked")

        self.set_control("mode", "research")
        research = self.get_status()
        research_ok = (
            research.get("mode") == "research"
            and int(research.get("width", 0)) == 800
            and int(research.get("height", 0)) == 600
        )
        self.record("Research mode", research_ok, f"mode={research.get('mode')} size={research.get('width')}x{research.get('height')}")
        self.capture_jpeg("Research capture")

        self.expect_http_error(
            "GET",
            "/api/v1/control?var=mode&val=definitely-invalid",
            400,
            "Invalid mode rejected",
        )
        after_bad_mode = self.get_status()
        self.record(
            "Invalid mode preserves state",
            after_bad_mode.get("mode") == "research",
            f"mode={after_bad_mode.get('mode')} size={after_bad_mode.get('width')}x{after_bad_mode.get('height')}",
        )

        self.set_control("mode", "preview")
        preview = self.get_status()
        preview_ok = (
            preview.get("mode") == "preview"
            and int(preview.get("width", 0)) == 640
            and int(preview.get("height", 0)) == 480
        )
        self.record("Preview restore", preview_ok, f"mode={preview.get('mode')} size={preview.get('width')}x{preview.get('height')}")
        restored = self.post_mode("/api/v1/calbox/auto")
        restored_ok = all(bool(restored.get(k)) for k in ("aec", "agc", "awb", "awb_gain"))
        self.record("AUTO restore", restored_ok, "preview left with sensor automatics enabled")

    def best_effort_restore(self) -> None:
        try:
            self.set_control("mode", "preview")
        except Exception:
            pass
        try:
            self.post_mode("/api/v1/calbox/auto")
        except Exception:
            pass

    @staticmethod
    def _counter(doc: dict[str, Any], key: str) -> int:
        try:
            return int(doc.get(key, 0))
        except (TypeError, ValueError):
            return 0

    def run(self, controls: bool) -> int:
        try:
            self.initial_status = self.check_status("Initial status")
            self.capture_jpeg("Initial capture")
            self.discovery_unicast()
            stream_port = int(self.initial_status.get("stream_port", 81))
            self.stream_concurrency(stream_port)
            self.slow_client_isolation(stream_port)
            if controls:
                self.controls()
            self.final_status = self.check_status("Final status")

            initial_failures = self._counter(self.initial_status, "capture_failures")
            final_failures = self._counter(self.final_status, "capture_failures")
            initial_recoveries = self._counter(self.initial_status, "camera_recoveries")
            final_recoveries = self._counter(self.final_status, "camera_recoveries")
            initial_drops = self._counter(self.initial_status, "frames_dropped")
            final_drops = self._counter(self.final_status, "frames_dropped")
            initial_stale = self._counter(self.initial_status, "stale_frames_discarded")
            final_stale = self._counter(self.final_status, "stale_frames_discarded")
            initial_error = str(self.initial_status.get("last_camera_error", ""))
            final_error = str(self.final_status.get("last_camera_error", ""))
            failure_delta = final_failures - initial_failures
            recovery_delta = final_recoveries - initial_recoveries
            self.record(
                "No new camera failures",
                failure_delta == 0 and recovery_delta == 0
                and initial_drops == 0 and final_drops == 0
                and initial_error == "none" and final_error == "none",
                f"capture_failures {initial_failures}->{final_failures} (delta={failure_delta}), "
                f"camera_recoveries {initial_recoveries}->{final_recoveries} (delta={recovery_delta}), "
                f"frames_dropped {initial_drops}->{final_drops}, "
                f"stale_frames_discarded {initial_stale}->{final_stale} (intentional), "
                f"last_camera_error {initial_error!r}->{final_error!r}",
            )
        except (BenchFailure, OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"\nBENCH FAILED: {exc}", file=sys.stderr, flush=True)
            self.best_effort_restore()
            return 1
        except KeyboardInterrupt:
            print("\nBench interrupted by user.", file=sys.stderr, flush=True)
            self.best_effort_restore()
            return 130
        finally:
            if controls:
                self.best_effort_restore()

        print("\nCALCAM BENCH PASSED", flush=True)
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="JoLight CalCam non-destructive bench test")
    parser.add_argument("--host", default="192.168.4.1", help="CalCam IP/host (default: 192.168.4.1)")
    parser.add_argument("--timeout", type=float, default=3.0, help="Network timeout seconds")
    parser.add_argument("--stream-frames", type=int, default=20, help="MJPEG frames required")
    parser.add_argument("--no-controls", action="store_true", help="Skip AUTO/LOCK and Preview/Research control tests")
    args = parser.parse_args()
    print(f"JoLight CalCam bench test -> {args.host}", flush=True)
    print("No flash erase/eFuse/Wi-Fi credential operations are performed.\n", flush=True)
    return Bench(args.host, args.timeout, args.stream_frames).run(not args.no_controls)


if __name__ == "__main__":
    raise SystemExit(main())
