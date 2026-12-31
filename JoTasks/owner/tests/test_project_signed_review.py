"""Actual Ed25519 signatures with disposable keys and SQLite fixtures."""
from dataclasses import replace
from pathlib import Path
import os
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import project_prelaunch_contract as c
import project_prelaunch_decision as d
import project_prelaunch_journal as j
import project_signed_review as s

class SignedReviewTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.key=self.root/"fixture.key"
        self.public=self.make_key(self.key)
        self.pin=s.digest(self.public)
        self.intent=c.Intent(7,"1"*32,"alpha",2,"2"*64,
            "01234567-0123-4567-89ab-0123456789ab",
            "jotasks-project-"+"3"*32+".service",c.SOURCE_DIGEST,c.SHA256,
            "4"*64,1030,5030)
        self.measured=c.Observation(self.intent,c.Process("5"*32,42,1234,17,99,(10,11,12,13)),
            "exact_held_bootstrap",999,4999,True,True,True,True,True,True)
        self.current=replace(self.measured,checked_at=1001,checked_boot=5001)
        self.clock=dict(now=1001,boot_now=5001,boot=self.intent.boot,revoked=False)
        self.gate=self.new_gate()
        self.conn=sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.execute(j.FIXTURE_SCHEMA)
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            j.reserve(self.conn,self.intent)
            j.observe(self.conn,self.intent,self.measured,**self.clock)
            j.register_signed_fixture(self.conn,self.intent,self.gate)

    def make_key(self,path):
        subprocess.run([s.OPENSSL,"genpkey","-algorithm","ED25519","-out",str(path)],
                       check=True,capture_output=True,timeout=5)
        return subprocess.check_output([s.OPENSSL,"pkey","-in",str(path),"-pubout","-outform","DER"],timeout=5)

    def new_gate(self):
        return s.FixtureChallenge(self.intent,self.measured,key=self.public,pin=self.pin,
                                  now=1000,boot_now=5000,boot=self.intent.boot,revoked=False)

    def record(self,**changes):
        return dict(schema=d.SCHEMA,decision_id="a"*32,intent_digest=d.digest(self.intent),
                    observation_digest=d.digest(self.measured),checked_at=1000,checked_boot=5000,
                    expires_at=1020,expires_boot=5020,mode="review_only")|changes

    def sign(self,gate=None,key=None,record=None):
        value={"schema":s.SCHEMA,"challenge_sha256":s.digest((gate or self.gate).challenge),
               "decision":self.record() if record is None else record}
        msg=self.root/"message"; msg.write_bytes(s.DOMAIN+s.encode(value))
        sig=subprocess.check_output([s.OPENSSL,"pkeyutl","-sign","-inkey",str(key or self.key),
                                      "-rawin","-in",str(msg)],timeout=5)
        return s.encode({**value,"signature":sig.hex()})

    def consume(self,raw,gate=None,current=None,**changes):
        return (gate or self.gate).consume(raw,self.intent,self.measured,current or self.current,**(self.clock|changes))

    def test_signature_and_one_use(self):
        raw=self.sign()
        self.assertEqual(self.consume(raw),("a"*32,s.digest(raw)))
        with self.assertRaises(ValueError):self.consume(raw)

    def test_forged_key_and_retry(self):
        other=self.root/"other.key";self.make_key(other)
        with self.assertRaises(ValueError):self.consume(self.sign(key=other))
        with self.assertRaises(ValueError):self.consume(self.sign())

    def test_pin_mismatch(self):
        with self.assertRaises(ValueError):
            s.FixtureChallenge(self.intent,self.measured,key=self.public,pin="a"*64,**self.clock)

    def test_nonce_replay_denied(self):
        raw=self.sign()
        another=self.new_gate()
        self.assertNotEqual(self.gate.challenge,another.challenge)
        with self.assertRaises(ValueError):self.consume(raw,gate=another)

    def test_decision_tampering(self):
        import json
        raw=json.loads(self.sign())
        raw["decision"]["decision_id"]="b"*32
        with self.assertRaises(ValueError):self.consume(s.encode(raw))

    def test_expired_revoked_changed_and_prechallenge(self):
        for changes in ({"now":1020,"boot_now":5020},{"revoked":True},
                        {"current":replace(self.current,process=replace(self.current.process,pid=43))},
                        {"boot_now":5005}):
            self.gate=self.new_gate()
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.consume(self.sign(),**changes)
        self.gate=self.new_gate()
        with self.assertRaises(ValueError):self.consume(self.sign(record=self.record(checked_at=999,checked_boot=4999)))

    def test_duplicate_keys_and_unavailable_verifier(self):
        raw=self.sign()
        with self.assertRaises(ValueError):self.consume(raw[:-1]+b',"schema":"other"}')
        self.gate=self.new_gate();raw=self.sign()
        with patch.object(s,"OPENSSL","/nonexistent"),self.assertRaises(ValueError):self.consume(raw)

    def test_atomic_retirement_and_no_authority(self):
        raw=self.sign()
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            result=j.retire_signed_fixture(self.conn,self.intent,self.current,challenge=self.gate,raw=raw,**self.clock)
        self.assertEqual(result["result"],"MATCH_PROTECTED_REVIEW_ONLY")
        self.assertFalse(result["authorizes_execution"])
        self.assertFalse(result["receipt_created"])
        self.assertEqual(self.conn.execute("SELECT phase,decision_digest FROM prelaunch_review_fixture").fetchone(),
                         ("CLEANUP_PENDING",s.digest(raw)))
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            with self.assertRaises(ValueError):j.retire_signed_fixture(self.conn,self.intent,self.current,challenge=self.gate,raw=raw,**self.clock)

    def test_transaction_rollback_does_not_restore_challenge(self):
        raw=self.sign()
        with self.assertRaises(RuntimeError),self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            j.retire_signed_fixture(self.conn,self.intent,self.current,challenge=self.gate,raw=raw,**self.clock)
            raise RuntimeError("controlled crash")
        self.assertEqual(self.conn.execute("SELECT phase FROM prelaunch_review_fixture").fetchone(),("OBSERVED",))
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            r=j.retire_signed_fixture(self.conn,self.intent,self.current,challenge=self.gate,raw=raw,**self.clock)
        self.assertEqual(r["result"],"SIGNED_REVIEW_DENIED")

    def test_copy_and_serialization_denied(self):
        import copy,pickle
        for f in (copy.copy,copy.deepcopy,pickle.dumps):
            with self.assertRaises(TypeError):f(self.gate)

    def test_concurrent_consume(self):
        from concurrent.futures import ThreadPoolExecutor
        raw=self.sign()
        def run(_):
            try:self.consume(raw);return True
            except ValueError:return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(run,range(8))),1)

    def test_replacement_after_rollback_denied(self):
        raw=self.sign()
        with self.assertRaises(RuntimeError),self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            j.retire_signed_fixture(self.conn,self.intent,self.current,challenge=self.gate,raw=raw,**self.clock)
            raise RuntimeError("controlled rollback")
        replacement=self.new_gate()
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            with self.assertRaises(ValueError):j.register_signed_fixture(self.conn,self.intent,replacement)
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            result=j.retire_signed_fixture(self.conn,self.intent,self.current,
                     challenge=replacement,raw=self.sign(gate=replacement),**self.clock)
        self.assertEqual(result["result"],"SIGNED_REVIEW_DENIED")

    def test_opposing_clock_skew_denied(self):
        self.current=replace(self.current,checked_at=1004,checked_boot=5002)
        with self.assertRaises(ValueError):
            self.consume(self.sign(record=self.record(checked_at=1004,checked_boot=5000,
              expires_at=1020,expires_boot=5016)),now=1004,boot_now=5002)

    def test_expiry_during_signature_verification(self):
        raw=self.sign(record=self.record(expires_at=1002,expires_boot=5002))
        with patch.object(s,"clock_sample",side_effect=[(0,0),(2_000_000_000,2_000_000_000)]):
            with self.assertRaisesRegex(ValueError,"REVIEW_EXPIRED_DURING_VERIFICATION"):self.consume(raw)

    def test_verifier_clock_change(self):
        raw=self.sign()
        with patch.object(s,"clock_sample",side_effect=[(10,10),(9,20)]):
            with self.assertRaisesRegex(ValueError,"REVIEW_VERIFICATION_CLOCK_CHANGED"):self.consume(raw)

    def test_canonical_and_signature_shape(self):
        import json
        for variant in ("whitespace","bad_utf8","short_signature","wrong_domain","oversize","nested_duplicate","bool_time"):
            self.gate=self.new_gate();raw=self.sign()
            v=json.loads(raw)
            if variant=="whitespace":raw=b" "+raw
            elif variant=="bad_utf8":raw=b"\xff"+raw
            elif variant=="short_signature":v["signature"]="ab";raw=s.encode(v)
            elif variant=="wrong_domain":
                with patch.object(s,"DOMAIN",b"other"):raw=self.sign()
            elif variant=="oversize":raw=b" "*4097
            elif variant=="nested_duplicate":raw=raw.replace(b'"mode":"review_only"',b'"mode":"review_only","mode":"review_only"')
            else:raw=self.sign(record=self.record(checked_at=True))
            with self.subTest(variant=variant),self.assertRaises(ValueError):self.consume(raw)
    def test_same_decision_id_for_another_job_denied(self):
        raw=self.sign()
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            j.retire_signed_fixture(self.conn,self.intent,self.current,challenge=self.gate,raw=raw,**self.clock)
        self.intent=replace(self.intent,job=8,request="b"*32,unit="jotasks-project-"+"b"*32+".service")
        self.measured=replace(self.measured,intent=self.intent)
        self.current=replace(self.current,intent=self.intent)
        self.gate=self.new_gate()
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            j.reserve(self.conn,self.intent)
            j.observe(self.conn,self.intent,self.measured,**self.clock)
            j.register_signed_fixture(self.conn,self.intent,self.gate)
        raw=self.sign()
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            r=j.retire_signed_fixture(self.conn,self.intent,self.current,challenge=self.gate,raw=raw,**self.clock)
        self.assertEqual(r["result"],"PROTECTED_DECISION_REUSED")

    def test_recovery_retires_registered_challenge(self):
        raw=self.sign()
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.assertEqual(j.recover(self.conn),1)
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            with self.assertRaises(ValueError):
                j.retire_signed_fixture(self.conn,self.intent,self.current,challenge=self.gate,raw=raw,**self.clock)
        self.assertEqual(self.conn.execute("SELECT outcome FROM prelaunch_review_fixture").fetchone(),("RECOVERY_NO_REPLAY",))

    def test_verifier_timeout_denies(self):
        raw=self.sign()
        with patch.object(s.subprocess,"run",side_effect=subprocess.TimeoutExpired("openssl",3)):
            with self.assertRaisesRegex(ValueError,"REVIEW_VERIFIER_UNAVAILABLE"):self.consume(raw)
        with self.assertRaises(ValueError):self.consume(raw)
