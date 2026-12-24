"""RX11 host export contract; all transport is fake."""
import importlib.util
import io
from http.client import BadStatusLine
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from test_jozoe_flightlog import segment, m as decoder

SOURCE = Path(__file__).resolve().parents[1] / 'JoZoe-RDKS' / 'sync_flightlog.py'
spec = importlib.util.spec_from_file_location('rx11_sync', SOURCE)
sync = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {'decode_flightlog': decoder}):
    spec.loader.exec_module(sync)

ORIGIN = 'http://example.invalid:8080'

class Reply(io.BytesIO):
    status = 200
    def __init__(self, data):
        super().__init__(data)

class SyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dest = Path(self.temp.name) / 'snapshot'
        self.data = segment(3, [(1, 1, 900, b'{"value":7}')])
        self.manifest = {'format':'jrx11-v1', 'boot_id':'1a', 'uptime_ms':1,
                         'slots':[{'slot':0,'generation':3,'size':len(self.data)}]}

    def payload(self, manifest=None):
        return json.dumps(self.manifest if manifest is None else manifest).encode()

    def fake(self, responses):
        # Fake the HTTP opener we create for a deliberately explicit origin.
        opener = unittest.mock.Mock()
        opener.open.side_effect = [Reply(x) if isinstance(x, bytes) else x for x in responses]
        return opener

    def run_sync(self, responses, origin=ORIGIN):
        opener = self.fake(responses)
        with patch.object(sync.urllib.request, 'build_opener', return_value=opener), \
             patch.object(sync.urllib.request, 'urlopen', side_effect=AssertionError('unexpected global opener')):
            result = sync.sync_once(origin, self.dest)
        return result, opener

    def test_snapshot_decodes_with_existing_offline_decoder(self):
        after = json.loads(self.payload())
        after['slots'][0]['size'] += 10  # appending to same generation is allowed
        after['uptime_ms'] = 5
        result, opener = self.run_sync([self.payload(), self.data, self.payload(after)])
        self.assertEqual(result['segments_saved'], 1)
        self.assertEqual((self.dest/'jrx11_0.bin').read_bytes(), self.data)
        _, rows = decoder.decode(self.dest)
        self.assertEqual(rows[0]['decoded_json'], {'value':7})
        requests = [c.args[0] for c in opener.open.call_args_list]
        self.assertEqual([r.get_method() for r in requests], ['GET']*3)
        self.assertEqual(requests[1].full_url, ORIGIN+'/flightlog/slot?i=0&generation=3&size='+str(len(self.data)))
        self.assertTrue((self.dest/'snapshot.json').is_file())

    def test_existing_destination_rejected_without_fetch(self):
        self.dest.mkdir()
        prior = self.dest/'jrx11_0.bin'
        prior.write_bytes(b'preserve')
        with patch.object(sync.urllib.request, 'build_opener') as build:
            with self.assertRaises((ValueError, FileExistsError)):
                sync.sync_once(ORIGIN, self.dest)
            build.assert_not_called()
        self.assertEqual(prior.read_bytes(), b'preserve')

    def test_corrupt_mismatched_truncated_and_rotated_snapshot_rejected(self):
        rotated = json.loads(self.payload())
        rotated['slots'][0]['generation'] = 4
        for responses in ([self.payload(), self.data[:-1]],
                          [self.payload(), self.data[:-1]+bytes([self.data[-1]^1])],
                          [self.payload(), segment(4, [(1,1,900,b'{"value":7}')])],
                          [self.payload(), self.data, self.payload(rotated)]):
            with self.subTest(responses=len(responses)):
                with self.assertRaises((ValueError, RuntimeError)):
                    self.run_sync(responses)
                self.assertFalse(self.dest.exists())

    def test_bad_manifest_is_rejected_before_slot_fetch(self):
        for entry in ({'slot':True,'generation':3,'size':12},
                      {'slot':0,'generation':2**32,'size':12},
                      {'slot':0,'generation':1,'size':65537}):
            bad = {'format':'jrx11-v1','slots':[entry]}
            with self.assertRaises((ValueError, RuntimeError)):
                self.run_sync([self.payload(bad)])
            self.assertFalse(self.dest.exists())

    def test_invalid_origin_rejected_before_opener(self):
        for origin in ('file:///tmp/x','http://name:secret@example.invalid',
                       ORIGIN+'/unexpected',ORIGIN+'?q=x'):
            with patch.object(sync.urllib.request, 'build_opener') as build:
                with self.assertRaises(ValueError):
                    sync.sync_once(origin, self.dest)
                build.assert_not_called()

    def test_oversized_manifest_and_redirect_are_not_accepted(self):
        with self.assertRaises((ValueError, RuntimeError)):
            self.run_sync([b' '*17000])
        with self.assertRaises(HTTPError):
            self.run_sync([HTTPError(ORIGIN,302,'redirect',{},None)])
        self.assertFalse(self.dest.exists())

    def test_cli_with_local_synthetic_http_server(self):
        import hashlib
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import subprocess
        import threading
        hits = []
        manifest = self.payload()
        data = self.data
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(handler):
                hits.append(handler.path)
                if handler.path == '/flightlog/manifest':
                    if len(hits) == 1 and redirect[0]:
                        handler.send_response(302)
                        handler.send_header('Location', '/not-allowed')
                        handler.end_headers()
                        return
                    payload = manifest
                elif handler.path == '/flightlog/slot?i=0&generation=3&size='+str(len(data)):
                    payload = data
                else:
                    handler.send_error(404)
                    return
                handler.send_response(200)
                handler.send_header('Content-Length', str(len(payload)))
                handler.end_headers()
                handler.wfile.write(payload)
        redirect = [False]
        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = 'http://127.0.0.1:'+str(server.server_port)
                command = [sys.executable, str(SOURCE), '--url', url, '--dest', str(self.dest)]
                result = subprocess.run(command, capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {'segments_saved':1,'records':1})
                receipt = json.loads((self.dest/'snapshot.json').read_text())
                self.assertEqual(receipt['slots'][0]['sha256'], hashlib.sha256(data).hexdigest())
                self.assertEqual(len(hits), 3)
                hits.clear()
                redirect[0] = True
                other = self.dest.with_name('redirected')
                result = subprocess.run(command[:-1]+[str(other)], capture_output=True,
                                        text=True, timeout=10)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(hits, ['/flightlog/manifest'])
                self.assertFalse(other.exists())
            finally:
                server.shutdown()
                worker.join(2)

    def test_protocol_error_does_not_log_raw_response(self):
        from contextlib import redirect_stderr
        error = io.StringIO()
        with patch.object(sync, 'sync_once', side_effect=BadStatusLine('synthetic-private-response')), \
             redirect_stderr(error):
            result = sync.main(['--url', ORIGIN, '--dest', str(self.dest)])
        self.assertEqual(result, 1)
        self.assertIn('BadStatusLine', error.getvalue())
        self.assertNotIn('synthetic-private-response', error.getvalue())
