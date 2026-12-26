import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from JoMCP import live_status, status_snapshot


@unittest.skipUnless(os.name=="posix", "live status uses POSIX file metadata")
class LiveStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.tasks=Path(self.tmp)/"tasks.sqlite3"
        self.data=Path(self.tmp)/"data.sqlite3"
        with sqlite3.connect(self.tasks) as db:
            db.execute("CREATE TABLE jobs (status TEXT)")
            db.execute("CREATE TABLE project_development_permissions (active INTEGER, revoke_pending INTEGER)")
            db.execute("INSERT INTO jobs VALUES ('queued')")
            db.execute("INSERT INTO project_development_permissions VALUES (0,1)")
        with sqlite3.connect(self.data) as db:
            db.execute("CREATE TABLE jobs (state TEXT)")
            db.execute("INSERT INTO jobs VALUES ('WAIT_RESOURCES')")
        self.tasks.chmod(0o600)
        self.data.chmod(0o600)

    def test_reads_committed_wal_not_uncommitted_state(self):
        db=sqlite3.connect(self.tasks)
        self.addCleanup(db.close)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("INSERT INTO jobs VALUES ('done')")
        db.commit()
        db.execute("INSERT INTO jobs VALUES ('running')")
        counts,grants=live_status._live_counts(self.tasks)
        self.assertEqual((counts["queued"],counts["done"],counts["running"],grants),(1,1,0,1))
        with self.assertRaises(ValueError):
            status_snapshot._counts(self.tasks)

    def test_rejects_malformed_grant(self):
        with sqlite3.connect(self.tasks) as db:
            db.execute("INSERT INTO project_development_permissions VALUES (NULL,0)")
        with self.assertRaises(ValueError):
            live_status._live_counts(self.tasks)

    def test_permissions_alias_and_symlink(self):
        self.tasks.chmod(0o666)
        with self.assertRaises(ValueError):
            live_status._live_counts(self.tasks)
        self.tasks.chmod(0o600)
        link=Path(self.tmp)/"alias.sqlite3"
        link.symlink_to(self.tasks)
        with self.assertRaises(ValueError):
            live_status._live_counts(link)
        with self.assertRaises(ValueError):
            live_status.collect_snapshot(self.tasks,self.tasks)

    def test_live_db_rejects_linked_sidecar(self):
        target=Path(self.tmp)/"placeholder"
        target.write_bytes(b"synthetic fixture")
        Path(str(self.tasks)+"-wal").symlink_to(target)
        with self.assertRaisesRegex(ValueError,"DB_SIDECAR"):
            live_status._live_counts(self.tasks)

    def test_service_fields_bound(self):
        self.assertEqual(live_status.parse_service("jotasks.service",
                         "Id=jotasks.service\nLoadState=loaded\nActiveState=active\n"),"active")
        for raw in ("Id=other.service\nLoadState=loaded\nActiveState=active\n",
                    "Id=jotasks.service\nLoadState=not-found\nActiveState=inactive\n",
                    "Id=jotasks.service\nId=jotasks.service\nActiveState=active\n"):
            with self.assertRaises(ValueError):
                live_status.parse_service("jotasks.service",raw)

    def test_root_is_refused_before_any_source_access(self):
        with patch.object(live_status.os, "getuid", return_value=0):
            with self.assertRaisesRegex(ValueError,"UNPRIVILEGED_ONLY"):
                live_status.collect_snapshot(self.tasks,self.data)

    @unittest.skipUnless(os.name=="posix" and os.getuid()!=0,
                         "live collection intentionally requires an unprivileged user")
    def test_full_snapshot_real_sqlite_and_fixed_service_calls(self):
        calls=[]
        def run(args,**kwargs):
            calls.append(args)
            return SimpleNamespace(returncode=0,stdout=f"Id={args[3]}\nLoadState=loaded\nActiveState=active\n")
        with patch.object(live_status.subprocess,"run",side_effect=run):
            result=live_status.collect_snapshot(self.tasks,self.data)
        self.assertEqual(result["jotasks"]["queued"],1)
        self.assertEqual(result["jodata"]["WAIT_RESOURCES"],1)
        self.assertEqual(result["active_or_pending_grants"],1)
        self.assertEqual([x[3] for x in calls],["jotasks.service","jotasks-control.service",
                          "jostage-health.service","jodata-dauerbetrieb.timer"])
        self.assertTrue(all(x[:3]==["/usr/bin/systemctl","--user","show"] for x in calls))
