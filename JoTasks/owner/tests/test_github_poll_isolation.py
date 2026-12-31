"""Offline regression for legacy issue polling and local queue independence."""
import json
import sqlite3
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import jotasks


def issue(number):
    return {"number": number, "title": "Synthetic", "author": {"login": "jo-reference-owner"},
            "body": "JOTASK/1\n" + json.dumps({"kind": "system"})}


def response(items):
    return SimpleNamespace(returncode=0, stdout=json.dumps(items), stderr="")


class GithubPollIsolationTests(unittest.TestCase):
    def config(self):
        return {"github_enabled": True, "github_repo": jotasks.REPO}

    def test_transport_timeout_does_not_skip_local_worker_or_trigger_recovery(self):
        # Three cycles, less than the next normal 90-second poll interval.
        stop = SimpleNamespace(wait=unittest.mock.Mock(side_effect=[False, False, False, True]))
        with patch.object(jotasks, "read_conf", return_value=self.config()), \
             patch.object(jotasks.time, "monotonic", return_value=1000), \
             patch.object(jotasks, "gh", side_effect=subprocess.TimeoutExpired("gh", 25)) as gh, \
             patch.object(jotasks, "run_next", return_value=False) as local, \
             patch.object(jotasks, "sync_github"), \
             patch.object(jotasks.jocontrol_workflow, "recover_abandoned") as recovery, \
             patch.object(jotasks.codex_jobs, "recover") as codex_recovery:
            jotasks.worker(stop)
        self.assertEqual(local.call_count, 3)
        gh.assert_called_once()
        recovery.assert_not_called()
        codex_recovery.assert_not_called()

    def test_missing_cli_is_a_poll_failure_not_a_local_job_failure(self):
        with patch.object(jotasks, "read_conf", return_value=self.config()), \
             patch.object(jotasks, "gh", side_effect=FileNotFoundError), \
             patch.object(jotasks, "add_job") as add:
            jotasks.poll_github()
        add.assert_not_called()

    def test_malformed_items_do_not_hide_a_valid_following_issue(self):
        malformed = [None, {"author": None}, {"author": {"login": 1}},
                     {"author": {"login": "jo-reference-owner"}, "body": []}]
        with patch.object(jotasks, "read_conf", return_value=self.config()), \
             patch.object(jotasks, "gh", side_effect=[response(malformed + [issue(7)]), response([])]) as gh, \
             patch.object(jotasks, "add_job") as add:
            jotasks.poll_github()
        add.assert_called_once_with("system", "Synthetic", 50, origin="github", source_ref="github:7")
        self.assertEqual(gh.call_count, 2)

    def test_label_timeout_keeps_persisted_job_and_returns_without_repeating_edit(self):
        with patch.object(jotasks, "read_conf", return_value=self.config()), \
             patch.object(jotasks, "gh", side_effect=[response([issue(7), issue(8)]),
                                                     subprocess.TimeoutExpired("gh", 25)]) as gh, \
             patch.object(jotasks, "add_job", return_value=42) as add:
            jotasks.poll_github()
        add.assert_called_once_with("system", "Synthetic", 50, origin="github", source_ref="github:7")
        self.assertEqual(gh.call_count, 2)

    def test_storage_errors_still_propagate(self):
        with patch.object(jotasks, "read_conf", return_value=self.config()), \
             patch.object(jotasks, "gh", return_value=response([issue(7)])) as gh, \
             patch.object(jotasks, "add_job", side_effect=sqlite3.OperationalError("storage failure")):
            with self.assertRaises(sqlite3.OperationalError):
                jotasks.poll_github()
        gh.assert_called_once()

    def test_idle_sync_runs_even_when_handoff_watch_consumes_poll_window(self):
        clock = [1000]
        events = []
        cycles = [0]

        def wait(_seconds):
            cycles[0] += 1
            if cycles[0] == 2:
                clock[0] += 181
            elif cycles[0] > 2:
                clock[0] += 2
            return cycles[0] > 4

        def slow_poll():
            events.append("poll")
            clock[0] += 25

        def slow_watch(*args):
            events.append("watch")
            clock[0] += 25
            return 0

        def local():
            events.append("local")
            return False

        def sync():
            events.append("sync")

        with patch.object(jotasks.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(jotasks, "poll_github", side_effect=slow_poll), \
             patch.object(jotasks.jocontrol_handoff, "monitor_once", side_effect=slow_watch), \
             patch.object(jotasks, "run_next", side_effect=local), \
             patch.object(jotasks, "sync_github", side_effect=sync):
            jotasks.worker(SimpleNamespace(wait=wait))
        self.assertEqual(events, ["poll", "local", "sync",
                                  "poll", "watch", "local", "sync",
                                  "local", "local"])


if __name__ == "__main__":
    unittest.main()
