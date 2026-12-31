"""Read-only root journal access with real WAL/SHM files and filesystem DAC."""
import sqlite3,tempfile,unittest
from pathlib import Path
import runner_owner

class WALReaderTests(unittest.TestCase):
    def test_owner_keeper_allows_readonly_wal_reader_without_writable_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path=root/'jobs.sqlite3'
            writer=sqlite3.connect(path)
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute('CREATE TABLE live(value)');writer.execute('INSERT INTO live VALUES(1)');writer.commit();writer.close()
            self.assertFalse(Path(str(path)+'-wal').exists())
            root.chmod(0o555);path.chmod(0o444)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    c=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
                    try:c.execute('SELECT * FROM live').fetchall()
                    finally:c.close()
            finally:root.chmod(0o700);path.chmod(0o600)
            keep=getattr(runner_owner,'keep_journal_readable',None)
            self.assertTrue(callable(keep),'missing owner WAL reader lifetime')
            guard=keep(path)
            try:
                self.assertFalse(guard.in_transaction)
                with self.assertRaises(sqlite3.OperationalError):guard.execute('DELETE FROM live')
                # The keeper must not pin a stale snapshot or block the sole writer.
                writer=sqlite3.connect(path)
                writer.execute('INSERT INTO live VALUES(2)');writer.commit();writer.close()
                # Read-only connection creates/preserves metadata, not a writer.
                sidecars=[Path(str(path)+suffix) for suffix in ('-wal','-shm')]
                self.assertTrue(all(p.exists() for p in sidecars))
                for p in [path,*sidecars]:p.chmod(0o400)
                root.chmod(0o500)
                reader=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
                try:self.assertEqual(reader.execute('SELECT * FROM live').fetchall(),[(1,),(2,)])
                finally:reader.close()
            finally:
                root.chmod(0o700)
                for p in [path,*sidecars]:
                    if p.exists():p.chmod(0o600)
                guard.close()
