"""Regression tests for JoControl's independently authenticated page."""
import io
import json
import sqlite3
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import jotasks
import jocontrol_view


SAMPLE = {
    "source": "jotasks_sqlite_read_only",
    "as_of": "2026-11-06T17:00:00+00:00",
    "worker": {"state": "active"},
    "counts": {"running": 1, "queued": 1, "done": 2, "failed": 0},
    "jobs": [{"id": 17, "title": "<img src=x onerror=alert(1)>",
              "status": "done", "kind": "codex_owner_v1", "priority": 70,
              "last_outcome": "delivered",
              "delivery_pr_url": "https://not-github.example/evil",
              "result_excerpt": "<script>secret</script>",
              "result_truncated": False}],
    "test_history": {"available": True,
                     "comparison": {"state": "incomparable",
                                    "detail": "Unterschiedliche Testsuiten"},
                     "runs": [{"id": 6, "status": "done", "passed": 45,
                               "failed": 0, "git_revision": "a"*40}]},
}
PLANNER = {"schema": "jocontrol-preview-v1", "mode": "read_only_dry_run",
           "host_verified_stable": False, "rescue_state": "unknown",
           "jobs": [{"job_id": 6, "kind": "system", "reason": "<bad>",
                     "recommendation": "defer"}]}
PROVIDERS = ({"provider": "codex", "status": "UNAVAILABLE_NO_VERIFIED_ADAPTER"},)


def mock_handler(*, authenticated):
    h=object.__new__(jotasks.Handler)
    h.path="/development"
    h.headers={"Cookie":"jt_session=owner"}
    h.authorized=lambda: authenticated
    h.wfile=io.BytesIO()
    headers=[]
    codes=[]
    h.send_response=lambda status: codes.append(status)
    h.send_header=lambda name,value: headers.append((name,value))
    h.end_headers=lambda: None
    replies=[]
    h.reply=lambda status,body,cookie=None: replies.append((status,body))
    return h,codes,headers,replies


