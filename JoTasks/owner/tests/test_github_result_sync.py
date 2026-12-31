"""Offline tests for durable, non-replayed legacy issue result delivery."""
from collections import Counter
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import jotasks


def reply(code=0, items=None):
    return SimpleNamespace(returncode=code, stdout=json.dumps(items), stderr="")


class GithubResultSyncTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "jobs.sqlite3"
        with self.db() as conn:
            conn.execute("""CREATE TABLE jobs (id INTEGER PRIMARY KEY,
                origin TEXT, source_ref TEXT, attempts INTEGER, status TEXT,
                finished TEXT, result TEXT, github_synced INTEGER)""")
            conn.execute("INSERT INTO jobs VALUES (1,'github','github:7',1,'done','finished','result',0)")
            jotasks._github_sync_create_schema(conn)
        for name, value in (("db", self.db), ("read_conf", lambda: {
                "github_enabled": True, "github_repo": jotasks.REPO})):
            p = patch.object(jotasks, name, value)
            p.start()
            self.addCleanup(p.stop)

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def row(self, job_id=1):
        with self.db() as conn:
            return dict(conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())

    def add_pending(self, job_id, phase):
        with self.db() as conn:
            conn.execute("INSERT INTO jobs VALUES (?,'github',?,1,'done','finished','result',?)",
                         (job_id, f"github:{job_id + 6}", phase))

    def test_success_confirms_both_phases(self):
        def gh(*args):
            if args[:2] == ("issue", "comment"):
                self.assertEqual(self.row()["github_synced"], -1)
            else:
                self.assertEqual(self.row()["github_synced"], -2)
            return reply()
        with patch.object(jotasks, "gh", side_effect=gh) as transport:
            jotasks.sync_github()
            jotasks.sync_github()
        self.assertEqual(transport.call_count, 2)
        self.assertEqual(self.row()["github_synced"], 1)

    def test_comment_timeout_is_reconciled_without_another_post(self):
        with patch.object(jotasks, "gh", side_effect=subprocess.TimeoutExpired("gh", 25)) as gh:
            jotasks.sync_github()
        self.assertEqual(gh.call_count, 1)
        self.assertEqual(self.row()["github_synced"], -1)
        body = jotasks._github_result_body(self.row())
        comments = [{"user": {"login": "jo-reference-owner"}, "body": body}]
        with patch.object(jotasks, "gh", side_effect=[reply(items=comments), reply()]) as gh:
            jotasks.sync_github()
        self.assertEqual([c.args[0:2] for c in gh.call_args_list],
                         [("api", "--hostname"), ("issue", "edit")])
        self.assertEqual(self.row()["github_synced"], 1)

    def test_missing_or_untrusted_comment_never_reposts(self):
        with patch.object(jotasks, "gh", return_value=reply(1)):
            jotasks.sync_github()
        body = jotasks._github_result_body(self.row())
        for comments in ([], [{"user": {"login": "other"}, "body": body}],
                         [{"user": {"login": "jo-reference-owner"}, "body": body + "altered"}]):
            with patch.object(jotasks, "gh", return_value=reply(items=comments)) as gh:
                jotasks.sync_github()
            gh.assert_called_once()
            self.assertEqual(gh.call_args.args[0], "api")
            self.assertEqual(self.row()["github_synced"], -1)

    def test_failed_label_retries_only_label(self):
        with patch.object(jotasks, "gh", side_effect=[reply(), reply(1)]):
            jotasks.sync_github()
        self.assertEqual(self.row()["github_synced"], -2)
        with patch.object(jotasks, "gh", return_value=reply()) as gh:
            jotasks.sync_github()
        gh.assert_called_once()
        self.assertEqual(gh.call_args.args[:2], ("issue", "edit"))
        self.assertEqual(self.row()["github_synced"], 1)

    def test_result_change_prevents_stale_sync_confirmation(self):
        def gh(*args):
            with self.db() as conn:
                conn.execute("UPDATE jobs SET result='changed',github_synced=0 WHERE id=1")
            return reply()
        with patch.object(jotasks, "gh", side_effect=gh) as transport:
            jotasks.sync_github()
        transport.assert_called_once()
        self.assertEqual(self.row()["github_synced"], 0)

    def test_durable_claim_prevents_post_on_crash_before_send(self):
        self.assertTrue(jotasks._github_sync_transition(self.row(), 0, -1))
        with patch.object(jotasks, "gh", return_value=reply(items=[])) as gh:
            jotasks.sync_github()
        self.assertEqual(gh.call_args.args[0], "api")
        self.assertEqual(self.row()["github_synced"], -1)

    def test_pending_rotation_wraps_without_reposting_old_comments(self):
        with self.db() as conn:
            conn.execute("UPDATE jobs SET github_synced=-1 WHERE id=1")
        for job_id, phase in ((2, -1), (3, -2), (4, -1), (5, -1)):
            self.add_pending(job_id, phase)
        attempted = []

        def gh(*args):
            if args[0] == "api":
                attempted.append(int(args[3].split("/")[4]))
                return reply(items=[])
            self.assertEqual(args[:2], ("issue", "edit"))
            attempted.append(int(args[2]))
            return reply()

        with patch.object(jotasks, "gh", side_effect=gh):
            cursor = jotasks.sync_github()
            self.assertEqual(cursor, 2)
            cursor = jotasks.sync_github()
            self.assertEqual(cursor, 4)
            cursor = jotasks.sync_github()
        self.assertEqual(cursor, 1)
        self.assertEqual(attempted, [7, 8, 9, 10, 11, 7])
        self.assertEqual(self.row(3)["github_synced"], 1)
        for job_id in (1, 2, 4, 5):
            self.assertEqual(self.row(job_id)["github_synced"], -1)

    def test_pending_label_timeouts_advance_only_attempted_rows(self):
        with self.db() as conn:
            conn.execute("UPDATE jobs SET github_synced=-2 WHERE id=1")
        self.add_pending(2, -2)
        self.add_pending(3, -2)
        attempted = []

        def gh(*args):
            self.assertEqual(args[:2], ("issue", "edit"))
            attempted.append(int(args[2]))
            if args[2] != "9":
                raise subprocess.TimeoutExpired("gh", 25)
            return reply()

        with patch.object(jotasks, "gh", side_effect=gh):
            cursor = jotasks.sync_github()
            self.assertEqual(cursor, 1)
            cursor = jotasks.sync_github()
            self.assertEqual(cursor, 2)
            cursor = jotasks.sync_github()
        self.assertEqual(cursor, 1)
        self.assertEqual(attempted, [7, 8, 9, 7])
        self.assertEqual(self.row(3)["github_synced"], 1)

    def test_pending_first_after_fresh_timeout_preserves_both_groups(self):
        self.add_pending(2, -2)
        self.add_pending(3, 0)
        with patch.object(jotasks, "gh", side_effect=subprocess.TimeoutExpired("gh", 25)) as gh:
            cursor = jotasks.sync_github()
        gh.assert_called_once()
        self.assertEqual(cursor, 0)
        self.assertEqual(self.row()["github_synced"], -1)
        with patch.object(jotasks, "gh", side_effect=[
                reply(items=[]), reply(), reply(), reply()]) as gh:
            cursor = jotasks.sync_github()
        self.assertEqual(cursor, 2)
        self.assertEqual([c.args[:2] for c in gh.call_args_list],
                         [("api", "--hostname"), ("issue", "edit"),
                          ("issue", "comment"), ("issue", "edit")])
        self.assertEqual(self.row()["github_synced"], -1)
        self.assertEqual(self.row(2)["github_synced"], 1)
        self.assertEqual(self.row(3)["github_synced"], 1)

    def test_fresh_first_after_pending_timeout_preserves_new_results(self):
        with self.db() as conn:
            conn.execute("UPDATE jobs SET github_synced=-2 WHERE id=1")
        self.add_pending(2, 0)
        with self.db() as conn:
            conn.execute("UPDATE legacy_github_sync_schedule SET pending_first=1")
        with patch.object(jotasks, "gh", side_effect=subprocess.TimeoutExpired("gh", 25)) as gh:
            cursor = jotasks.sync_github()
        gh.assert_called_once()
        self.assertEqual(cursor, 1)
        with patch.object(jotasks, "gh", side_effect=[reply(), reply(), reply(1)]) as gh:
            cursor = jotasks.sync_github()
        self.assertEqual([c.args[:2] for c in gh.call_args_list],
                         [("issue", "comment"), ("issue", "edit"), ("issue", "edit")])
        self.assertEqual(self.row(2)["github_synced"], 1)
        self.assertEqual(self.row()["github_synced"], -2)

    def test_cycle_retains_three_fresh_and_two_pending_limit(self):
        for job_id in (2, 3, 4):
            self.add_pending(job_id, 0)
        for job_id in (5, 6, 7):
            self.add_pending(job_id, -2)
        with patch.object(jotasks, "gh", return_value=reply()) as gh:
            cursor = jotasks.sync_github()
        self.assertEqual(cursor, 6)
        self.assertEqual(gh.call_count, 8)
        self.assertEqual(self.row(4)["github_synced"], 0)
        self.assertEqual(self.row(7)["github_synced"], -2)

    def schedule(self):
        with self.db() as conn:
            return tuple(conn.execute("""SELECT fresh_cursor,pending_cursor,pending_first
                FROM legacy_github_sync_schedule WHERE singleton=1""").fetchone())

    def test_schedule_migration_is_additive_and_idempotent(self):
        original = self.row()
        with self.db() as conn:
            conn.execute("DROP TABLE legacy_github_sync_schedule")
            jotasks._github_sync_create_schema(conn)
        self.assertEqual(self.schedule(), (0, 0, 0))
        with self.db() as conn:
            conn.execute("""UPDATE legacy_github_sync_schedule
                SET fresh_cursor=12,pending_cursor=34,pending_first=1""")
            jotasks._github_sync_create_schema(conn)
        self.assertEqual(self.schedule(), (12, 34, 1))
        self.assertEqual(self.row(), original)

    def test_interruption_after_comment_submission_preserves_no_replay(self):
        self.add_pending(2, -2)
        class Interrupted(BaseException):
            pass

        def interrupted(*args):
            self.assertEqual(args[:2], ("issue", "comment"))
            self.assertEqual(self.row()["github_synced"], -1)
            self.assertEqual(self.schedule(), (1, 0, 1))
            raise Interrupted()

        with patch.object(jotasks, "gh", side_effect=interrupted):
            with self.assertRaises(Interrupted):
                jotasks.sync_github()
        body = jotasks._github_result_body(self.row())
        comments = [{"user": {"login": "jo-reference-owner"}, "body": body}]
        # New invocation; no in-memory state passed in and DB reopened.
        with patch.object(jotasks, "gh", side_effect=[
                reply(items=comments), reply(), reply()]) as gh:
            jotasks.sync_github()
        self.assertEqual([c.args[:2] for c in gh.call_args_list],
                         [("api", "--hostname"), ("issue", "edit"), ("issue", "edit")])
        self.assertEqual(self.schedule(), (1, 2, 0))
        self.assertEqual(self.row()["github_synced"], 1)
        self.assertEqual(self.row(2)["github_synced"], 1)

    def test_repeated_interruptions_rotate_pending_across_reopened_connections(self):
        with self.db() as conn:
            conn.execute("UPDATE jobs SET github_synced=-2 WHERE id=1")
        self.add_pending(2, -2)
        self.add_pending(3, -2)
        class Interrupted(BaseException):
            pass
        visited = []

        def interrupt_label(*args):
            self.assertEqual(args[:2], ("issue", "edit"))
            visited.append(int(args[2]))
            raise Interrupted()

        with patch.object(jotasks, "gh", side_effect=interrupt_label):
            for expected in (1, 2, 3, 1):
                with self.assertRaises(Interrupted):
                    jotasks.sync_github()
                self.assertEqual(self.schedule()[1], expected)
        self.assertEqual(visited, [7, 8, 9, 7])
        self.assertTrue(all(self.row(i)["github_synced"] == -2 for i in (1, 2, 3)))

    def test_malformed_fresh_rows_do_not_starve_valid_result(self):
        for i in (2, 3, 4):
            self.add_pending(i, 0)
        with self.db() as conn:
            for i in (1, 2, 3):
                conn.execute("UPDATE jobs SET source_ref=? WHERE id=?", (f"bad:{i}", i))
        with patch.object(jotasks, "gh", return_value=reply()) as gh:
            jotasks.sync_github()
            gh.assert_not_called()
            self.assertEqual(self.schedule()[0], 3)
            jotasks.sync_github()
        self.assertEqual([c.args[:2] for c in gh.call_args_list],
                         [("issue", "comment"), ("issue", "edit")])
        self.assertEqual(self.row(4)["github_synced"], 1)

    def test_storage_checkpoint_failure_stops_before_transport(self):
        with patch.object(jotasks, "_github_sync_checkpoint",
                          side_effect=sqlite3.OperationalError("storage failure")), \
             patch.object(jotasks, "gh") as gh:
            with self.assertRaises(sqlite3.OperationalError):
                jotasks.sync_github()
        gh.assert_not_called()
        self.assertEqual(self.row()["github_synced"], 0)

    def test_empty_cycle_does_not_change_schedule(self):
        with self.db() as conn:
            conn.execute("UPDATE jobs SET github_synced=1")
        before = self.schedule()
        with patch.object(jotasks, "gh") as gh:
            jotasks.sync_github()
        gh.assert_not_called()
        self.assertEqual(self.schedule(), before)

    def test_backlog_120_jobs_with_transient_failures_and_interruptions(self):
        # Ten permanently uncertain legacy results must never be resent.
        # Ten label-only retries plus 100 new results must finish.
        with self.db() as conn:
            conn.execute("UPDATE jobs SET github_synced=-1 WHERE id=1")
            conn.executemany("INSERT INTO jobs VALUES (?,'github',?,1,'done','finished','result',?)",
                             [(i, f"github:{i + 6}", -1 if i<=10 else -2 if i<=20 else 0)
                              for i in range(2,121)])
        comments = {}
        posts = Counter()
        labels = Counter()
        completed_labels = set()
        interruptions = 0
        calls = 0
        class Interrupted(BaseException):
            pass

        def gh(*args):
            nonlocal calls
            calls += 1
            if args[0] == "api":
                job_id = int(args[3].split("/")[4]) - 6
                self.assertEqual(self.row(job_id)["github_synced"], -1)
                return reply(items=comments.get(job_id, []))
            job_id = int(args[2]) - 6
            if args[:2] == ("issue", "comment"):
                self.assertGreater(job_id, 20)
                self.assertEqual(self.row(job_id)["github_synced"], -1)
                posts[job_id] += 1
                self.assertEqual(posts[job_id], 1)
                body = args[-1]
                comments[job_id] = [{"user": {"login": "jo-reference-owner"}, "body": body}]
                # Remote accepted the write; local acknowledgement was lost.
                if job_id % 11 == 0:
                    raise Interrupted()
                if job_id % 7 == 0:
                    raise subprocess.TimeoutExpired("gh", 25)
                return reply()
            self.assertEqual(args[:2], ("issue", "edit"))
            self.assertEqual(self.row(job_id)["github_synced"], -2)
            labels[job_id] += 1
            completed_labels.add(job_id)
            if job_id % 5 == 0 and labels[job_id] == 1:
                raise subprocess.TimeoutExpired("gh", 25)
            return reply()

        with patch.object(jotasks, "gh", side_effect=gh):
            for _ in range(180):
                before = calls
                try:
                    jotasks.sync_github()
                except Interrupted:
                    # New invocation reads scheduling and delivery state
                    # from SQLite; no in-memory cursor is carried forward.
                    interruptions += 1
                self.assertLessEqual(calls - before, 10)
                with self.db() as conn:
                    remaining = conn.execute("""SELECT count(*) FROM jobs
                        WHERE id>10 AND github_synced!=1""").fetchone()[0]
                if not remaining:
                    break
            else:
                self.fail("recoverable backlog did not drain within cycle budget")
        self.assertEqual(set(posts), set(range(21,121)))
        self.assertTrue(all(n == 1 for n in posts.values()))
        self.assertEqual(completed_labels, set(range(11,121)))
        self.assertGreater(interruptions, 0)
        self.assertTrue(all(labels[i] == 2 for i in range(15,121,5)))
        with self.db() as conn:
            counts = dict(conn.execute("SELECT github_synced,count(*) FROM jobs GROUP BY github_synced"))
            self.assertEqual(counts, {-1:10, 1:110})
            self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0], "ok")

    def test_readback_does_not_confirm_match_beyond_bounded_page(self):
        with self.db() as conn:
            conn.execute("UPDATE jobs SET github_synced=-1 WHERE id=1")
        exact = {"user": {"login": "jo-reference-owner"}, "body": jotasks._github_result_body(self.row())}
        comments = [{"user": {"login": "other"}, "body": "synthetic"} for _ in range(100)]
        with patch.object(jotasks, "gh", return_value=reply(items=comments+[exact])) as gh:
            jotasks.sync_github()
        gh.assert_called_once()
        self.assertEqual(self.row()["github_synced"], -1)


if __name__ == "__main__":
    unittest.main()
