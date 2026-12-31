# SPDX-License-Identifier: EUPL-1.2
"""Verify the actual prepared worklist read without mutable owner DB access."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest import TestCase
from unittest.mock import patch

import antigravity_project as preview
import jocontrol_tasks
from test_jodata_worklist import LIST


class PreparedWorklistReadonly(TestCase):
    def test_existing_db_readonly_and_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            snapshot=root/"project-worklist.json"
            snapshot.write_text(json.dumps({"schema":"jotasks-worklist-snapshot-v1",
                                           "as_of":"2026-01-02","goal":LIST}))
            snapshot.chmod(0o600)
            db=root/"jobs.sqlite3"
            with closing(sqlite3.connect(db)) as c:
                c.execute("CREATE TABLE jobs (id INTEGER,source_ref TEXT)")
                c.commit()
            before=db.read_bytes()
            opened=[]
            queries=[]
            original=jocontrol_tasks.open_read_only
            def tracked(path):
                c=original(path)
                c.set_trace_callback(queries.append)
                opened.append(c)
                return c
            with patch.object(jocontrol_tasks,"open_read_only",side_effect=tracked):
                result=preview.prepared_worklist(root,db)
            self.assertIsNotNone(result)
            self.assertFalse(result["admitted"])
            self.assertEqual(result["items"],LIST.splitlines()[1:])
            self.assertEqual(db.read_bytes(),before)
            self.assertEqual(len(opened),1)
            self.assertIn("PRAGMA query_only=ON",queries)
            self.assertFalse(any("journal_mode" in q.lower() for q in queries))
            with self.assertRaises(sqlite3.ProgrammingError):
                opened[0].execute("SELECT 1")
            with closing(sqlite3.connect(db)) as c:
                c.execute("INSERT INTO jobs VALUES (1,?)",(preview.PREFIX+result["request_id"],))
                c.commit()
            self.assertTrue(preview.prepared_worklist(root,db)["admitted"])
            missing=root/"missing.sqlite3"
            self.assertIsNone(preview.prepared_worklist(root,missing))
            self.assertFalse(missing.exists())
            link=root/"alias.sqlite3"
            link.symlink_to(db)
            self.assertIsNone(preview.prepared_worklist(root,link))
