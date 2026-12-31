from datetime import datetime, timezone, timedelta
import json
import unittest
from response_metadata import summarize

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
RID = 'req_' + 'a'*32
CID = '550e8400-e29b-41d4-a716-446655440000'

class MetadataTests(unittest.TestCase):
    def run_case(self, headers=(), **kw):
        args = dict(observed_at=NOW,http_status=200,curl_content_type='',headers=headers)
        args.update(kw)
        return summarize(**args)
    def test_missing_header(self):
        self.assertEqual(self.run_case()['header_content_type_state'],'MISSING')
    def test_empty_header(self):
        self.assertEqual(self.run_case([('Content-Type',' ')])['header_content_type_state'],'EMPTY')
    def test_reported_empty_but_header_present(self):
        r=self.run_case([('Content-Type','text/event-stream')]); self.assertEqual(r['curl_content_type_state'],'EMPTY'); self.assertEqual(r['header_content_type'],'text/event-stream')
    def test_case_insensitive(self):
        self.assertEqual(self.run_case([('CONTENT-TYPE','Text/Event-Stream; Charset=UTF-8')])['header_content_type'],'text/event-stream; charset=utf-8')
    def test_duplicate_type(self):
        self.assertEqual(self.run_case([('content-type','text/event-stream'),('Content-Type','text/event-stream')])['header_content_type_state'],'DUPLICATE')
    def test_id(self):
        self.assertEqual(self.run_case([('X-Request-ID',RID)])['x_request_id'],RID)
    def test_duplicate_id(self):
        r=self.run_case([('x-request-id',RID),('X-Request-ID',RID)]); self.assertIsNone(r['x_request_id']); self.assertEqual(r['request_id_state'],'DUPLICATE')
    def test_unknown_id(self):
        self.assertIsNone(self.run_case([('x-request-id','PRIVATE')])['x_request_id'])
    def test_header_injection(self):
        for v in ('abc\r\nAuthorization: PRIVATE','x\x00','x\t','x\u2028'):
            with self.subTest(v=v): self.assertEqual(self.run_case([('content-type',v)])['header_content_type_state'],'INVALID')
    def test_unknown_mime(self):
        self.assertEqual(self.run_case([('content-type','PRIVATE')])['header_content_type'],'OTHER')
    def test_parameters_omitted(self):
        self.assertEqual(self.run_case([('content-type','text/event-stream; foo=PRIVATE')])['header_content_type'],'text/event-stream; PARAMETERS_OMITTED')
    def test_no_sensitive_fields(self):
        r=self.run_case([('authorization','Bearer PRIVATE'),('set-cookie','PRIVATE'),('content-type','text/event-stream; PRIVATE'),('x-request-id','PRIVATE')]); self.assertNotIn('PRIVATE',json.dumps(r)); self.assertNotIn('authorization',r)
    def test_value_limit(self):
        self.assertEqual(self.run_case([('x-request-id','a'*257)])['request_id_state'],'INVALID')
    def test_header_limit(self):
        self.assertEqual(self.run_case([('other','a')]*65)['header_content_type_state'],'INVALID')
    def test_bad_pair(self):
        self.assertEqual(self.run_case([('bad',)])['header_content_type_state'],'INVALID')
    def test_status(self):
        for status in (True,999,'200',-1): self.assertIsNone(self.run_case(http_status=status)['http_status'])
    def test_client_id(self):
        self.assertEqual(self.run_case(client_request_id=CID)['client_request_id'],CID)
        self.assertIsNone(self.run_case(client_request_id='PRIVATE')['client_request_id'])
    def test_utc(self):
        self.assertEqual(self.run_case()['timestamp_utc'],'2026-12-12T12:00:00.000+00:00')
        for dt in (NOW.replace(tzinfo=None), NOW.astimezone(timezone(timedelta(hours=1)))):
            with self.assertRaises(ValueError): self.run_case(observed_at=dt)
    def test_never_authorizes(self):
        r=self.run_case([('content-type','text/event-stream'),('x-request-id',RID)],curl_content_type='text/event-stream'); self.assertFalse(set(r)&{'success','authorized','dispatch','candidate','completed','grant'})

if __name__ == '__main__': unittest.main()
