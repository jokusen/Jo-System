# SPDX-License-Identifier: EUPL-1.2
import unittest,json
from urllib.parse import urlparse,parse_qs
from JoData.music_catalog.music_identity import *
class Identity(unittest.TestCase):
 def test_query(self):
  r=mb_request('A "B"','Song (Live)','project@example.invalid')
  self.assertEqual(parse_qs(urlparse(r.full_url).query)['query'],['artist:"A \\"B\\"" AND recording:"Song (Live)"'])
 def test_disabled(self):
  with self.assertRaises(PermissionError):fetch(mb_request('A','B','contact'))
 def test_contact(self):
  with self.assertRaises(ValueError):mb_request('A','B','')
 def test_acoustid(self):
  r=acoustid_request('abc_123',180,'testkey')
  self.assertNotIn('testkey',r.full_url);self.assertEqual(r.get_method(),'POST');self.assertNotIn(b'testkey',r.data)
 def test_recording_candidates(self):
  r={'id':'12345678-1234-1234-1234-123456789012','title':'Song','artist-credit':[{'name':'Artist'}],'score':100}
  self.assertEqual(len(mb_candidates({'recordings':[r]},'artist','song')),1)
  self.assertEqual(mb_candidates({'recordings':[r]},'artist','song live'),[])
 def test_invalid_fingerprint(self):
  with self.assertRaises(ValueError):acoustid_request('',120,'key')
 def test_explicit_bool_and_no_wrong_method(self):
  with self.assertRaises(PermissionError):fetch(mb_request('A','B','contact'),enabled=1,opener=lambda *a,**k:self.fail('network'))
  from urllib.request import Request
  with self.assertRaises(ValueError):fetch(Request('https://musicbrainz.org/ws/2/recording',data=b'x'),enabled=True,opener=lambda *a,**k:self.fail('network'))
 def test_malformed_record_is_not_no_candidate(self):
  with self.assertRaises(ValueError):mb_candidates({'recordings':[{'id':'invalid','title':'Example'}]},'artist','example')
 def test_contact_header_control_chars_rejected(self):
  with self.assertRaises(ValueError):mb_request('A','B','a\r\nOther: x')
 def test_boolean_duration_rejected(self):
  with self.assertRaises(ValueError):acoustid_request('abc_123',True,'testkey')
 def test_queue_is_private_and_deduped_by_normalized_metadata(self):
  with sqlite3.connect(':memory:') as db:
   init(db)
   self.assertTrue(enqueue(db,'Example Artist','Example Track'))
   self.assertFalse(enqueue(db,'EXAMPLE ARTIST','example track'))
   self.assertEqual(db.execute('select count(*) from lookup_queue').fetchone()[0],1)
   with self.assertRaises(ValueError):enqueue(db,'','Example Track')
