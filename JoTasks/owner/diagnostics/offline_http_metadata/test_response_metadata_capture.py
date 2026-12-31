"""Synthetic header and private storage tests; no live provider operations."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

import response_metadata_capture as capture
from response_metadata_binding import ENDPOINT

RID = 'req_' + 'a' * 32
NOW = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)
CID = '550e8400-e29b-41d4-a716-446655440000'


def reply(status=b'HTTP/2 200', lines=()):
    return b'\r\n'.join([status, *lines]) + b'\r\n\r\n'


def fields(**changes):
    result = dict(job_id=39, observed_at=NOW, model='gpt-6.2-sol',
                  endpoint=ENDPOINT, curl_metadata=b'200\t\n', client_request_id=CID)
    result.update(changes)
    return result


class CaptureTests(unittest.TestCase):
    def test_selected_only(self):
        raw = reply(lines=[b'CONTENT-TYPE: text/event-stream',
                           b'X-Request-ID: ' + RID.encode(), b'Set-Cookie: PRIVATE'])
        self.assertEqual(capture.parse_capture(raw), [{'status': 200, 'headers': [
            ('content-type', 'text/event-stream'), ('x-request-id', RID)]}])
    def test_absence_vs_empty_vs_unavailable(self):
        for raw, expected in ((None, 'UNVERIFIED'), (reply(), 'MISSING'),
                              (reply(lines=[b'Content-Type: \t']), 'EMPTY')):
            with self.subTest(expected=expected):
                r = capture.project_capture(captured_headers=raw, **fields())
                self.assertEqual(r['header_content_type_state'], expected)
    def test_interim_final(self):
        raw = reply(b'HTTP/1.1 103 Early Hints', [b'X-Request-ID: PRIVATE']) + reply(
            b'HTTP/1.1 200 OK', [b'x-request-id: '+RID.encode()])
        self.assertEqual(capture.project_capture(captured_headers=raw, **fields())['x_request_id'], RID)
    def test_http3(self):
        self.assertEqual(capture.parse_capture(reply(b'HTTP/3 200'))[0]['status'], 200)
    def test_duplicate_selected(self):
        r = capture.project_capture(captured_headers=reply(lines=[
            b'X-Request-ID: ' + RID.encode(), b'x-request-id: ' + RID.encode()]), **fields())
        self.assertEqual(r['request_id_state'], 'DUPLICATE')
        self.assertIsNone(r['x_request_id'])
    def test_terminal_chain_rejected(self):
        r = capture.project_capture(captured_headers=reply()+reply(), **fields())
        self.assertEqual(r['response_block_binding'], 'AMBIGUOUS')
    def test_mismatch_status(self):
        r = capture.project_capture(captured_headers=reply(b'HTTP/2 403'), **fields())
        self.assertEqual(r['response_block_binding'], 'STATUS_UNBOUND')
    def test_invalid_is_not_missing(self):
        for raw in (b'', b'HTTP/2 200\n\n', reply()[:-2], reply()+b'body',
                    reply(lines=[b' folded']), reply(lines=[b'x:\x00']),
                    reply(lines=[b'bad key: x']), reply(lines=[b'Content-Type: '+b'x'*257]),
                    reply(lines=[b'X: x']*65), reply()*9, b'x'*32769, 'not bytes'):
            with self.subTest(raw=repr(raw)[:50]):
                r = capture.project_capture(captured_headers=raw, **fields())
                self.assertEqual(r['response_block_binding'], 'INVALID')
                self.assertEqual(r['header_content_type_state'], 'UNVERIFIED')
                self.assertIsNone(r['x_request_id'])
    def test_private_projection(self):
        r = capture.project_capture(captured_headers=reply(lines=[b'Authorization: PRIVATE',
            b'Content-Type: text/event-stream; PRIVATE', b'X-Request-ID: PRIVATE']), **fields())
        self.assertNotIn('PRIVATE', json.dumps(r))
        self.assertFalse(set(r) & {'candidate', 'success', 'authorized', 'grant', 'receipt'})


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.addCleanup(os.close, self.fd)
    def write(self, **kw):
        return capture.persist_capture(self.fd, captured_headers=reply(lines=[
            b'Set-Cookie: PRIVATE', b'X-Request-ID: '+RID.encode()]), **fields(**kw))
    def test_private_record(self):
        name = self.write()
        self.assertEqual(name, 'job-39.json')
        p = self.root/name
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        self.assertEqual(p.stat().st_nlink, 1)
        self.assertNotIn('PRIVATE', p.read_text())
        self.assertEqual(json.loads(p.read_bytes())['x_request_id'], RID)
        self.assertLessEqual(p.stat().st_size, capture.MAX_RECORD)
        self.assertEqual(list(self.root.iterdir()), [p])
    def test_no_overwrite(self):
        p = self.root/self.write()
        before = p.read_bytes()
        with self.assertRaises(FileExistsError): self.write()
        self.assertEqual(p.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [p])
    def test_no_symlink_follow(self):
        target = self.root/'existing'
        target.write_text('untouched')
        (self.root/'job-39.json').symlink_to(target)
        with self.assertRaises(FileExistsError): self.write()
        self.assertEqual(target.read_text(), 'untouched')
        self.assertTrue((self.root/'job-39.json').is_symlink())
        self.assertEqual(len(list(self.root.iterdir())), 2)
    def test_public_directory_rejected(self):
        self.root.chmod(0o755)
        with self.assertRaisesRegex(ValueError, 'PRIVATE_DIRECTORY_REQUIRED'): self.write()
        self.assertEqual(list(self.root.iterdir()), [])
    def test_non_directory_descriptor(self):
        p = self.root/'file'
        p.touch()
        with p.open('rb') as f, self.assertRaisesRegex(ValueError, 'PRIVATE_DIRECTORY_REQUIRED'):
            capture.persist_capture(f.fileno(), captured_headers=None, **fields())
    def test_invalid_job_no_file(self):
        with self.assertRaises(ValueError): self.write(job_id='../outside')
        self.assertEqual(list(self.root.iterdir()), [])
    def test_write_failure_no_published_record(self):
        with patch.object(capture.os, 'fsync', side_effect=OSError('synthetic')):
            with self.assertRaises(OSError): self.write()
        self.assertEqual(list(self.root.iterdir()), [])
    def test_record_limit(self):
        with patch.object(capture, 'MAX_RECORD', 1), self.assertRaises(ValueError): self.write()
        self.assertEqual(list(self.root.iterdir()), [])
    def test_malformed_capture_persists_unverified(self):
        p = self.root/capture.persist_capture(self.fd, captured_headers=b'PRIVATE', **fields())
        r = json.loads(p.read_bytes())
        self.assertEqual(r['response_block_binding'], 'INVALID')
        self.assertEqual(r['header_content_type_state'], 'UNVERIFIED')
        self.assertNotIn('PRIVATE', p.read_text())
    def test_directory_fsync_failure_not_retry_authority(self):
        real = os.fsync
        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode): raise OSError('synthetic')
            return real(fd)
        with patch.object(capture.os, 'fsync', side_effect=fail_directory):
            with self.assertRaises(OSError): self.write()
        p = self.root/'job-39.json'
        self.assertTrue(p.is_file())
        with self.assertRaises(FileExistsError): self.write()
        self.assertEqual(list(self.root.iterdir()), [p])


if __name__ == '__main__': unittest.main()
