# SPDX-License-Identifier: EUPL-1.2
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from JoData.music_catalog import reconcile as m


def fixtures(directory):
    index=directory/'index.sqlite'
    reference=directory/'reference.sqlite'
    with sqlite3.connect(index) as db:
        db.executescript("""
        CREATE TABLE files(path TEXT PRIMARY KEY, category TEXT, root TEXT,
                           generation INTEGER, size INTEGER, mtime_ns INTEGER);
        CREATE TABLE scopes(root TEXT PRIMARY KEY,generation INTEGER,state TEXT);
        CREATE TABLE dauer_content(path TEXT,status TEXT,method TEXT,size INTEGER,mtime_ns INTEGER);
        CREATE TABLE dauer_fts(path TEXT, body TEXT);
        INSERT INTO scopes VALUES('/library',2,'DONE');
        """)
        db.executemany("INSERT INTO files VALUES(?,?,?,?,?,?)",[
            ('/library/01 Example Artist - Example Track.flac','Musik','/library',2,100,10),
            ('/library/02 Éxample Other.mp3','Musik','/library',1,200,20),
            ('/library/unknown.flac','Musik','/library',2,300,30),
            ('/library/stale.mp3','Musik','/library',2,400,40),
            ('/library/untracked.mp3','Musik','/missing',1,500,50),
            ('/library/Example Artist - Example Track.pdf','Dokumente','/library',2,500,50)])
        for p,body,size,mtime in [
            ('/library/unknown.flac','Example Track\nExample Artist',300,30),
            ('/library/stale.mp3','Example Track\nExample Artist',400,39),
            ('/library/02 Éxample Other.mp3','Other\nÉxample',200,20)]:
            db.execute("INSERT INTO dauer_content VALUES(?,?,?,?,?)",(p,'OK','Audio-tags',size,mtime))
            rowid=db.execute('SELECT last_insert_rowid()').fetchone()[0]
            db.execute("INSERT INTO dauer_fts(rowid,path,body) VALUES(?,?,?)",(rowid,p,body))
    with sqlite3.connect(reference) as db:
        db.execute('CREATE TABLE tracks(uri TEXT,artist TEXT,title TEXT)')
        db.executemany('INSERT INTO tracks VALUES(?,?,?)',[
            ('spotify:track:synthetic1','Example Artist','Example Track'),
            ('spotify:track:synthetic2','Example Artist','Example Track'),
            ('spotify:track:synthetic3','Example','Other')])
    return index,reference


class CatalogTests(unittest.TestCase):
    def test_exact_and_ambiguous_candidates_keep_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);index,ref=fixtures(root);dest=root/'out.sqlite'
            before=(index.read_bytes(),ref.read_bytes())
            stats=m.reconcile_files(index,ref,dest)
            self.assertEqual(before,(index.read_bytes(),ref.read_bytes()))
            self.assertEqual(stats['candidate_files'],3)
            self.assertEqual(stats['ambiguous_files'],2)
            self.assertFalse(stats['recording_identity_proven'])
            self.assertFalse(stats['deletion_authorized'])
            with sqlite3.connect(dest) as db:
                rows=db.execute("select path,uri,method,scope_state from candidates").fetchall()
                self.assertIn(('/library/unknown.flac','spotify:track:synthetic1','first_two_unlabelled_tag_candidate','DONE'),rows)
                self.assertIn(('/library/02 Éxample Other.mp3','spotify:track:synthetic3','filename_fold_or_reverse','STALE_OR_UNKNOWN'),rows)
                self.assertTrue(all(not row[0].endswith(('stale.mp3','.pdf')) for row in rows))
    def test_existing_destination_rejected_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);index,ref=fixtures(root);dest=root/'out.sqlite';dest.write_bytes(b'keep')
            with self.assertRaises(FileExistsError):m.reconcile_files(index,ref,dest)
            self.assertEqual(dest.read_bytes(),b'keep')
            with self.assertRaises(FileExistsError):m.reconcile_files(index,ref,index)
    def test_missing_source_and_wal_not_opened_as_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);index,ref=fixtures(root)
            (root/'index.sqlite-wal').write_bytes(b'not a stable copy')
            with self.assertRaises(ValueError):m.reconcile_files(index,ref,root/'out.sqlite')
            self.assertFalse((root/'out.sqlite').exists())
            with self.assertRaises(FileNotFoundError):m.reconcile_files(root/'missing',ref,root/'out.sqlite')
    def test_casefold_and_token_matching_do_not_claim_identity(self):
        self.assertEqual(m.stem('/folder/001 Example Artist - Example Track.flac'),'example artist example track')
        self.assertEqual(m.fold('Éxample'),'example')
        self.assertEqual(set(m.pairs('A\nB\nA\nC\nD')),{('a','b'),('a','c'),('b','a'),('b','c'),('c','a'),('c','b')})
    def test_connections_to_same_file_do_not_modify_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);index,ref=fixtures(root)
            before=index.read_bytes()
            with m.connect_ro(index) as a,m.connect_ro(ref) as b,sqlite3.connect(index) as out:
                with self.assertRaises(ValueError):m.reconcile(a,b,out)
            self.assertEqual(before,index.read_bytes())
    def test_cli_writes_new_private_candidate_db_only(self):
        import subprocess,sys,json
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);index,ref=fixtures(root);dest=root/'CLI.sqlite'
            hashes=(index.read_bytes(),ref.read_bytes())
            cmd=[sys.executable,'-B','-m','JoData.music_catalog.reconcile',str(index),str(ref),str(dest)]
            subprocess_result=subprocess.run(cmd,capture_output=True,text=True,check=True)
            result=json.loads(subprocess_result.stdout)
            self.assertEqual(result['candidate_pairs'],5)
            self.assertEqual(hashes,(index.read_bytes(),ref.read_bytes()))
            output_before=dest.read_bytes()
            self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,2)
            self.assertEqual(output_before,dest.read_bytes())

    def test_ffprobe_unlabelled_values_never_claim_exact_tag_roles(self):
        # The real JoData producer uses ffprobe default=nw=1:nk=1.
        # These lines might be album/comment, rather than title/artist.
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);index,ref=fixtures(root);dest=root/'out.sqlite'
            with sqlite3.connect(index) as db:
                db.execute("INSERT INTO files VALUES(?,?,?,?,?,?)",
                           ('/library/no-title.flac','Musik','/library',2,800,80))
                db.execute("INSERT INTO dauer_content VALUES(?,?,?,?,?)",
                           ('/library/no-title.flac','OK','Audio-Metadaten; keine Spracherkennung',800,80))
                rowid=db.execute("SELECT last_insert_rowid()").fetchone()[0]
                db.execute("INSERT INTO dauer_fts(rowid,path,body) VALUES(?,?,?)",
                           (rowid,'/library/no-title.flac','Example Track\nExample Artist\n'))
            before=(index.read_bytes(),ref.read_bytes())
            stats=m.reconcile_files(index,ref,dest)
            self.assertEqual(before,(index.read_bytes(),ref.read_bytes()))
            self.assertFalse(stats['metadata_tag_roles_verified'])
            self.assertFalse(stats['recording_identity_proven'])
            self.assertNotIn('metadata_exact',stats['methods'])
            with sqlite3.connect(dest) as db:
                methods={row[0] for row in db.execute(
                    "SELECT method FROM candidates WHERE path=?",('/library/no-title.flac',))}
                self.assertEqual(methods,{'first_two_unlabelled_tag_candidate','unordered_tag_fold'})