class DevelopmentPageTests(unittest.TestCase):
    def test_existing_owner_page_links_to_read_only_jocontrol(self):
        html=(jotasks.ROOT/"web"/"index.html").read_text()
        self.assertIn('href="/development"',html)
        self.assertIn('id="auth"',html)
        self.assertIn('id="authForm"',html)
        self.assertIn('id="createForm"',html)
        self.assertIn('id="jobs"',html)

    def test_unauthenticated_page_shows_login_link_without_reading_development_data(self):
        for cookie in ("", "jt_session=expired", "johome_session=owner"):
            with self.subTest(cookie=cookie):
                h,codes,headers,replies=mock_handler(authenticated=False)
                del h.authorized
                h.headers["Cookie"] = cookie
                h.path = "/development?handoff=private-handoff"
                with patch.object(jotasks, "SESSIONS",
                                  {"expired": 1, "owner": float("inf")}), \
                     patch("jocontrol_tasks.tasks_snapshot") as tasks, \
                     patch("jocontrol_planner.planner_snapshot") as planner:
                    h.do_GET()
                tasks.assert_not_called()
                planner.assert_not_called()
                self.assertEqual(codes,[401])
                self.assertEqual(replies,[])
                body=h.wfile.getvalue().decode()
                self.assertIn("Anmeldung erforderlich",body)
                self.assertIn('href="/#auth"',body)
                self.assertNotIn("private-handoff",body)
                self.assertNotIn("<form",body)
                self.assertNotIn("<script",body)
                self.assertIn(("Content-Type","text/html; charset=utf-8"),headers)
                self.assertIn(("Cache-Control","no-store"),headers)
                self.assertTrue(any(k=="Content-Security-Policy" and "default-src 'none'" in v
                                    for k,v in headers))
                self.assertNotIn("Location",dict(headers))
                self.assertNotIn("Set-Cookie",dict(headers))

    def test_unauthenticated_development_api_still_replies_with_json(self):
        for path in ("/api/development", "/api/development/providers", "/api/development/planner"):
            with self.subTest(path=path):
                h,codes,headers,_=mock_handler(authenticated=False)
                del h.reply
                h.path = path
                h.headers["Accept"] = "text/html"
                h.do_GET()
                self.assertEqual(codes,[401])
                self.assertIn(("Content-Type","application/json; charset=utf-8"),headers)
                self.assertEqual(json.loads(h.wfile.getvalue()),{"error":"Anmeldung erforderlich"})

    def test_authenticated_view_is_html_escaped_and_script_free(self):
        h,codes,headers,replies=mock_handler(authenticated=True)
        with patch("jocontrol_tasks.tasks_snapshot",return_value=SAMPLE) as tasks, \
             patch("jocontrol_planner.planner_snapshot",return_value=PLANNER):
            h.do_GET()
        body=h.wfile.getvalue().decode()
        self.assertEqual(codes,[200])
        self.assertIn("JoControl",body)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;",body)
        self.assertIn("&lt;script&gt;secret&lt;/script&gt;",body)
        self.assertIn("&lt;bad&gt;",body)
        self.assertNotIn("<script",body.lower())
        self.assertNotIn("https://not-github.example/evil",body)
        self.assertIn("Nicht angebunden – keine geprüfte automatische Ausführung",body)
        self.assertIn("Unterschiedliche Testsuiten",body)
        self.assertIn("Planervorschau",body)
        self.assertIn('href="/"',body)
        self.assertIn('action="/development/prepare"',body)
        self.assertIn('name="csrf"',body)
        self.assertIn(("Cache-Control","no-store"),headers)
        self.assertIn(("X-Frame-Options","DENY"),headers)
        self.assertTrue(any(k=="Content-Security-Policy" and "default-src 'none'" in v
                            for k,v in headers))
        tasks.assert_called_once_with(jotasks.DB, job_filter="all")
        self.assertEqual(replies,[])

    def test_native_permission_get_is_readonly_and_unavailable_is_not_inactive(self):
        import antigravity_batch as native
        import project_development as permissions
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"jobs.sqlite3"
            self.assertIsNone(native.permission_status_readonly(path))
            self.assertFalse(path.exists())
            with sqlite3.connect(path) as conn:
                permissions.create_schema(conn)
                conn.execute("INSERT INTO project_development_permissions VALUES(?,?,1,?,0)",
                    (permissions.NATIVE_PERMISSION_PROJECT,7,"a"*64))
            before=path.read_bytes()
            h,codes,headers,replies=mock_handler(authenticated=True)
            with patch.object(jotasks,"DB",path), \
                 patch.object(jotasks,"db",side_effect=AssertionError("GET must not open owner writer")), \
                 patch("jocontrol_tasks.tasks_snapshot",return_value=SAMPLE), \
                 patch("jocontrol_planner.planner_snapshot",return_value=PLANNER):
                h.do_GET()
            self.assertEqual(codes,[200])
            body=h.wfile.getvalue().decode()
            self.assertIn("Gemini-Dauerfreigabe widerrufen",body)
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(native.permission_status_readonly(path),
                {"generation":7,"active":True,"matches":False})
            missing=Path(directory)/"missing.sqlite3"
            h,codes,_,_=mock_handler(authenticated=True)
            with patch.object(jotasks,"DB",missing), \
                 patch.object(jotasks,"db",side_effect=AssertionError("GET must not open owner writer")), \
                 patch("jocontrol_tasks.tasks_snapshot",return_value=SAMPLE), \
                 patch("jocontrol_planner.planner_snapshot",return_value=PLANNER):
                h.do_GET()
            self.assertEqual(codes,[200])
            self.assertIn("Status der Dauerfreigabe derzeit nicht lesbar",h.wfile.getvalue().decode())
            self.assertNotIn("Gemini-Dauerfreigabe widerrufen",h.wfile.getvalue().decode())
            self.assertFalse(missing.exists())

    def test_planner_outage_visible_without_fabricated_job(self):
        h,codes,headers,replies=mock_handler(authenticated=True)
        with patch("jocontrol_tasks.tasks_snapshot",return_value=SAMPLE), \
             patch("jocontrol_planner.planner_snapshot",side_effect=RuntimeError("offline")):
            h.do_GET()
        self.assertEqual(codes,[200])
        self.assertIn("Planer derzeit nicht erreichbar",h.wfile.getvalue().decode())
        self.assertIn("JoControl",h.wfile.getvalue().decode())

    def test_status_snapshot_error_fails_closed_before_rendering(self):
        h,codes,headers,replies=mock_handler(authenticated=True)
        with patch("jocontrol_tasks.tasks_snapshot",side_effect=RuntimeError("offline")):
            h.do_GET()
        self.assertEqual(replies[0][0],503)
        self.assertEqual(codes,[])
        self.assertEqual(h.wfile.getvalue(),b"")

    def test_invalid_adapter_schema_never_claims_dashboard(self):
        h,codes,headers,replies=mock_handler(authenticated=True)
        with patch("jocontrol_tasks.tasks_snapshot",return_value={"source":"WRONG"}), \
             patch("jocontrol_planner.planner_snapshot",return_value=PLANNER):
            h.do_GET()
        self.assertEqual(replies[0][0],503)
        self.assertEqual(h.wfile.getvalue(),b"")

    def test_queue_summary_includes_all_statuses_and_total(self):
        snapshot = SAMPLE | {
            "counts": {"running": 0, "queued": 2, "paused": 3,
                       "done": 30, "failed": 4, "cancelled": 1},
            "total": 40,
        }
        page = jocontrol_view.render(snapshot, PLANNER, PROVIDERS,
                                     job_filter="queued").decode()
        for label in ("Läuft: 0", "Geplant: 2", "Pausiert: 3",
                      "Erledigt: 30", "Fehler: 4", "Abgebrochen: 1",
                      "Gesamt: 40 (alle Aufträge)"):
            self.assertIn(label, page)

    def test_queue_summary_does_not_invent_missing_counts(self):
        page = jocontrol_view.render(SAMPLE, PLANNER, PROVIDERS).decode()
        self.assertIn("Pausiert: ?", page)
        self.assertIn("Abgebrochen: ?", page)
        self.assertIn("Gesamt: ? (alle Aufträge)", page)

    def test_paused_and_cancelled_filters_use_exact_current_status(self):
        from jocontrol_tasks import JOB_FILTERS
        with sqlite3.connect(":memory:") as conn:
            conn.execute("CREATE TABLE jobs (id INTEGER, status TEXT, last_outcome TEXT)")
            conn.executemany("INSERT INTO jobs VALUES (?, ?, ?)", [
                (1, "paused", "failed"), (2, "cancelled", "done"),
                (3, "queued", "failed"), (4, "running", ""),
                (5, "done", "done"), (6, "failed", "failed"),
            ])
            for selected, expected in (("paused", [1]), ("cancelled", [2]),
                                       ("queued", [1, 3, 4]), ("failed", [1, 3, 6])):
                with self.subTest(selected=selected):
                    result = conn.execute(
                        "SELECT id FROM jobs j WHERE " + JOB_FILTERS[selected]
                        + " ORDER BY id").fetchall()
                    self.assertEqual([row[0] for row in result], expected)

    def test_new_filters_reach_existing_authenticated_snapshot(self):
        for selected, label in (("paused", "Pausiert"), ("cancelled", "Abgebrochen")):
            with self.subTest(selected=selected):
                h, codes, headers, replies = mock_handler(authenticated=True)
                h.path = "/development?filter=" + selected
                with patch("jocontrol_tasks.tasks_snapshot", return_value=SAMPLE) as tasks, \
                     patch("jocontrol_planner.planner_snapshot", return_value=PLANNER):
                    h.do_GET()
                self.assertEqual(codes, [200])
                self.assertEqual(replies, [])
                tasks.assert_called_once_with(jotasks.DB, job_filter=selected)
                self.assertIn('href="/development?filter=' + selected
                              + '" aria-current="page">' + label + '</a>',
                              h.wfile.getvalue().decode())

    def test_filtered_total_counts_all_matching_jobs_before_row_limit(self):
        import jocontrol_tasks
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "fixture.sqlite3"
            with sqlite3.connect(database) as conn:
                conn.execute("""CREATE TABLE jobs (
                    id INTEGER PRIMARY KEY, title TEXT, kind TEXT, status TEXT,
                    priority INTEGER, origin TEXT, created TEXT, started TEXT,
                    finished TEXT, due TEXT, repeat_seconds INTEGER,
                    attempts INTEGER, last_outcome TEXT, result TEXT)""")
                conn.executemany(
                    "INSERT INTO jobs VALUES (?, 'Synthetic', 'system', ?, 50, "
                    "'fixture', '', NULL, NULL, '', 0, 0, ?, '')",
                    [(n, "done", "done") for n in range(1, 36)]
                    + [(36, "paused", "failed"), (37, "queued", "failed")])
            with patch.object(jocontrol_tasks, "worker_state",
                              return_value={"state": "unknown"}):
                for selected, matches, shown in (
                    ("all", 37, 30), ("done", 35, 30),
                    ("paused", 1, 1), ("failed", 2, 2), ("cancelled", 0, 0),
                ):
                    with self.subTest(selected=selected):
                        snapshot = jocontrol_tasks.tasks_snapshot(
                            database, job_filter=selected)
                        self.assertEqual(snapshot["total"], 37)
                        self.assertEqual(snapshot["legacy_github_sync"], {"available":False})
                        self.assertEqual(snapshot["matched_total"], matches)
                        self.assertEqual(len(snapshot["jobs"]), shown)
                        page = jocontrol_view.render(
                            snapshot, PLANNER, PROVIDERS, job_filter=selected).decode()
                        self.assertIn(f"Anzeige: {shown} von {matches} passenden Aufträgen.", page)
                        self.assertEqual("Weitere passende Aufträge sind nicht sichtbar." in page,
                                         matches > shown)

                first = jocontrol_tasks.tasks_snapshot(database, job_filter="done")
                second = jocontrol_tasks.tasks_snapshot(database, job_filter="done", page=2)
                self.assertEqual((first["job_page"], first["job_page_count"]), (1, 2))
                self.assertEqual((second["job_page"], second["job_page_count"]), (2, 2))
                self.assertEqual([j["id"] for j in first["jobs"]], list(range(35, 5, -1)))
                self.assertEqual([j["id"] for j in second["jobs"]], list(range(5, 0, -1)))
                clamped = jocontrol_tasks.tasks_snapshot(database, job_filter="done", page=999)
                self.assertEqual(clamped["job_page"], 2)
                self.assertEqual(clamped["jobs"], second["jobs"])
                empty = jocontrol_tasks.tasks_snapshot(database, job_filter="cancelled", page=2)
                self.assertEqual((empty["job_page"], empty["job_page_count"], empty["jobs"]), (1, 1, []))
                for invalid in (0, -1, True, "2", 1_000_000_000):
                    with self.assertRaises(ValueError):
                        jocontrol_tasks.tasks_snapshot(database, page=invalid)

    def test_legacy_sync_counts_are_global_read_only_and_attention_bounded(self):
        import jocontrol_tasks
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "fixture.sqlite3"
            with sqlite3.connect(database) as conn:
                conn.execute("""CREATE TABLE jobs (
                    id INTEGER PRIMARY KEY, title TEXT, kind TEXT, status TEXT,
                    priority INTEGER, origin TEXT, created TEXT, started TEXT,
                    finished TEXT, due TEXT, repeat_seconds INTEGER,
                    attempts INTEGER, last_outcome TEXT, result TEXT,
                    source_ref TEXT, github_synced INTEGER)""")
                rows = [(i, "done", "github", f"github:{i}", -1) for i in range(1, 13)]
                rows += [(13, "done", "github", "github:13", 0),
                         (14, "failed", "github", "github:14", -2),
                         (15, "done", "github", "github:15", 1),
                         (16, "done", "github", "github:bad", 0),
                         (17, "done", "github", "github:17", 9),
                         (18, "done", "github", "github:18", "bad"),
                         (19, "done", "github", "github:019", 0),
                         (20, "queued", "github", "github:20", -1),
                         (21, "done", "local", None, 0)]
                conn.executemany("""INSERT INTO jobs VALUES
                    (?, 'Synthetic', 'system', ?, 50, ?, '', NULL, NULL, '', 0, 1, 'done', '', ?, ?)""",
                    rows)
            before = database.read_bytes()
            with patch.object(jocontrol_tasks, "worker_state", return_value={"state":"unknown"}):
                snapshot = jocontrol_tasks.tasks_snapshot(database, job_filter="failed")
                all_jobs = jocontrol_tasks.tasks_snapshot(database)
            self.assertEqual(database.read_bytes(), before)
            sync = snapshot["legacy_github_sync"]
            self.assertEqual(sync, all_jobs["legacy_github_sync"])
            self.assertEqual(sync["counts"], {"unsent":1,"uncertain":12,"label_pending":1,
                                             "complete":1,"invalid_ref":2,"unknown":2})
            self.assertEqual(sync["attention_total"],16)
            self.assertEqual([x["id"] for x in sync["attention"]], list(range(1,11)))
            by_id = {j["id"]:j for j in all_jobs["jobs"]}
            self.assertEqual(by_id[1]["status"],"done")
            self.assertEqual(by_id[1]["legacy_sync_state"],"uncertain")
            self.assertEqual(by_id[14]["legacy_sync_state"],"label_pending")
            self.assertEqual(by_id[16]["legacy_sync_state"],"invalid_ref")
            self.assertNotIn("legacy_sync_state",by_id[20])
            self.assertNotIn("legacy_sync_state",by_id[21])
            page = jocontrol_view.render(all_jobs, PLANNER, PROVIDERS).decode()
            for phrase in ("GitHub-Rückmeldungen", "Kommentar unklar: 12",
                           "Ungeklärt / zu prüfen: 16", "Nur die ersten 10 ungeklärten",
                           "GitHub-Rückmeldung: Kommentar unklar",
                           "GitHub-Rückmeldung: Status offen",
                           "kein erneutes Senden", "Kein aktueller GitHub-Live-Nachweis"):
                self.assertIn(phrase,page)
            self.assertNotIn("github:bad",page)

    def test_legacy_sync_missing_or_invalid_summary_never_claims_zero(self):
        for state in (None, {"available":False},
                      {"available":True,"counts":{"unsent":0}}):
            page = jocontrol_view.render(SAMPLE | {"legacy_github_sync":state},
                                         PLANNER, PROVIDERS).decode()
            self.assertIn("GitHub-Rückmeldungen",page)
            self.assertNotIn("Ungeklärt / zu prüfen: 0",page)
            self.assertTrue("Übermittlungszustand nicht verfügbar" in page or
                            "Übermittlungszahlen nicht bestätigt" in page)

    def test_pagination_keeps_filter_and_bounds_navigation(self):
        for current, previous, following in ((1, False, True), (2, True, False)):
            snapshot = SAMPLE | {"matched_total": 35, "job_page": current, "job_page_count": 2}
            page = jocontrol_view.render(snapshot, PLANNER, PROVIDERS, job_filter="done").decode()
            self.assertIn(f"Seite {current} von 2", page)
            self.assertEqual('href="/development?filter=done&amp;page=1">Zurück' in page, previous)
            self.assertEqual('href="/development?filter=done&amp;page=2">Weiter' in page, following)

    def test_page_parameter_is_validated_before_snapshot(self):
        for value in ("0", "-1", "", "2.5", "x", "1000000000", "1&page=2"):
            with self.subTest(value=value):
                h, codes, headers, replies = mock_handler(authenticated=True)
                h.path = "/development?filter=done&page=" + value
                with patch("jocontrol_tasks.tasks_snapshot") as tasks:
                    h.do_GET()
                tasks.assert_not_called()
                self.assertEqual(replies[0][0], 400)
        h, codes, headers, replies = mock_handler(authenticated=True)
        h.path = "/development?filter=done&page=2"
        with patch("jocontrol_tasks.tasks_snapshot", return_value=SAMPLE) as tasks, \
             patch("jocontrol_planner.planner_snapshot", return_value=PLANNER):
            h.do_GET()
        self.assertEqual(codes, [200])
        tasks.assert_called_once_with(jotasks.DB, job_filter="done", page=2)

    def test_missing_or_inconsistent_filtered_total_is_not_fabricated(self):
        for snapshot in (SAMPLE, SAMPLE | {"matched_total": 0},
                         SAMPLE | {"matched_total": True}):
            with self.subTest(snapshot=snapshot):
                page = jocontrol_view.render(snapshot, PLANNER, PROVIDERS).decode()
                self.assertIn("Anzahl passender Aufträge nicht bestätigt.", page)
                self.assertNotIn("Anzeige: 1 von", page)

    def test_manual_handoff_status_is_not_overridden_by_old_ci_result(self):
        for status, outcome, expected in (
            ("cancelled", "pending", "abgebrochen · Keine weitere Bearbeitung"),
            ("cancelled", "done", "abgebrochen · Keine weitere Bearbeitung"),
            ("paused", "failed", "GitHub-CI fehlgeschlagen – Korrektur prüfen"),
            ("paused", "pending", "pausiert · GitHub-CI läuft oder wartet"),
            ("paused", "", "Wartet auf Rückmeldung aus der manuellen KI-Übergabe"),
            ("done", "done", "GitHub-CI bestanden (letzter gespeicherter Abgleich)"),
        ):
            with self.subTest(status=status, outcome=outcome):
                job = SAMPLE["jobs"][0] | {
                    "kind": "manual_work_handoff_v1", "status": status,
                    "last_outcome": outcome, "handoff_id": "test-handoff",
                }
                html = jocontrol_view.render(SAMPLE | {"jobs": [job]}, PLANNER, PROVIDERS).decode()
                self.assertIn(expected, html)
                if status == "cancelled":
                    self.assertNotIn("GitHub-CI bestanden", html)
                    self.assertNotIn("GitHub-CI läuft oder wartet", html)
                    self.assertNotIn("Wartet auf Rückmeldung", html)

    def test_failed_or_paused_job_distinguishes_known_and_unknown_blockers(self):
        job = SAMPLE["jobs"][0] | {"status": "paused", "last_outcome": "failed"}
        for reason in (None, "UNRECOGNIZED_REASON"):
            html = jocontrol_view.render(SAMPLE | {"jobs": [job | {"provider_blocker": reason}]},
                                         PLANNER, PROVIDERS).decode()
            self.assertIn("Keine bestätigte Fehler- oder Pausenursache", html)
            self.assertIn("Letztes Auftragsergebnis", html)
        html = jocontrol_view.render(SAMPLE | {"jobs": [job | {"provider_blocker": "RATE_LIMITED"}]},
                                     PLANNER, PROVIDERS).decode()
        self.assertIn("Blockierung: KI-Kontingent / Ratenlimit erreicht", html)
        self.assertNotIn("Keine bestätigte Fehler- oder Pausenursache", html)
        html = jocontrol_view.render(SAMPLE | {"jobs": [job | {
            "status": "cancelled", "last_outcome": "delivered", "provider_blocker": "RATE_LIMITED"}]},
            PLANNER, PROVIDERS).decode()
        self.assertIn("abgebrochen", html)
        self.assertIn("Letzte dokumentierte Blockierung", html)
        self.assertNotIn("Lieferbeleg unvollständig", html)

    def test_external_provider_cannot_appear_ready_from_unverified_status(self):
        providers = ({"provider": "codex", "status": "AVAILABLE_VIA_OWNER_CALLBACK"},)
        page = jocontrol_view.render(SAMPLE, PLANNER, providers).decode()
        self.assertIn("Status nicht bestätigt – keine Ausführungsfreigabe", page)
        self.assertNotIn("Verfügbar für fest freigegebene lokale Aufträge", page)
        local = ({"provider": "local_jotasks", "status": "AVAILABLE_VIA_OWNER_CALLBACK"},)
        page = jocontrol_view.render(SAMPLE, PLANNER, local).decode()
        self.assertIn("Verfügbar für fest freigegebene lokale Aufträge", page)

    def test_unverified_external_provider_and_untrusted_links_never_executable(self):
        page=jocontrol_view.render(SAMPLE,PLANNER,PROVIDERS).decode()
        self.assertIn("Nicht angebunden – keine geprüfte automatische Ausführung",page)
        self.assertNotIn('href="https://not-github.example/evil"',page)
        self.assertNotIn("onerror=",page.replace("&lt;img src=x onerror=alert(1)&gt;",""))
        self.assertNotIn("window.",page)
        self.assertNotIn("fetch(",page)


if __name__=="__main__":
    unittest.main()
