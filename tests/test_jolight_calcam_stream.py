import unittest
from JoLight.calcam_stream import JpegStreamParser


def segment(marker, data):
    return bytes((255, marker))+(len(data)+2).to_bytes(2,"big")+data


def candidate(payload=b'x'*160, embedded=b''):
    # Marker layout only: deliberately not asserted to be decodable image data.
    return (b'\xff\xd8'+segment(0xe1, b'example\0'+embedded)
            +segment(0xc0,b'\x08\x00\x10\x00\x10\x01\x01\x11\x00')
            +segment(0xda,b'\x01\x01\x00\x00\x3f\x00')+payload+b'\xff\xd9')


class StreamTests(unittest.TestCase):
    def test_embedded_soi_eoi_in_app_segment_does_not_replace_frame(self):
        outer=candidate(embedded=candidate(b'inner'*32))
        parser=JpegStreamParser()
        self.assertEqual(parser.feed(outer),(outer,))
        self.assertEqual(parser.malformed_jpeg_frames,0)

    def test_concatenated_and_split_frames_with_stuffed_and_restart_bytes(self):
        first=candidate(b'x'*160+b'\xff\x00\xd8\xff\xd0')
        second=candidate(b'y'*160)
        raw=b'--fake-boundary\r\n'+first+b'\r\n--fake-boundary\r\n'+second
        for stride in (1,7,128,4096):
            with self.subTest(stride=stride):
                parser=JpegStreamParser()
                frames=[]
                for pos in range(0,len(raw),stride):
                    frames.extend(parser.feed(raw[pos:pos+stride]))
                self.assertEqual(frames,[first,second])
                self.assertEqual(parser.malformed_jpeg_frames,0)

    def test_truncated_scan_before_new_soi_recovers(self):
        first=candidate()[:-2]
        new=candidate(b'y'*160)
        parser=JpegStreamParser()
        self.assertEqual(parser.feed(first+new),(new,))
        self.assertEqual(parser.malformed_jpeg_frames,1)

    def test_oversize_and_malformed_recovered(self):
        parser=JpegStreamParser(max_jpeg_bytes=512)
        good=candidate()
        bad=candidate(b'X'*800)
        self.assertEqual(parser.feed(bad+good),(good,))
        self.assertEqual(parser.malformed_jpeg_frames,1)
        self.assertEqual(parser.feed(b'\xff\xd8\xff\xe0\x00\x01'+good),(good,))
        self.assertEqual(parser.malformed_jpeg_frames,2)

    def test_does_not_accept_marker_only_or_missing_scan(self):
        parser=JpegStreamParser()
        malformed=b'\xff\xd8'+segment(0xe0,b'X'*160)+b'\xff\xd9'
        self.assertEqual(parser.feed(malformed),())
        self.assertEqual(parser.malformed_jpeg_frames,1)

    def test_synthetic_decodable_baseline_and_progressive_files(self):
        import base64
        images = [base64.b64decode(value) for value in (
            '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBQYFBAYGBQYHBwYIChAKCgkJChQODwwQFxQYGBcUFhYaHSUfGhsjHBYWICwgIyYnKSopGR8tMC0oMCUoKSj/2wBDAQcHBwoIChMKChMoGhYaKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCj/wAARCAAQABADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDyDRNK/tPzv33leXt/g3Zzn3HpRrelf2Z5P77zfM3fwbcYx7n1o0TVf7M879z5vmbf49uMZ9j60a3qv9p+T+58ry938e7Ocew9K9r/AIUP7Q/6cf8Abv8AL9+/9WNv+E3+zf8Ap/8A9vfzf+A/D/Vz/9k=',
            '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBQYFBAYGBQYHBwYIChAKCgkJChQODwwQFxQYGBcUFhYaHSUfGhsjHBYWICwgIyYnKSopGR8tMC0oMCUoKSj/2wBDAQcHBwoIChMKChMoGhYaKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCj/wgARCAAQABADASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAb/xAAVAQEBAAAAAAAAAAAAAAAAAAACBP/aAAwDAQACEAMQAAABjxa//8QAFhABAQEAAAAAAAAAAAAAAAAAAwAT/9oACAEBAAEFAhLSYs4VzmXS/8QAGxEAAAcBAAAAAAAAAAAAAAAAABQkMVFigZH/2gAIAQMBAT8BTFr7PGH/xAAZEQABBQAAAAAAAAAAAAAAAAAAFCRRYoH/2gAIAQIBAT8BcKKZB//EABcQAAMBAAAAAAAAAAAAAAAAAAABESH/2gAIAQEABj8CeyC20eWiyQ//xAAXEAADAQAAAAAAAAAAAAAAAAAAEUFx/9oACAEBAAE/IcuRm3IjLlRtys//2gAMAwEAAgADAAAAEPP/xAAWEQEBAQAAAAAAAAAAAAAAAADwADH/2gAIAQMBAT8QEDb/xAAYEQACAwAAAAAAAAAAAAAAAAAA8BEx8f/aAAgBAgEBPxBOlsH/xAAZEAABBQAAAAAAAAAAAAAAAAARAAFRYdH/2gAIAQEAAT8Q3kibaFnJAW8rOSBp5W8kRTQv/9k=',
        )]
        parser=JpegStreamParser()
        raw=b'--example\r\n'+images[0]+b'\r\n--example\r\n'+images[1]
        frames=[]
        for i in range(0,len(raw),13):
            frames.extend(parser.feed(raw[i:i+13]))
        parser.finish()
        self.assertEqual(frames,images)
        self.assertEqual(parser.summary()["candidate_frames"],2)
        self.assertFalse(parser.summary()["image_decoded"])

    def test_bounded_noise_and_finish_incomplete_once(self):
        parser=JpegStreamParser(max_jpeg_bytes=512)
        for _ in range(8):
            self.assertEqual(parser.feed(b'x'*4096),())
            self.assertEqual(parser.buffered_bytes,0)
        self.assertEqual(parser.feed(candidate()[:-1]),())
        parser.finish()
        parser.finish()
        self.assertTrue(parser.trailing_incomplete)
        self.assertEqual(parser.malformed_jpeg_frames,1)
        self.assertEqual(parser.buffered_bytes,0)
        with self.assertRaises(ValueError):
            parser.feed(b'')

    def test_status_uses_advertised_transport_not_guessed_port(self):
        from JoLight.calcam_stream import image_route
        status={"protocol":"jolight-calcam-v1"}
        self.assertEqual(image_route(status).path,"/capture.jpg")
        self.assertEqual(image_route({**status,"stream_port":81}).transport,"mjpeg")
        self.assertEqual(image_route({**status,"stream_port":81}).port,81)
        for bad in (0,-1,65536,True,"81","bad",None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    image_route({**status,"stream_port":bad})
        with self.assertRaises(ValueError):
            image_route({"stream_port":81})

    def test_cli_counts_candidates_and_rejects_empty_recording(self):
        import json
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"frames.bin"
            data=candidate()+candidate()[:-1]
            path.write_bytes(data)
            cmd=[sys.executable,"-B","-m","JoLight.calcam_stream",str(path)]
            result=subprocess.run(cmd,capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            report=json.loads(result.stdout)
            self.assertEqual(report["candidate_frames"],1)
            self.assertEqual(report["malformed_jpeg_frames"],1)
            self.assertTrue(report["trailing_incomplete"])
            self.assertEqual(path.read_bytes(),data)
            path.write_bytes(b'noise')
            result=subprocess.run(cmd,capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,2)
            self.assertEqual(json.loads(result.stdout)["candidate_frames"],0)
