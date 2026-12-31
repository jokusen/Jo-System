"""Disposable databases and service responses only."""
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from tools import jomcp_status_export as s


class StatusTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.tasks=self.root/"tasks.sqlite3"
        self.data=self.root/"data.sqlite3"
        for path,column,states in [(self.tasks,"status",["done","done","queued"]),
                                   (self.data,"state",["DONE","CONTINUE","WAIT_PROOF"])]:
            with closing(sqlite3.connect(path)) as db,db:
                db.execute("CREATE TABLE jobs("+column+" TEXT, private TEXT)")
                db.executemany("INSERT INTO jobs VALUES (?,?)",[(v,"SECRET_CANARY") for v in states])
                if path==self.tasks:
                    db.execute("CREATE TABLE project_development_permissions(active INTEGER,revoke_pending INTEGER,private TEXT)")
                    db.executemany("INSERT INTO project_development_permissions VALUES (?,?,?)",
                                   [(1,0,"SECRET"),(0,1,"SECRET"),(0,0,"SECRET")])
            path.chmod(0o600)

    def test_counts_only_no_private_rows(self):
        before=self.tasks.read_bytes()
        v,n=s._counts(self.tasks)
        self.assertEqual(v["done"],2)
        self.assertEqual(v["queued"],1)
        self.assertEqual(n,2)
        self.assertNotIn("SECRET",json.dumps(v))
        self.assertEqual(self.tasks.read_bytes(),before)

    def test_data_counts(self):
        v,n=s._counts(self.data,data=True)
        self.assertEqual(sum(v.values()),3)
        self.assertEqual(v["WAIT_PROOF"],1)
        self.assertIsNone(n)

    def test_unknown_status_denied(self):
        with closing(sqlite3.connect(self.tasks)) as db,db:
            db.execute("INSERT INTO jobs VALUES ('PRIVATE_UNKNOWN','secret')")
        with self.assertRaisesRegex(ValueError,"DB_STATE"):s._counts(self.tasks)

    def test_missing_database_not_created(self):
        path=self.root/"missing"
        with self.assertRaises(OSError):s._counts(path)
        self.assertFalse(path.exists())

    def test_symlink_denied(self):
        path=self.root/"alias";path.symlink_to(self.tasks)
        with self.assertRaises(ValueError):s._counts(path)

    def test_hardlink_denied(self):
        os.link(self.tasks,self.root/"alias")
        with self.assertRaises(ValueError):s._counts(self.tasks)

    def test_writable_by_others_denied(self):
        self.tasks.chmod(0o666)
        with self.assertRaises(ValueError):s._counts(self.tasks)

    def test_service_exact_binding(self):
        text="Id=jotasks.service\nLoadState=loaded\nActiveState=active\n"
        with patch.object(s.subprocess,"run",return_value=SimpleNamespace(returncode=0,stdout=text)):
            self.assertEqual(s._service("jotasks.service"),"active")
        for bad in (text.replace("Id=jotasks","Id=other"),text.replace("loaded","not-found"),
                    text.replace("active","SECRET"),text+"ActiveState=active\n"):
            with patch.object(s.subprocess,"run",return_value=SimpleNamespace(returncode=0,stdout=bad)):
                with self.assertRaises(ValueError):s._service("jotasks.service")

    def test_snapshot_exact_fixed_sources(self):
        with patch.object(s.os,"getuid",return_value=1000),patch.object(s.Path,"home",return_value=self.root),\
             patch.object(s,"_counts",side_effect=[(dict.fromkeys(s.TASK_STATES,0),0),(dict.fromkeys(s.DATA_STATES,0),None)]) as counts,\
             patch.object(s,"_service",return_value="active") as service:
            v=s.collect_snapshot()
        self.assertEqual(v["schema"],s.SCHEMA)
        self.assertEqual(counts.call_args_list[0].args[0],self.root/".local/share/jotasks-reference/jobs.sqlite3")
        self.assertEqual(counts.call_args_list[1].args[0],self.root/"JoData/berichte/aufgaben.sqlite3")
        self.assertEqual(service.call_count,4)
        self.assertEqual(set(v),{"schema","mode","observed_at","jotasks","jodata","active_or_pending_grants","services","free_mib"})

    def test_root_collection_denied(self):
        with patch.object(s.os,"getuid",return_value=0):
            with self.assertRaises(ValueError):s.collect_snapshot()


if __name__=="__main__":
    unittest.main()
