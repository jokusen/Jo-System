# SPDX-License-Identifier: EUPL-1.2
"""Read-only original current-parent projection using artificial SQLite copies."""
import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from JoTasks import advisory_plan, jocontrol_tasks as tasks, jocontrol_view as view

PLAN_KIND="native_development_plan_v1"
BATCH_KIND="native_development_batch_v1"
PROJECT_KIND="native_project_development_v1"
GOAL="Private demo goal <script>alert(1)</script>"
MAC="private-fixture-mac"

def plan_record():
    request=advisory_plan.planning_request(GOAL,"a"*32)
    plan={"status":"ready","reason":"","tasks":[{"id":"t1","title":"Archive <fixture>",
        "objective":"Check duplicate entries","test_file":"tests/test_work_source_capsule.py",
        "priority":50,"depends_on":[]}]}
    binding={"schema":advisory_plan.PLAN_SCHEMA,"parent_id":1,"index":0,
        "approval_id":"b"*32,"request_id":request["request_id"],
        "request_sha256":request["request_sha256"]}
    raw=json.dumps({"status":"SUCCESS","conversation_id":"12345678-1234-1234-1234-123456789abc",
                    "response":json.dumps(plan)}).encode()
    result={"binding":binding,"stdout":base64.b64encode(raw).decode(),
        "returncode":0,"output_sha256":hashlib.sha256(raw).hexdigest()}
    evidence=advisory_plan.decode_result(request,result,binding)
    return json.dumps({"grant":{"request":request,"raw_private":"never show"},
                       "mac":MAC,"phase":"review","evidence":evidence})

class DevelopmentFocusTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.db=self.root/"snapshot.sqlite"
        with sqlite3.connect(self.db) as c:
            c.execute("""CREATE TABLE jobs (id INTEGER PRIMARY KEY,
                title TEXT,kind TEXT,status TEXT,priority INTEGER,origin TEXT,
                created TEXT,started TEXT,finished TEXT,due REAL,repeat_seconds INTEGER,
                attempts INTEGER,last_outcome TEXT,result TEXT,source_ref TEXT,github_synced INTEGER)""")

    def add(self,i,kind="system",status="done",result="",title="Synthetic task",origin="jocontrol"):
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (i,title,kind,status,50,origin,"2026-01-01",None,None,0,0,
                       1,"done",result,None,0))

    def test_existing_current_parent_is_above_every_history_filter(self):
        self.add(1,PLAN_KIND,"running",plan_record(),title="Current parent")
        for i in range(2,38):
            self.add(i,"system","failed",title="History")
        self.add(38,PLAN_KIND,"done",plan_record(),title="Newer historical plan")
        self.add(39,PROJECT_KIND,"running","fake foreign record",origin="github")
        before=self.db.read_bytes()
        for selected,page in (("all",1),("done",2),("failed",2)):
            with self.subTest(selected=selected,page=page):
                snapshot=tasks.tasks_snapshot(self.db,job_filter=selected,page=page)
                focus=snapshot["current_development"]
                self.assertEqual(focus["id"],1)
                self.assertEqual(focus["kind"],PLAN_KIND)
                rendered=view.render(snapshot)
                self.assertLess(rendered.index("Aktueller Entwicklungsauftrag"),
                                rendered.index("Warteschlange"))
                self.assertIn("Current parent",rendered)
                self.assertNotIn(GOAL,rendered)
        self.assertEqual(self.db.read_bytes(),before)
        self.assertEqual(list(self.root.iterdir()),[self.db])

    def test_default_does_not_read_raw_result_or_render_goal(self):
        self.add(1,PLAN_KIND,"running",plan_record())
        sql=[]
        original=tasks.open_read_only
        def traced(path):
            con=original(path);con.set_trace_callback(sql.append);return con
        with patch.object(tasks,"open_read_only",side_effect=traced):
            snapshot=tasks.tasks_snapshot(self.db)
        focus=snapshot["current_development"]
        self.assertNotIn("native_plan",focus)
        self.assertFalse(any("j.result" in q or "substr(result" in q for q in sql))
        rendered=view.render(snapshot)
        self.assertNotIn("Private demo goal",rendered)
        self.assertNotIn(MAC,json.dumps(snapshot))
        self.assertNotIn(MAC,rendered)

    def test_opt_in_shows_only_validated_focus_plan_and_escapes(self):
        self.add(1,PLAN_KIND,"running",plan_record())
        before=self.db.read_bytes()
        snapshot=tasks.tasks_snapshot(self.db,include_advisory_plans=True)
        focus=snapshot["current_development"]
        self.assertEqual(focus["native_plan"]["goal"],GOAL)
        self.assertNotIn(MAC,json.dumps(snapshot))
        self.assertNotIn("raw_private",json.dumps(snapshot))
        self.assertNotIn("request_sha256",json.dumps(focus["native_plan"]))
        html=view.render(snapshot)
        self.assertIn("Private demo goal &lt;script&gt;alert(1)&lt;/script&gt;",html)
        self.assertIn("Archive &lt;fixture&gt;",html)
        self.assertNotIn("<script>alert(1)</script>",html)
        self.assertNotIn(MAC,html)
        self.assertEqual(self.db.read_bytes(),before)

    def test_newer_active_project_has_metadata_only(self):
        self.add(1,PLAN_KIND,"running",plan_record())
        self.add(2,PROJECT_KIND,"queued","DO NOT expose raw new project payload")
        snapshot=tasks.tasks_snapshot(self.db,include_advisory_plans=True)
        focus=snapshot["current_development"]
        self.assertEqual(focus["id"],2)
        self.assertNotIn("native_project",focus)
        self.assertNotIn("DO NOT expose",json.dumps(snapshot))
        self.assertIn("Aktueller Entwicklungsauftrag",view.render(snapshot))

    def test_invalid_or_oversize_advisory_record_never_exposed(self):
        self.add(1,PLAN_KIND,"running","x"*70000)
        for record in ("x"*70000,'{"grant":{"request":"secret malformed"}}'):
            with sqlite3.connect(self.db) as c:
                c.execute("UPDATE jobs SET result=? WHERE id=1",(record,))
            snapshot=tasks.tasks_snapshot(self.db,include_advisory_plans=True)
            focus=snapshot["current_development"]
            self.assertIsNone(focus["native_plan"])
            self.assertNotIn(record,json.dumps(snapshot))
            self.assertIn("Planbeleg nicht verfügbar",view.render(snapshot))

    def test_batch_formal_evidence_count_is_not_claimed_current_ci(self):
        data={"grant":{"prepared":[{"work_pr":123},{"work_pr":124}],"secret":MAC},
              "receipts":[{"head":"a"*40,"proof":{"ci":"passed","run":456,"head":"a"*40}},
                          {"head":"b"*40,"proof":{"ci":"passed","run":457,"head":"c"*40}}],
              "index":2,"phase":"done"}
        self.add(1,BATCH_KIND,"done",json.dumps(data))
        snapshot=tasks.tasks_snapshot(self.db,include_advisory_plans=True)
        summary=snapshot["current_development"]["native_batch"]
        self.assertEqual((summary["completed"],summary["reported_completed"],summary["total"]),(1,2,2))
        html=view.render(snapshot)
        self.assertIn("Formal passende Lieferbelege: 1 von 2",html)
        self.assertIn("Owner meldet: 2",html)
        self.assertIn("Kein aktueller GitHub-Nachweis",html)
        self.assertNotIn(MAC,html)

    def test_legacy_copy_without_result_column_keeps_metadata(self):
        self.add(1,PLAN_KIND,"queued",plan_record())
        with sqlite3.connect(self.db) as c:
            c.execute("ALTER TABLE jobs DROP COLUMN result")
        self.assertEqual(tasks.tasks_snapshot(self.db)["current_development"]["id"],1)
        self.assertIsNone(tasks.tasks_snapshot(self.db,include_advisory_plans=True)["current_development"]["native_plan"])

    def test_opt_in_requires_exact_boolean(self):
        with self.assertRaises(ValueError):
            tasks.tasks_snapshot(self.db,include_advisory_plans=1)

if __name__=="__main__":unittest.main()
