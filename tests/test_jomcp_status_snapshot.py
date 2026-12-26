import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

SERVICES={"jotasks":"active","jocontrol":"active","health":"failed","jodata_timer":"inactive"}
AT=1577880000

class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.tasks=self.root/"tasks.sqlite"
        self.data=self.root/"data.sqlite"
        with sqlite3.connect(self.tasks) as db:
            db.executescript("CREATE TABLE jobs (status TEXT, secret TEXT);"
                "INSERT INTO jobs VALUES ('queued','PRIVATE'),('done','PRIVATE'),('done','PRIVATE');"
                "CREATE TABLE project_development_permissions (active INTEGER, revoke_pending INTEGER);"
                "INSERT INTO project_development_permissions VALUES (1,0),(0,1),(0,0);")
        with sqlite3.connect(self.data) as db:
            db.executescript("CREATE TABLE jobs (state TEXT, secret TEXT);"
                "INSERT INTO jobs VALUES ('WAIT_RESOURCES','PRIVATE'),('CONTINUE','PRIVATE');")
    def build(self,**changes):
        from JoMCP.status_snapshot import collect
        args=dict(observed_at=AT,services=SERVICES,free_mib=42)
        args.update(changes)
        return collect(self.tasks,self.data,**args)
    def test_exact_native_schema_and_no_raw_content(self):
        from JoMCP.status_snapshot import validate
        before=[hashlib.sha256(x.read_bytes()).digest() for x in (self.tasks,self.data)]
        result=self.build()
        self.assertEqual(result["schema"],"jomcp-status-v1")
        self.assertEqual(result["jotasks"]["done"],2)
        self.assertEqual(result["jotasks"]["failed"],0)
        self.assertEqual(result["jodata"]["WAIT_RESOURCES"],1)
        self.assertEqual(result["active_or_pending_grants"],2)
        self.assertNotIn("PRIVATE",json.dumps(result))
        self.assertEqual(validate(json.dumps(result).encode(),AT+29),result)
        self.assertEqual(before,[hashlib.sha256(x.read_bytes()).digest() for x in (self.tasks,self.data)])
    def test_invalid_state_rejects_not_false_zero(self):
        with sqlite3.connect(self.data) as db:
            db.execute("INSERT INTO jobs VALUES ('UNKNOWN','PRIVATE')")
        with self.assertRaises(ValueError): self.build()
    def test_invalid_grant_state_not_removed_from_aggregate(self):
        with sqlite3.connect(self.tasks) as db:
            db.execute("INSERT INTO project_development_permissions VALUES (NULL,0)")
        with self.assertRaises(ValueError): self.build()
    def test_sidecar_and_alias_rejected(self):
        sidecar=Path(str(self.tasks)+"-wal")
        sidecar.touch()
        with self.assertRaises(ValueError): self.build()
        sidecar.unlink()
        from JoMCP.status_snapshot import collect
        with self.assertRaises(ValueError):
            collect(self.tasks,self.tasks,observed_at=AT,services=SERVICES,free_mib=42)
    def test_age_boundaries_and_negative_or_boolean(self):
        from JoMCP.status_snapshot import validate
        raw=json.dumps(self.build()).encode()
        for now in (AT-1,AT+30,True):
            with self.subTest(now=now),self.assertRaises(ValueError):validate(raw,now)
        self.assertEqual(validate(raw,AT+599,max_age=600)["observed_at"],AT)
        with self.assertRaises(ValueError): validate(raw,AT+600,max_age=600)
    def test_invalid_schema_or_counts(self):
        from JoMCP.status_snapshot import validate
        v=self.build()
        for data in [dict(v,free_mib=True),dict(v,secret="PRIVATE"),
                     dict(v,jotasks=dict(v["jotasks"],done=-1)),
                     dict(v,services=dict(SERVICES,health="unknown"))]:
            with self.subTest(data=data),self.assertRaises(ValueError):
                validate(json.dumps(data).encode(),AT)
        with self.assertRaises(ValueError):
            validate(json.dumps(v).replace('"free_mib": 42','"free_mib": 42,"free_mib": 9').encode(),AT)
    def test_collector_rejects_incomplete_services_and_bad_stamp(self):
        for changes in (dict(services={}),dict(free_mib=-1),dict(observed_at=True)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.build(**changes)

if __name__=="__main__": unittest.main()
