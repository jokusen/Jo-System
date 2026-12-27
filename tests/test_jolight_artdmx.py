import unittest
from JoLight.artdmx import build_packet
from JoLight.outputs import NullOutput

class ArtDmxTests(unittest.TestCase):
    def test_exact_wire_format(self):
        self.assertEqual(build_packet(b'\x11\x22\x33', 0x1234, 255),
                         b'Art-Net\0\x00\x50\x00\x0e\xff\x00\x34\x12\x00\x04\x11\x22\x33\0')

    def test_invalid_inputs_are_not_silently_truncated_or_wrapped(self):
        for dmx, universe, sequence in ((bytes(513), 0, 1), (b'', -1, 1), (b'', 32768, 1),
                                       (b'', 0, -1), (b'', 0, 256), (b'', True, 1),
                                       (b'', 0, False), ([1, 2], 0, 1)):
            with self.subTest(universe=universe, sequence=sequence, length=len(dmx)):
                with self.assertRaises((ValueError, TypeError)):
                    build_packet(dmx, universe, sequence)

    def test_null_output_snapshots_bytes(self):
        backend=NullOutput()
        self.assertEqual(backend.last, bytes(512))
        frame=bytearray([1, 2])
        backend.send(frame)
        frame[0]=255
        self.assertEqual(backend.last, bytes([1, 2]))

    def test_null_output_rejects_nonframes_and_oversize(self):
        backend=NullOutput()
        for bad in (512, [1, 2], bytes(513)):
            with self.subTest(typ=type(bad)):
                with self.assertRaises((TypeError, ValueError)):
                    backend.send(bad)
                self.assertEqual(backend.last, bytes(512))

    def test_padding_and_boundary_roundtrips(self):
        from JoLight.artdmx import decode_packet
        for n in (0, 1, 2, 3, 511, 512):
            with self.subTest(n=n):
                payload=bytes([0xa5])*n
                packet=decode_packet(build_packet(payload, 32767, 0))
                self.assertEqual(packet.universe, 32767)
                self.assertEqual(packet.sequence, 0)
                self.assertEqual(packet.physical, 0)
                self.assertEqual(packet.data, payload.ljust(max(2, n+(n%2)), b'\0'))

    def test_decode_rejects_malformed_packets(self):
        from JoLight.artdmx import decode_packet
        packet=build_packet(b'\x11\x22', 4, 17)
        malformed=[packet[:17], packet[:-1], packet+b'\0',
                   b'Bad-Net\0'+packet[8:],
                   packet[:8]+b'\x00\x51'+packet[10:],
                   packet[:10]+b'\x00\x0d'+packet[12:],
                   packet[:15]+b'\x80'+packet[16:],
                   packet[:16]+b'\x00\x01'+packet[18:19],
                   packet[:16]+b'\x00\x03'+packet[18:]+b'\0',
                   packet[:16]+b'\x02\x02'+bytes(514)]
        for bad in malformed:
            with self.subTest(length=len(bad)):
                with self.assertRaises(ValueError):
                    decode_packet(bad)

    def test_decode_preserves_physical_input_and_no_payload_in_summary(self):
        from JoLight.artdmx import decode_packet
        packet=bytearray(build_packet(b'\xab\xcd', 1, 8))
        packet[13]=39
        decoded=decode_packet(packet)
        packet[-1]=0
        self.assertEqual(decoded.physical,39)
        self.assertEqual(decoded.data,b'\xab\xcd')
        summary=decoded.summary()
        self.assertEqual(summary["channels"],2)
        self.assertNotIn("data",summary)
        self.assertFalse(summary["hardware_output"])

    def test_virtual_renderer_to_packet_roundtrip(self):
        from JoLight.artdmx import decode_packet
        from JoLight.fixtures import FixturePatch
        from JoLight.models import ShowIntent
        from JoLight.offline_frames import OfflineFrameRenderer
        renderer=OfflineFrameRenderer([FixturePatch("synthetic", "spotone_11", 1)])
        frame=renderer.render_frame(ShowIntent(intensity=.5), 1.0)
        backend=NullOutput()
        backend.send(frame)
        self.assertEqual(len(backend.last),512)
        self.assertEqual(decode_packet(build_packet(backend.last)).data,bytes(frame))

    def test_cli_inspects_only_one_datagram(self):
        import json
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"packet.bin"
            data=build_packet(b'\x11\x22', 4, 17)
            path.write_bytes(data)
            command=[sys.executable,"-B","-m","JoLight.artdmx",str(path)]
            result=subprocess.run(command,capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)["port_address"],4)
            self.assertEqual(path.read_bytes(),data)
            path.write_bytes(data+b'\x00')
            result=subprocess.run(command,capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,2)
            self.assertEqual(result.stdout,"")
