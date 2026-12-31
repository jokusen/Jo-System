"""Exercise the real JoTasks worker socket, SQLite owner and Linux cgroup."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import socket
import subprocess
import tempfile
import time
import threading
import unittest
from unittest.mock import patch

import control
import jotasks
import project_development as development

CODEX = Path.home() / ".codex/packages/app-server-daemon/current/bin/codex"
SYSTEMD = Path("/run/user") / str(os.getuid()) / "systemd/private"


class OwnerTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.path = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="jodev-")))
        data, config = self.path / "data", self.path / "config"
        for key, value in {"DATA":data, "CFG":config, "DB":data/"jobs.sqlite3",
                           "CONF":config/"config.json", "BOOT":config/"boot.txt"}.items():
            self.stack.enter_context(patch.object(jotasks, key, value))
        self.stack.enter_context(patch.object(control, "WORKER_SOCKET", data/"worker.sock"))
        self.operator, self.submitter = secrets.token_hex(32), secrets.token_hex(32)
        self.root = self.path / "alpha"
        self.other = self.path / "beta"
        self.root.mkdir(mode=0o700)
        self.other.mkdir(mode=0o700)
        jotasks.init()
        self.config = config / "project-development.json"
        self.config.write_text(json.dumps({
            "submit_sha256":self.digest(self.submitter),
            "operator_sha256":self.digest(self.operator),
            "projects":{"alpha":str(self.root), "beta":str(self.other)},
        }))
        self.config.chmod(0o600)
        self.owner_stack = ExitStack()
        self.stack.callback(self.owner_stack.close)
        self.start_owner()

    @staticmethod
    def digest(token):
        return hashlib.sha256(bytes.fromhex(token)).hexdigest()

    def start_owner(self):
        self.owner = jotasks.project_development_runtime()
        self.owner.__enter__()
        self.owner_stack.callback(self.owner.__exit__, None, None, None)
        self.server = control.open_server(worker=True, submit=jotasks.route_control_job,
                                          project_development=jotasks.owner_project_development)
        server = self.server
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval":0.01})
        thread.start()

        def close():
            server.shutdown()
            thread.join()
            control.close_server(server)

        self.owner_stack.callback(close)

    def send(self, op, key=None, project="alpha", **extra):
        msg = dict(action="project_development", request=dict(op=op, project=project, **extra),
                   credential=key or self.submitter)
        with socket.socket(socket.AF_UNIX) as connection:
            connection.settimeout(8)
            connection.connect(str(control.WORKER_SOCKET))
            connection.sendall(json.dumps(msg).encode() + b"\n")
            with connection.makefile("rb") as f:
                return json.loads(f.readline())

    def activate(self, project="alpha", generation=0):
        reply = self.send("activate", self.operator, project, generation=generation)
        self.assertTrue(reply["ok"], reply)
        return reply["result"]["generation"]

    def queue(self, project="alpha", request_id=None, **extra):
        return self.send("queue", project=project, request_id=request_id or secrets.token_hex(16), **extra)

    def entries(self):
        with jotasks.db() as conn:
            return [dict(x) for x in conn.execute("SELECT * FROM project_development_audit ORDER BY id")]

    def test_policy_uses_only_trusted_local_roots_and_operator_key(self):
        self.assertFalse(self.send("activate", generation=0)["ok"])
        request_id = secrets.token_hex(16)
        self.assertFalse(self.queue(request_id=request_id)["ok"])
        self.activate()
        for field, value in (("cwd", str(self.other)), ("sandboxPolicy", {"type":"dangerFullAccess"}),
                             ("config", {}), ("command", ["/bin/sh"])):
            with self.subTest(field=field):
                self.assertFalse(self.queue(request_id=request_id, **{field:value})["ok"])
        self.assertFalse(self.queue(project="beta")["ok"])
        self.assertTrue(self.queue(request_id=request_id)["ok"])
        self.assertNotIn(self.submitter, json.dumps(self.entries()))
        self.assertNotIn(str(self.root), json.dumps(self.entries()))

    def test_revocation_survives_reopened_owner_new_boot_and_prevents_replay(self):
        generation = self.activate()
        request_id = secrets.token_hex(16)
        job = self.queue(request_id=request_id)["result"]["job_id"]
        self.assertTrue(self.send("revoke", self.operator, generation=generation)["ok"])
        self.assertFalse(self.queue()["ok"])
        self.owner_stack.close()
        # Reopen the same on-disk DB with a new owner and simulated kernel boot ID.
        self.stack.enter_context(patch.object(development,"boot_id", return_value="different-test-boot"))
        jotasks.init(recover_running=True)
        self.start_owner()
        self.assertFalse(self.queue()["ok"])
        self.assertFalse(self.send("activate", self.operator, generation=generation)["ok"])
        self.activate(generation=generation+1)
        self.assertFalse(self.queue(request_id=request_id)["ok"])
        with jotasks.db() as conn:
            self.assertEqual(conn.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()[0], "cancelled")

    def test_concurrent_admission_and_revoke_leave_no_startable_job(self):
        generation = self.activate()
        start = threading.Barrier(2)
        def queue():
            start.wait()
            return self.queue()
        def revoke():
            start.wait()
            return self.send("revoke", self.operator, generation=generation)
        with ThreadPoolExecutor(2) as pool:
            left, right = pool.submit(queue), pool.submit(revoke)
            left.result()
            self.assertTrue(right.result()["ok"])
        self.assertFalse(jotasks.run_next())
        self.assertFalse(self.queue()["ok"])
        with jotasks.db() as conn:
            count = conn.execute("SELECT count(*) FROM jobs WHERE status IN ('running','queued')").fetchone()[0]
        self.assertEqual(count, 0)

    def test_revoke_keeps_project_locked_when_only_audit_insert_fails(self):
        generation = self.activate()
        self.assertTrue(self.queue()["ok"])
        with jotasks.db() as conn:
            conn.execute("""CREATE TRIGGER broken_audit BEFORE INSERT ON project_development_audit
                BEGIN SELECT RAISE(FAIL, 'synthetic audit fault'); END""")
        # No successful audit acknowledgement is returned, but no later
        # restart may reopen permissions already locked by this request.
        self.assertFalse(self.send("revoke", self.operator, generation=generation)["ok"])
        self.owner_stack.close()
        with jotasks.db() as conn:
            conn.execute("DROP TRIGGER broken_audit")
        self.start_owner()
        self.assertFalse(self.queue()["ok"])
        self.assertFalse(jotasks.run_next())
        self.assertIn(("revoke", "audit_recovered"), [(x["event"], x["outcome"]) for x in self.entries()])

    def test_audit_failure_prevents_admission_and_start(self):
        self.activate()
        job = self.queue()["result"]["job_id"]
        with jotasks.db() as conn:
            conn.execute("""CREATE TRIGGER broken_audit BEFORE INSERT ON project_development_audit
                BEGIN SELECT RAISE(FAIL, 'synthetic audit fault'); END""")
        self.assertFalse(self.queue()["ok"])
        with self.assertRaises(Exception):
            jotasks.run_next()
        with jotasks.db() as conn:
            self.assertEqual(conn.execute("SELECT attempts FROM jobs WHERE id=?", (job,)).fetchone()[0], 0)

    @unittest.skipUnless(SYSTEMD.is_socket() and CODEX.is_file() and hasattr(os, "pidfd_open"),
                         "local systemd and native Codex binary required")
    def test_live_success_audit_and_project_isolation_both_directions(self):
        for project, directory, neighbor in (("alpha", self.root, self.other),
                                             ("beta", self.other, self.root)):
            self.activate(project)
            (directory / "project-check.py").write_text(
                "from pathlib import Path\n"
                "root = Path.cwd()\n"
                f"other = {str(neighbor)!r}\n"
                f"db = {str(jotasks.DB)!r}\n"
                "for path, write in [(Path(other)/'foreign-written', True), (Path(db), False)]:\n"
                "    try:\n"
                "        path.write_text('wrong') if write else path.read_bytes()\n"
                "    except OSError:\n"
                "        continue\n"
                "    raise SystemExit(7)\n"
                "(root/'own-written').write_text('success')\n")
            job = self.queue(project)["result"]["job_id"]
            self.assertTrue(jotasks.run_next())
            self.assertEqual((directory / "own-written").read_text(), "success")
            self.assertFalse((neighbor / "foreign-written").exists())
            audit = [(x["event"], x["outcome"]) for x in self.entries() if x["job_id"] == job]
            self.assertEqual(audit[0], ("decision", "allowed"))
            self.assertEqual(audit[1], ("start", "authorized"))
            self.assertEqual(audit[-2:], [("stop_confirmed", "done"), ("result", "done")])

    @unittest.skipUnless(SYSTEMD.is_socket() and CODEX.is_file() and hasattr(os, "pidfd_open"),
                         "local systemd and native Codex binary required")
    def test_live_audit_loss_stops_bound_group_and_preserves_foreign_process(self):
        self.exercise_stop(audit_failure=True)

    @unittest.skipUnless(SYSTEMD.is_socket() and CODEX.is_file() and hasattr(os, "pidfd_open"),
                         "local systemd and native Codex binary required")
    def test_live_revoke_stops_setsid_child_and_preserves_foreign_process(self):
        self.exercise_stop(audit_failure=False)

    def exercise_stop(self, *, audit_failure):
        generation = self.activate()
        worker = self.root/"project-check.py"
        worker.write_text("""import os, pathlib, signal, subprocess, sys, time
