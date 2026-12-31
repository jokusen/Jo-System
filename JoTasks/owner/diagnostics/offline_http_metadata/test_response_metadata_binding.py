from datetime import datetime, timezone
import json
import unittest
from response_metadata_binding import private_diagnostic, ENDPOINT

NOW=datetime(2026,12,12,12,0,tzinfo=timezone.utc)
RID='req_'+'b'*32
CID='550e8400-e29b-41d4-a716-446655440000'

def block(status=200,headers=()): return {'status':status,'headers':headers}

def view(**overrides):
    kw=dict(job_id=39,observed_at=NOW,model='gpt-6.2-sol',endpoint=ENDPOINT,
            curl_metadata=b'200\t\n',client_request_id=CID)
    kw.update(overrides)
    return private_diagnostic(**kw)

class BindingTests(unittest.TestCase):
    def test_missing_capture_is_not_missing_header(self):
        r=view(); self.assertEqual(r['response_block_binding'],'UNAVAILABLE')
        self.assertEqual(r['header_content_type_state'],'UNVERIFIED')
        self.assertEqual(r['curl_content_type_state'],'EMPTY')
    def test_final_header_missing(self):
        r=view(response_blocks=[block()]); self.assertEqual(r['response_block_binding'],'MATCHED')
        self.assertEqual(r['header_content_type_state'],'MISSING')
    def test_empty_header(self):
        self.assertEqual(view(response_blocks=[block(headers=[('content-type','')])])['header_content_type_state'],'EMPTY')
    def test_disagreement(self):
        r=view(response_blocks=[block(headers=[('Content-Type','text/event-stream'),('x-request-id',RID)])])
        self.assertEqual(r['curl_content_type_state'],'EMPTY');self.assertEqual(r['header_content_type'],'text/event-stream')
        self.assertEqual(r['x_request_id'],RID);self.assertEqual(r['job_id'],39)
    def test_early_hints_ignored(self):
        r=view(response_blocks=[block(103,[('x-request-id','req_'+'a'*32)]),block(headers=[('x-request-id',RID)])])
        self.assertEqual(r['x_request_id'],RID)
    def test_continue_ignored(self):
        r=view(response_blocks=[block(100,[('content-type','text/plain')]),block()]);self.assertEqual(r['header_content_type_state'],'MISSING')
    def test_interim_only(self):
        self.assertEqual(view(response_blocks=[block(103)])['response_block_binding'],'INCOMPLETE')
    def test_terminal_chain_rejected(self):
        for status in (101,200,302,401):
            with self.subTest(status=status):
                r=view(response_blocks=[block(status,[('x-request-id',RID)]),block()]);self.assertEqual(r['response_block_binding'],'AMBIGUOUS');self.assertIsNone(r['x_request_id'])
    def test_mismatch_status(self):
        r=view(response_blocks=[block(403,[('x-request-id',RID)])]);self.assertEqual(r['response_block_binding'],'STATUS_UNBOUND');self.assertIsNone(r['x_request_id'])
    def test_extra_stderr_never_bound(self):
        for prefix in (b'\n',b'\r\n',b'private\n'):
            with self.subTest(prefix=prefix):
                r=view(curl_metadata=prefix+b'200\t\n',response_blocks=[block(headers=[('x-request-id',RID)])]);self.assertEqual(r['response_block_binding'],'STATUS_UNBOUND');self.assertIsNone(r['x_request_id'])
    def test_unknown_status(self):
        r=view(curl_metadata=b'000\t\n',response_blocks=[block()]);self.assertIsNone(r['http_status']);self.assertEqual(r['response_block_binding'],'STATUS_UNBOUND')
    def test_duplicate_selected_header(self):
        r=view(response_blocks=[block(headers=[('X-Request-ID',RID),('x-request-id',RID)])]);self.assertEqual(r['request_id_state'],'DUPLICATE');self.assertIsNone(r['x_request_id'])
    def test_invalid_blocks(self):
        for blocks in ([],[block()]*9,[{'status':200,'headers':[],'body':'PRIVATE'}],[block(True)],[block(headers=[('bad key','x')])],[block(headers=[('x','a\r\nb')])],[block(headers=[('x','a'*257)])]):
            with self.subTest(blocks=str(blocks)[:40]): self.assertEqual(view(response_blocks=blocks)['response_block_binding'],'INVALID')
    def test_limits(self):
        self.assertEqual(view(response_blocks=[block(headers=[('x','y')]*65)])['response_block_binding'],'INVALID')
    def test_privacy(self):
        r=view(response_blocks=[block(headers=[('Set-Cookie','PRIVATE'),('Authorization','Bearer PRIVATE'),('Content-Type','text/event-stream; PRIVATE'),('x-request-id','PRIVATE')])]);self.assertNotIn('PRIVATE',json.dumps(r));self.assertEqual(r['header_content_type'],'text/event-stream; PARAMETERS_OMITTED')
    def test_fixed_job_fields(self):
        for kwargs in (dict(job_id=True),dict(job_id=0),dict(model='PRIVATE'),dict(endpoint='https://other.invalid')):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):view(**kwargs)
    def test_no_authority(self):
        r=view(curl_metadata=b'200\ttext/event-stream\n',response_blocks=[block(headers=[('content-type','text/event-stream')])]);self.assertFalse(set(r)&{'success','candidate','completed','authorized','dispatch','grant','phase','receipt','status'})
    def test_no_mutation(self):
        blocks=[block(headers=[('x-request-id',RID)])]; before=json.dumps(blocks);view(response_blocks=blocks);self.assertEqual(json.dumps(blocks),before)

if __name__=='__main__':unittest.main()
