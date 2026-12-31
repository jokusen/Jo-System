"""Existing owner tables, real local SQLite and synthetic metadata only."""
from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import codex_jobs as jobs
import jotasks
import ai_software
from diagnostics.offline_http_metadata import response_metadata_claim as claim


class ClaimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.dbpath=self.root/"jobs.sqlite3"
        self.cfg=self.root/"cfg"
        self.data=self.root/"data"
        paths=patch.multiple(jotasks,DATA=self.data,DB=self.data/"jobs.sqlite3",
             CFG=self.cfg,CONF=self.cfg/"config.json",BOOT=self.cfg/"pairing-code.txt")
        paths.start();self.addCleanup(paths.stop)
        jotasks.init()
        self.task=jobs.Task("a"*32,"b"*40,kind=ai_software.KIND,
                            timeout_seconds=120,external_grant_id="c"*32)
        self.runtime=SimpleNamespace(grant_id="c"*32,model="gpt-6.2-sol",
                                     scratch_root=self.root)
        with jotasks.db() as conn:
            self.job=jobs.enqueue(conn,self.task,"2026-12-15T00:00:00Z")
            conn.execute("UPDATE jobs SET status='running',attempts=1 WHERE id=?",(self.job,))
            conn.execute("UPDATE codex_tasks SET phase='STARTING' WHERE job_id=?",(self.job,))
        self.diag=self.root/"http-diagnostics"
        self.raw=(b"HTTP/2 200\r\nX-Request-ID: req_0123456789abcdef\r\n"
                  b"Content-Type: text/event-stream\r\nSet-Cookie: PRIVATE\r\n\r\n")

    def bind(self):
        value=claim.begin(jotasks.db,self.job,self.task,self.runtime)
        self.assertIsNotNone(value);self.addCleanup(value.close)
        return value

    def test_exact_claim_and_single_private_record(self):
        bound=self.bind()
        marker=json.loads((self.diag/f"claim-{self.job}.json").read_text())
        self.assertTrue(bound.record(self.raw,b"200\ttext/event-stream\n"))
        path=self.diag/f"job-{self.job}.json";raw=path.read_bytes();record=json.loads(raw)
        self.assertEqual(record["client_request_id"],marker["client_request_id"])
        self.assertEqual(record["job_id"],self.job)
        self.assertEqual(record["response_block_binding"],"MATCHED")
        self.assertEqual(record["x_request_id"],"req_0123456789abcdef")
        self.assertNotIn(b"PRIVATE",raw);self.assertNotIn(self.task.external_grant_id.encode(),raw)
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        self.assertEqual(self.diag.stat().st_mode&0o777,0o700)
        self.assertFalse(bound.record(None,b"200\t\n"))
        bound.close()
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))
        self.assertEqual(path.read_bytes(),raw)

    def test_mismatch_and_uncommitted_claim_rejected(self):
        for task in (replace(self.task,request_id="d"*32),replace(self.task,parent_sha="e"*40)):
            self.assertIsNone(claim.begin(jotasks.db,self.job,task,self.runtime))
        self.assertIsNone(claim.begin(jotasks.db,self.job+1,self.task,self.runtime))
        wrong=SimpleNamespace(grant_id="d"*32,model=self.runtime.model,scratch_root=self.root)
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,wrong))
        with jotasks.db() as conn:
            conn.execute("UPDATE codex_tasks SET progress='uncommitted'")
            @contextmanager
            def same_connection():
                yield conn
            self.assertIsNone(claim.begin(same_connection,self.job,self.task,self.runtime))
        self.assertFalse(self.diag.exists())

    def test_cancelled_and_recovered_claims_do_not_publish_or_rebind(self):
        bound=self.bind()
        with jotasks.db() as conn:
            conn.execute("UPDATE codex_tasks SET cancel_requested=1 WHERE job_id=?",(self.job,))
        self.assertFalse(bound.record(self.raw,b"200\ttext/event-stream\n"))
        bound.close()
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))
        with jotasks.db() as conn:
            jobs.recover(conn,"2026-12-15T00:00:01Z")
            row=conn.execute("SELECT phase,receipt FROM codex_tasks WHERE job_id=?",(self.job,)).fetchone()
            self.assertEqual(row["phase"],"UNCERTAIN")
            self.assertEqual(json.loads(row["receipt"])["reason"],"OWNER_RESTART_NO_REPLAY")
            self.assertEqual(conn.execute("SELECT count(*) FROM codex_external_grants").fetchone()[0],1)
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))
        self.assertFalse((self.diag/f"job-{self.job}.json").exists())

    def test_missing_capture_is_not_missing_header(self):
        bound=self.bind()
        self.assertTrue(bound.record(None,b"200\t\n"))
        value=json.loads((self.diag/f"job-{self.job}.json").read_text())
        self.assertEqual(value["response_block_binding"],"UNAVAILABLE")
        self.assertEqual(value["header_content_type_state"],"UNVERIFIED")

    def test_private_directory_and_capacity_fail_closed(self):
        outside=self.root/"outside";outside.mkdir(mode=0o700)
        self.diag.symlink_to(outside,target_is_directory=True)
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))
        self.assertEqual(list(outside.iterdir()),[])
        self.diag.unlink();self.diag.mkdir(mode=0o755)
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))
        self.diag.chmod(0o700)
        (self.diag/"existing").touch()
        with patch.object(claim,"MAX_ARTIFACTS",3):
            self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))
        self.assertEqual([p.name for p in self.diag.iterdir()],["existing"])

    def test_no_second_attempt_binding(self):
        with jotasks.db() as conn:
            conn.execute("UPDATE jobs SET attempts=2 WHERE id=?",(self.job,))
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))
        self.assertFalse(self.diag.exists())

    def test_orphan_final_and_noncanonical_contract_never_rebound(self):
        self.diag.mkdir(mode=0o700)
        path=self.diag/f"job-{self.job}.json";path.write_text("existing")
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))
        self.assertEqual(path.read_text(),"existing")
        self.assertFalse((self.diag/f"claim-{self.job}.json").exists())
        path.unlink()
        with jotasks.db() as conn:
            conn.execute("UPDATE codex_tasks SET contract=contract||' ' WHERE job_id=?",(self.job,))
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))

    def test_explicit_config_root_keeps_strict_ancestry_and_no_fallback(self):
        # Match the observed host topology without modifying host permissions.
        shared=self.root/"shared";shared.mkdir(mode=0o775);shared.chmod(0o775)
        scratch=shared/"scratch";scratch.mkdir(mode=0o700)
        self.runtime.scratch_root=scratch
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))
        self.runtime.diagnostic_root=self.cfg
        bound=self.bind()
        self.assertTrue(bound.record(self.raw,b"200\ttext/event-stream\n"))
        self.assertTrue((self.cfg/"http-diagnostics"/f"job-{self.job}.json").is_file())
        self.assertFalse((scratch/"http-diagnostics").exists())
        bound.close()

    def test_explicit_rejected_root_does_not_fall_back_to_private_scratch(self):
        shared=self.root/"shared";shared.mkdir(mode=0o775);shared.chmod(0o775)
        cfg=shared/"config";cfg.mkdir(mode=0o700)
        self.runtime.diagnostic_root=cfg
        self.assertIsNone(claim.begin(jotasks.db,self.job,self.task,self.runtime))
        self.assertFalse((cfg/"http-diagnostics").exists())
        self.assertFalse(self.diag.exists())
