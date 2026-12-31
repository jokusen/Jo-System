"""Real local pipe tests; no network or credentials."""
import os
import tempfile
import threading
import time
import unittest
from response_metadata_pipe import collect
from response_metadata_binding import MAX_TOTAL_CHARS


class CapturePipeTests(unittest.TestCase):
    def transfer(self, payload):
        read, write = os.pipe()
        errors = []
        def writer():
            try:
                view = memoryview(payload)
                while view:
                    view = view[os.write(write, view):]
            except OSError as exc:
                errors.append(type(exc).__name__)
            finally:
                os.close(write)
        t = threading.Thread(target=writer)
        t.start()
        try:
            result = collect(read, timeout=3)
        finally:
            os.close(read)
            t.join(3)
        self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])
        return result

    def test_exact_limit(self):
        raw = b'x' * MAX_TOTAL_CHARS
        self.assertEqual(self.transfer(raw), ('COMPLETE', raw))

    def test_overflow_is_drained_and_never_returned(self):
        self.assertEqual(self.transfer(b'x' * (MAX_TOTAL_CHARS * 4)),
                         ('OVERFLOW', None))

    def test_empty_capture(self):
        self.assertEqual(self.transfer(b''), ('EMPTY_CAPTURE', None))

    def test_partial_timeout(self):
        read, write = os.pipe()
        try:
            os.write(write, b'partial')
            start = time.monotonic()
            self.assertEqual(collect(read, timeout=.05), ('TIMEOUT', None))
            self.assertLess(time.monotonic()-start, 1)
        finally:
            os.close(read); os.close(write)

    def test_regular_file_rejected(self):
        with tempfile.TemporaryFile() as f:
            with self.assertRaisesRegex(ValueError, 'PIPE_REQUIRED'):
                collect(f.fileno())

    def test_invalid_deadline(self):
        read, write = os.pipe()
        try:
            for timeout in (0, -1, True, float('inf'), float('nan'), 122):
                with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                    collect(read, timeout=timeout)
        finally:
            os.close(read); os.close(write)

if __name__ == '__main__':
    unittest.main()
