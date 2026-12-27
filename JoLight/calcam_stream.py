"""Offline CalCam image framing, extracted from the existing stream reader.

Only marker-bounded JPEG candidates are extracted; no decoding, networking,
camera controls, device identity checks or physical observations.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from dataclasses import dataclass

SOI = b"\xff\xd8"
MAX_JPEG_BYTES = 2 * 1024 * 1024
MAX_CHUNK = 64 * 1024
MAX_RECORDING = 128 * 1024 * 1024
SOF = frozenset((0xc0, 0xc1, 0xc2))
SEGMENTS = SOF | frozenset((0xc4, 0xda, 0xdb, 0xdd, 0xfe)) | frozenset(range(0xe0, 0xf0))


@dataclass(frozen=True)
class ImageRoute:
    port: int
    path: str
    transport: str


def image_route(status: dict) -> ImageRoute:
    """Select the original snapshot fallback or dedicated stream from copied status."""
    if type(status) is not dict or status.get("protocol") != "jolight-calcam-v1":
        raise ValueError("not a CalCam status")
    port = status.get("stream_port", 80)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("invalid advertised stream port")
    return (ImageRoute(80, "/capture.jpg", "snapshot") if port == 80
            else ImageRoute(port, "/stream", "mjpeg"))


class JpegStreamParser:
    """Incrementally split raw JPEG/MJPEG byte streams, ignoring interframe bytes.

    Original CalCam framing used SOI/EOI searches, a 128-byte minimum and a
    2 MiB maximum. Segment lengths and entropy escaping now distinguish embedded
    marker bytes from actual frame boundaries. Common Huffman DCT JPEG modes
    only; marker structure does not prove a decodable image.
    """
    def __init__(self, max_jpeg_bytes: int = MAX_JPEG_BYTES):
        if type(max_jpeg_bytes) is not int or not 128 <= max_jpeg_bytes <= MAX_JPEG_BYTES:
            raise ValueError("invalid JPEG size limit")
        self.max_jpeg_bytes = max_jpeg_bytes
        self.candidate_frames = 0
        self.malformed_jpeg_frames = 0
        self.trailing_incomplete = False
        self._closed = False
        self._buf = bytearray()
        self._phase = "seek"
        self._pos = 0
        self._seen_sof = False
        self._seen_scan = False

    @property
    def buffered_bytes(self) -> int:
        return len(self._buf)

    def _reset(self, consumed: int) -> None:
        del self._buf[:consumed]
        self._phase = "seek"
        self._pos = 0
        self._seen_sof = self._seen_scan = False

    def _reject(self, consumed: int) -> None:
        self.malformed_jpeg_frames += 1
        self._reset(max(2, consumed))

    def feed(self, chunk: bytes | bytearray) -> tuple[bytes, ...]:
        if self._closed:
            raise ValueError("parser is finished")
        if type(chunk) not in (bytes, bytearray) or len(chunk) > MAX_CHUNK:
            raise ValueError("expected bounded binary chunk")
        self._buf.extend(chunk)
        frames = []
        buf = self._buf
        while True:
            if self._phase == "seek":
                start = buf.find(SOI)
                if start < 0:
                    # Preserve a split SOI prefix, not unbounded MIME/noise data.
                    keep = 1 if buf.endswith(b"\xff") else 0
                    del buf[:len(buf) - keep]
                    break
                del buf[:start]
                self._phase, self._pos = "header", 2

            pos = self._pos
            if self._phase == "entropy":
                pos = buf.find(b"\xff", pos)
                if pos < 0:
                    self._pos = len(buf)
                    if len(buf) > self.max_jpeg_bytes:
                        self._reject(self.max_jpeg_bytes)
                        continue
                    break
            if pos >= self.max_jpeg_bytes:
                self._reject(min(pos, len(buf)))
                continue
            if pos == len(buf):
                break
            if buf[pos] != 0xff:
                self._reject(pos)
                continue
            # Multiple marker prefix bytes are fill, including across chunks.
            while pos + 1 < len(buf) and buf[pos + 1] == 0xff:
                pos += 1
            if pos >= self.max_jpeg_bytes:
                self._reject(pos)
                continue
            if pos + 1 >= len(buf):
                self._pos = pos
                break
            marker = buf[pos + 1]
            end = pos + 2
            if marker == 0xd8:
                # A nested real SOI outside a length-delimited segment means
                # the current candidate was truncated.
                self._reject(pos)
                continue
            if end > self.max_jpeg_bytes:
                self._reject(pos)
                continue
            if marker == 0xd9:
                if self._seen_sof and self._seen_scan and end >= 128:
                    frames.append(bytes(buf[:end]))
                    self.candidate_frames += 1
                    self._reset(end)
                else:
                    self._reject(end)
                continue
            if self._phase == "entropy" and (marker == 0 or 0xd0 <= marker <= 0xd7):
                self._pos = end
                continue
            if marker not in SEGMENTS:
                self._reject(pos)
                continue
            if end + 2 > len(buf):
                self._pos = pos
                if end + 2 > self.max_jpeg_bytes:
                    self._reject(pos)
                    continue
                break
            length = int.from_bytes(buf[end:end + 2], "big")
            segment_end = end + length
            if length < 2 or segment_end > self.max_jpeg_bytes:
                self._reject(pos)
                continue
            if segment_end > len(buf):
                self._pos = pos
                break
            if marker in SOF:
                self._seen_sof = True
            if marker == 0xda:
                if not self._seen_sof:
                    self._reject(pos)
                    continue
                self._seen_scan = True
                self._phase = "entropy"
            else:
                self._phase = "header"
            self._pos = segment_end
        return tuple(frames)

    def finish(self) -> None:
        if not self._closed:
            self.trailing_incomplete = self._phase != "seek"
            if self.trailing_incomplete:
                self.malformed_jpeg_frames += 1
            self._reset(len(self._buf))
            self._closed = True

    def summary(self) -> dict:
        return {
            "candidate_frames": self.candidate_frames,
            "malformed_jpeg_frames": self.malformed_jpeg_frames,
            "trailing_incomplete": self.trailing_incomplete,
            "image_decoded": False,
            "live_capture_verified": False,
        }


def main(argv: list[str] | None = None) -> int:
    arg = argparse.ArgumentParser(description="Inspect a private saved CalCam byte stream")
    arg.add_argument("recording")
    args = arg.parse_args(argv)
    try:
        # Accept an explicitly selected regular file only, not a live stream.
        fd = os.open(args.recording, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_RECORDING:
                raise ValueError("invalid recording")
            parser = JpegStreamParser()
            total = 0
            while chunk := stream.read(4096):
                total += len(chunk)
                if total > MAX_RECORDING:
                    raise ValueError("recording too large")
                parser.feed(chunk)
            parser.finish()
        print(json.dumps(parser.summary(), sort_keys=True))
    except (OSError, ValueError):
        print("Invalid or unavailable CalCam recording", file=sys.stderr)
        return 2
    return 0 if parser.candidate_frames else 2


if __name__ == "__main__":
    raise SystemExit(main())
