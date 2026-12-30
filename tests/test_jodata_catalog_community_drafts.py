# SPDX-License-Identifier: EUPL-1.2
import sqlite3,unittest,copy
from JoData.music_catalog.community_drafts import setup,save,review,seed,export_form
def example():
 return {'title':'Synthetic release','artists':[{'name':'Example Artist'}],'source':{'kind':'CD_BOOKLET'},'media':[{'format':'CD','tracks':[{'title':'Track <&>','number':'1','duration_ms':123000}]},{'format':'CD','tracks':[{'title':'Live','number':'1','artists':[{'name':'Guest'}]}]}]}
class Drafts(unittest.TestCase):
 def setUp(self):self.db=sqlite3.connect(':memory:');setup(self.db)
 def tearDown(self):self.db.close()
 def test_seed(self):
  f=seed(example());self.assertEqual(f['mediums.0.track.0.length'],'123000');self.assertEqual(f['mediums.1.track.0.artist_credit.names.0.name'],'Guest')
 def test_duplicate(self):
  d=example();self.assertEqual(save(self.db,d),save(self.db,d));self.assertEqual(self.db.execute('select count(*) from release_drafts').fetchone()[0],1)
 def test_review_gate(self):
  k=save(self.db,example())
  with self.assertRaises(ValueError):export_form(self.db,k)
  with self.assertRaises(ValueError):review(self.db,k,source_verified=True,duplicate_checked=False)
  review(self.db,k,source_verified=True,duplicate_checked=True)
  f=export_form(self.db,k);self.assertIn('Track &lt;&amp;&gt;',f);self.assertIn('https://musicbrainz.org/release/add',f);self.assertNotIn('<script',f)
 def test_private_fields(self):
  d=example();d['path']='/home/private.mp3'
  with self.assertRaises(ValueError):seed(d)
 def test_bad_source(self):
  d=example();d['source']={'kind':'OFFICIAL_ARTIST_LABEL_PAGE','url':'file:///home/private'}
  with self.assertRaises(ValueError):seed(d)
 def test_changed_draft(self):
  d=example();k=save(self.db,d);review(self.db,k,source_verified=True,duplicate_checked=True);d['title']='Different';k2=save(self.db,d)
  with self.assertRaises(ValueError):export_form(self.db,k2)
  self.db.execute("update release_drafts set payload='{}' where digest=?",(k,))
  with self.assertRaises(ValueError):export_form(self.db,k)
 def test_private_network_source_not_exportable(self):
  for url in ('https://localhost/a','https://192.168.1.1/a','https://host.local/a','https://intranet/a'):
   d=example();d['source']={'kind':'OFFICIAL_ARTIST_LABEL_PAGE','url':url}
   with self.subTest(url=url),self.assertRaises(ValueError):seed(d)
 def test_review_checks_content_digest_before_marking(self):
  k=save(self.db,example())
  self.db.execute("update release_drafts set payload='{}' where digest=?",(k,))
  self.db.commit()
  with self.assertRaises(ValueError):review(self.db,k,source_verified=True,duplicate_checked=True)
  self.assertEqual(self.db.execute('select state from release_drafts where digest=?',(k,)).fetchone()[0],'DRAFT')
 def test_numeric_host_variants_not_public_source(self):
  for url in ('https://127.1/a','https://2130706433/a','https://0x7f.0x1/a'):
   d=example();d['source']={'kind':'OFFICIAL_ARTIST_LABEL_PAGE','url':url}
   with self.subTest(url=url),self.assertRaises(ValueError):seed(d)
 def test_manual_export_has_visible_review_and_no_external_autoload(self):
  k=save(self.db,example());review(self.db,k,source_verified=True,duplicate_checked=True)
  form=export_form(self.db,k)
  self.assertIn('<dd>Track &lt;&amp;&gt;</dd>',form)
  self.assertIn("form-action https://musicbrainz.org",form)
  self.assertNotIn('<script',form)
