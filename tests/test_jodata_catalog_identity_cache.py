# SPDX-License-Identifier: EUPL-1.2
import sqlite3,tempfile,unittest
from pathlib import Path
from urllib.error import HTTPError
from email.message import Message
from JoData.music_catalog.identity_cache import setup,tick,reserve
class Cache(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.p=Path(self.tmp.name)/'db';self.db=sqlite3.connect(self.p);setup(self.db)
  self.db.executemany("insert into lookup_queue(artist_key,title_key,artist,title) values(?,?,?,?)",[('a','b','A','B'),('a','c','A','C')]);self.db.commit();self.now=100;self.calls=0
 def tearDown(self):self.db.close();self.tmp.cleanup()
 def lookup(self,*a,**k):self.calls+=1;return {'recordings':[]}
 def run_tick(self,enabled=True,lookup=None,contact='test@example.invalid'):
  return tick(self.db,contact,enabled=enabled,lookup=lookup or self.lookup,clock=lambda:self.now)
 def test_disabled(self):self.assertEqual(self.run_tick(False),'DISABLED');self.assertEqual(self.calls,0)
 def test_contact(self):self.assertEqual(self.run_tick(contact=''),'WAIT_CONTACT');self.assertEqual(self.calls,0)
 def test_persistent_rate(self):
  self.assertEqual(self.run_tick(),'CACHED');self.db.close();self.db=sqlite3.connect(self.p)
  self.assertEqual(self.run_tick(),'WAIT_OR_COMPLETE');self.now+=2;self.assertEqual(self.run_tick(),'CACHED');self.now+=2;self.assertEqual(self.run_tick(),'WAIT_OR_COMPLETE');self.assertEqual(self.calls,2)
 def test_crash(self):
  self.assertIsNotNone(reserve(self.db,self.now));self.db.close();self.db=sqlite3.connect(self.p)
  self.assertEqual(self.run_tick(),'WAIT_OR_COMPLETE');self.now+=61;self.assertEqual(self.run_tick(),'CACHED')
 def test_http_retry(self):
  def error(*a,**k):
   headers=Message();headers['Retry-After']='180';raise HTTPError('https://musicbrainz.org',503,'busy',headers,None)
  self.assertEqual(self.run_tick(lookup=error),'WAIT_RETRY');self.now+=179;self.assertEqual(self.run_tick(),'WAIT_OR_COMPLETE');self.now+=2;self.assertEqual(self.run_tick(),'CACHED')
 def test_bad_response(self):
  self.assertEqual(self.run_tick(lookup=lambda *a,**k:{}),'WAIT_RETRY');self.assertEqual(self.db.execute('select count(*) from mb_cache').fetchone()[0],0)
 def test_stale_reservation_cannot_write_after_takeover(self):
  def slow(*a,**k):
   self.now+=61
   with sqlite3.connect(self.p) as second:
    self.assertEqual(tick(second,'test@example.invalid',enabled=True,
                         lookup=lambda *a,**k:{'recordings':[]},
                         clock=lambda:self.now),'CACHED')
   return {'recordings':[]}
  self.assertEqual(self.run_tick(lookup=slow),'STALE_RESULT')
  self.assertEqual(self.db.execute('select count(*) from mb_cache').fetchone()[0],1)
 def test_invalid_retry_after_does_not_create_permanent_gate(self):
  def error(*a,**k):
   headers=Message();headers['Retry-After']='inf';raise HTTPError('https://musicbrainz.org',503,'busy',headers,None)
  self.assertEqual(self.run_tick(lookup=error),'WAIT_RETRY')
  self.now+=65
  self.assertEqual(self.run_tick(),'CACHED')
