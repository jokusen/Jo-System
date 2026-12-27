import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from JoLight.sony_liveview import (SonyCameraError, LIVEVIEW_START_CODE,
                                   read_packet, inspect_capture, _read_liveview_packet)

JPEG=b"\xff\xd8synthetic\xff\xd9"

def packet(kind=1,payload=JPEG,padding=b"",seq=7,stamp=1234,
           count=0,size=0,declared=None):
    common=struct.pack("!BBHI",0xff,kind,seq,stamp)
    header=bytearray(128)
    struct.pack_into("!I",header,0,LIVEVIEW_START_CODE)
    header[4:7]=(len(payload) if declared is None else declared).to_bytes(3,"big")
    header[7]=len(padding)
    struct.pack_into("!HH",header,10,count,size)
    return common+bytes(header)+payload+padding

class SonyLiveviewTests(unittest.TestCase):
    def test_extract_original_jpeg_and_padding(self):
        s=io.BytesIO(packet(padding=b"\x00\x00"))
        self.assertEqual(_read_liveview_packet(s),JPEG)
        self.assertIsNone(read_packet(s))

    def test_info_then_image(self):
        s=io.BytesIO(packet(2,b"abcd",count=2,size=2)+packet(seq=8))
        first=read_packet(s)
        self.assertEqual(first.kind,2)
        self.assertEqual(first.frame_info_count,2)
        self.assertIsNone(first.jpeg)
        self.assertEqual(read_packet(s).jpeg,JPEG)

    def test_partial_read(self):
        class SmallReads(io.BytesIO):
            def read(self,n=-1):
                return super().read(min(n,3))
        self.assertEqual(read_packet(SmallReads(packet())).jpeg,JPEG)

    def test_bad_headers_and_unknown_type(self):
        bad=bytearray(packet());bad[0]=0
        bad2=bytearray(packet());bad2[8]=0
        for data in (bad,bad2,packet(7,b"abc")):
            with self.assertRaises(SonyCameraError):read_packet(io.BytesIO(data))

    def test_reject_invalid_jpeg(self):
        for data in (b"",b"abc",b"\xff\xd8abc",JPEG+b"x"):
            with self.assertRaises(SonyCameraError):read_packet(io.BytesIO(packet(payload=data)))

    def test_reject_truncation(self):
        data=packet(padding=b"123")
        for cut in (1,8,100,len(data)-1):
            with self.assertRaises(SonyCameraError):read_packet(io.BytesIO(data[:cut]))

    def test_reject_huge_and_conflicting_size(self):
        for data in (packet(declared=0xffffff),packet(2,b"",count=65535,size=65535),
                     packet(2,b"abcd",count=2,size=2,declared=5)):
            with self.assertRaises(SonyCameraError):read_packet(io.BytesIO(data))

    def test_report_and_sequence_wrap(self):
        report=inspect_capture(io.BytesIO(packet(seq=65535)+packet(seq=0)+packet(seq=2)))
        self.assertEqual(report["jpeg_packets"],3)
        self.assertEqual(report["sequence_discontinuities"],1)
        self.assertEqual(report["jpeg_marker_bytes"],3*len(JPEG))
        self.assertFalse(report["images_decoded"])
        self.assertFalse(report["live_capture_verified"])
        self.assertNotIn("synthetic",json.dumps(report))

    def test_empty_and_info_only(self):
        self.assertFalse(inspect_capture(io.BytesIO(b""))["has_jpeg"])
        self.assertFalse(inspect_capture(io.BytesIO(packet(2,b"ab",count=1,size=2)))["has_jpeg"])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"capture.bin";p.write_bytes(packet())
            r=subprocess.run([sys.executable,"-B","-m","JoLight.sony_liveview",str(p)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(json.loads(r.stdout)["jpeg_packets"],1)
            p.write_bytes(packet()[:-1])
            r=subprocess.run([sys.executable,"-B","-m","JoLight.sony_liveview",str(p)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