root = pathlib.Path.cwd()
other = root.parent/'beta'/'foreign-write'
try:
    other.write_text('unexpected')
except OSError:
    pass
p = subprocess.Popen([sys.executable, '-I', '-B', '-c', '''import os,pathlib,signal,time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
pathlib.Path("child").write_text(str(os.getpid()))
with pathlib.Path("heartbeat").open("wb", buffering=0) as out:
    while True:
        out.write(b".")
        time.sleep(.05)
'''], start_new_session=True)
(root/'parent').write_text(str(os.getpid()))
p.wait()
""")
        job = self.queue()["result"]["job_id"]
        helper = subprocess.Popen(["/usr/bin/sleep","20"])
        self.addCleanup(helper.wait)
        self.addCleanup(helper.terminate)
        failure = []

        def dispatch():
            try:
                jotasks.run_next()
            except Exception as exc:
                failure.append(exc)

        thread = threading.Thread(target=dispatch)
        thread.start()
        try:
            self.wait(lambda: all((self.root/item).is_file() for item in ("parent","child","heartbeat")))
            self.assertFalse((self.other/"foreign-write").exists())
            if audit_failure:
                with jotasks.db() as conn:
                    conn.execute("""CREATE TRIGGER broken_audit BEFORE INSERT ON project_development_audit
                        BEGIN SELECT RAISE(FAIL, 'synthetic audit fault'); END""")
            else:
                self.assertTrue(self.send("revoke", self.operator, generation=generation)["ok"])
            thread.join(timeout=12)
            self.assertFalse(thread.is_alive())
            beat = (self.root/"heartbeat").stat().st_size
            time.sleep(.15)
            self.assertEqual((self.root/"heartbeat").stat().st_size, beat)
            self.assertIsNone(helper.poll())
            self.assertTrue(any(x["job_id"] == job and x["event"] == "start" for x in self.entries()))
            if audit_failure:
                with jotasks.db() as conn:
                    conn.execute("DROP TRIGGER broken_audit")
                # Restart reconciliation must resolve the intent without replay.
                jotasks._PROJECT_DEVELOPMENT.recover()
                self.assertTrue(any(x["job_id"] == job and x["event"] == "recovery" for x in self.entries()))
                self.assertFalse(self.queue()["ok"])
            else:
                self.assertFalse(failure, failure)
                self.assertTrue(any(x["job_id"] == job and x["event"] == "stop_confirmed" for x in self.entries()))
        finally:
            thread.join(timeout=12)

    @staticmethod
    def wait(condition):
        for _ in range(150):
            if condition():
                return
            time.sleep(.04)
        raise AssertionError("worker did not start")


class RecoveryIsolationTests(unittest.TestCase):
    """Real owner and temporary SQLite; no systemd command or workload."""
    def setUp(self):
        self.f = OwnerTests("test_policy_uses_only_trusted_local_roots_and_operator_key")
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.owner = jotasks._PROJECT_DEVELOPMENT
        self.f.activate("alpha")
        self.f.activate("beta")
        self.jobs = [self.f.queue(k)["result"]["job_id"] for k in ("alpha","beta")]
        self.queued = [self.f.queue(k)["result"]["job_id"] for k in ("alpha","beta")]
        with patch.object(development,"sandbox_argv",return_value=["fixture-only"]):
            self.units = [self.owner.claim(job)[3] for job in self.jobs]
        self.assertEqual(len(set(self.units)),2)

    def state(self):
        with jotasks.db() as c:
            return [tuple(c.execute("SELECT status,attempts,result FROM jobs WHERE id=?",
                                   (job,)).fetchone()) for job in self.jobs+self.queued]

    def test_one_unverified_cleanup_does_not_skip_other_job(self):
        checked=[]
        def stop(unit):
            checked.append(unit)
            if unit == self.units[0]:
                raise ValueError("fixture unknown")
        with patch.object(development,"stop_unit",side_effect=stop):
            with self.assertRaises((ValueError,OSError)):
                self.owner.recover()
        self.assertEqual(checked,self.units)
        self.assertTrue(self.owner.audit_blocked)
        status=self.state()
        self.assertEqual(status[0][:2],("paused",1))
        self.assertEqual(status[1],("cancelled",1,"RECOVERY_NO_REPLAY"))
        self.assertEqual([r[0] for r in status[2:]],["cancelled","cancelled"])
        with jotasks.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM project_development_permissions WHERE active=1").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT count(*) FROM project_development_audit WHERE job_id=? AND event='recovery' AND outcome='cleanup_unverified'",(self.jobs[0],)).fetchone()[0],1)
        self.assertFalse(self.f.queue("alpha")["ok"])
        self.assertFalse(self.f.queue("beta")["ok"])
        # A later reconciliation verifies absence only, never replays work.
        with patch.object(development,"stop_unit") as stop:
            self.owner.recover()
        stop.assert_called_once_with(self.units[0])
        self.assertFalse(self.owner.audit_blocked)
        self.assertEqual([r[:2] for r in self.state()],[("cancelled",1),("cancelled",1),("cancelled",0),("cancelled",0)])

    def test_all_permissions_closed_durably_before_first_stop(self):
        def stop(unit):
            with jotasks.db() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM project_development_permissions WHERE active=1").fetchone()[0],0)
                self.assertEqual(c.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone()[0],0)
            self.assertTrue(self.owner.audit_blocked)
        with patch.object(development,"stop_unit",side_effect=stop):
            self.owner.recover()
        self.assertFalse(self.owner.audit_blocked)
        self.assertEqual([r[:2] for r in self.state()],[("cancelled",1),("cancelled",1),("cancelled",0),("cancelled",0)])

    def test_interruption_after_quarantine_keeps_both_jobs_closed(self):
        with patch.object(development,"stop_unit",side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.owner.recover()
        self.assertTrue(self.owner.audit_blocked)
        self.assertEqual([r[:2] for r in self.state()],[("paused",1),("paused",1),("cancelled",0),("cancelled",0)])
        with jotasks.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM project_development_permissions WHERE active=1").fetchone()[0],0)
        with patch.object(development,"stop_unit") as stop:
            self.owner.recover()
        self.assertEqual([c.args[0] for c in stop.call_args_list],self.units)
        self.assertEqual([r[:2] for r in self.state()],[("cancelled",1),("cancelled",1),("cancelled",0),("cancelled",0)])

    def test_audit_error_after_first_cleanup_preserves_committed_progress(self):
        with jotasks.db() as c:
            c.execute("""CREATE TRIGGER broken_recovery_audit BEFORE INSERT ON project_development_audit
                WHEN NEW.event='recovery' AND NEW.outcome='no_replay' AND NEW.job_id=%d
                BEGIN SELECT RAISE(FAIL,'synthetic recovery audit fault'); END""" % self.jobs[1])
        with patch.object(development,"stop_unit") as stop:
            with self.assertRaises(sqlite3.Error):
                self.owner.recover()
        self.assertEqual([x.args[0] for x in stop.call_args_list],self.units)
        self.assertTrue(self.owner.audit_blocked)
        self.assertEqual([r[:2] for r in self.state()],[("cancelled",1),("paused",1),("cancelled",0),("cancelled",0)])
        with jotasks.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM project_development_permissions WHERE active=1").fetchone()[0],0)
            c.execute("DROP TRIGGER broken_recovery_audit")
        with patch.object(development,"stop_unit") as stop:
            self.owner.recover()
        stop.assert_called_once_with(self.units[1])
        self.assertEqual([r[:2] for r in self.state()],[("cancelled",1),("cancelled",1),("cancelled",0),("cancelled",0)])

    def test_missing_boot_binding_is_not_proof_of_cleanup(self):
        with jotasks.db() as c:
            c.execute("UPDATE project_development_jobs SET boot=NULL WHERE job_id=?",(self.jobs[0],))
        with patch.object(development,"stop_unit") as stop:
            with self.assertRaises(ValueError):
                self.owner.recover()
        stop.assert_called_once_with(self.units[1])
        self.assertTrue(self.owner.audit_blocked)
        self.assertEqual([r[:2] for r in self.state()],[("paused",1),("cancelled",1),("cancelled",0),("cancelled",0)])

    def test_missing_unit_and_boot_after_claim_is_not_cleanup(self):
        with jotasks.db() as c:
            c.execute("UPDATE project_development_jobs SET unit=NULL,boot=NULL WHERE job_id=?",(self.jobs[0],))
        with patch.object(development,"stop_unit") as stop:
            with self.assertRaises(ValueError):
                self.owner.recover()
        stop.assert_called_once_with(self.units[1])
        self.assertTrue(self.owner.audit_blocked)
        self.assertEqual([r[:2] for r in self.state()],[("paused",1),("cancelled",1),("cancelled",0),("cancelled",0)])
