"""Real disposable Ed25519 keys and journal, never production authority."""
import copy
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

import managed_update_policy as p
from project_signed_review import encode,digest,OPENSSL

class PolicyTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.key=self.root/"fixture.key"
        subprocess.run([OPENSSL,"genpkey","-algorithm","ED25519","-out",str(self.key)],
                       check=True,capture_output=True,timeout=5)
        self.public=subprocess.check_output([OPENSSL,"pkey","-in",str(self.key),
                     "-pubout","-outform","DER"],timeout=5)
        self.boot="01234567-0123-4567-89ab-0123456789ab"
        self.pred="a"*40
        self.policy=dict(schema=p.SCHEMA,policy_id="1"*64,generation=1,boot=self.boot,
            key_sha256=digest(self.public),repository_id=p.REPO,pr=p.PR,base=p.BASE,
            workflow_sha256=p.WORKFLOW,scope=sorted(p.SCOPE),starts_at=1000,expires_at=2000,
            starts_boot=5000,expires_boot=6000,max_claims=2,revoked=False)
        self.evidence=dict(schema="jotasks-managed-release-evidence-v1",repository_id=p.REPO,
            pr=p.PR,base=p.BASE,previous_head=self.pred,target_head="b"*40,
            package_content_sha256="2"*64,tree_sha="c"*40,
            changed_owner_files=["chatgpt_plan_responses.py"],
            ci=dict(run_id=71,run_attempt=1,job_ids=[90,91],workflow_sha256=p.WORKFLOW,
                    tested_commit="d"*40,tested_tree="c"*40),
            install_authorized=False,root_private_claims_verified=False,hardware_action="NONE")
        self.db=self.root/"fixture.sqlite3"
        self.conn=sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute(p.FIXTURE_SCHEMA)
        self.conn.commit()

    def records(self, policy=None, evidence=None, nonce="3"*64, **changes):
        policy=encode(self.policy if policy is None else policy)
        evidence=encode(self.evidence if evidence is None else evidence)
        d=dict(schema=p.DECISION,policy_sha256=digest(policy),evidence_sha256=digest(evidence),
               nonce=nonce,issued_at=1010,issued_boot=5010,expires_at=1100,expires_boot=5100)|changes
        message=self.root/"message"
        message.write_bytes(p.DOMAIN+encode(d))
        sig=subprocess.check_output([OPENSSL,"pkeyutl","-sign","-inkey",str(self.key),
                    "-rawin","-in",str(message)],timeout=5)
        return policy,evidence,encode(d|{"signature":sig.hex()})

    def claim(self, records=None, conn=None, **kw):
        raw=records or self.records()
        return p.retire_fixture(self.conn if conn is None else conn,*raw,self.public,
            **(dict(current=lambda:(raw[0],raw[1],self.boot,self.pred),
                    clock=lambda:(1020,5020),boot=self.boot,predecessor=self.pred)|kw))

    def test_exact_signed_policy_retired_without_authority(self):
        result=self.claim()
        self.assertFalse(result["install_authorized"])
        self.assertEqual(result["root_action"],"NONE")
        self.assertEqual(self.conn.execute("SELECT phase FROM managed_update_policy_fixture").fetchone(),
                         ("RETIRED_REVIEW_ONLY",))
        self.assertFalse(self.conn.in_transaction)

    def test_restart_replay_and_new_nonce_same_target_rejected(self):
        raw=self.records();self.claim(raw)
        with sqlite3.connect(self.db) as c:
            with self.assertRaises(sqlite3.IntegrityError):self.claim(raw,conn=c)
            with self.assertRaises(sqlite3.IntegrityError):self.claim(self.records(nonce="4"*64),conn=c)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM managed_update_policy_fixture").fetchone()[0],1)

    def test_revocation_and_policy_change_before_commit(self):
        raw=self.records()
        for value in (self.policy|{"revoked":True},self.policy|{"generation":2}):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.claim(raw,current=lambda:(encode(value),raw[1],self.boot,self.pred))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM managed_update_policy_fixture").fetchone()[0],0)

    def test_expiry_and_clock_drift(self):
        for clock in (lambda:(1100,5100),lambda:(1020,5010),lambda:(1009,5009)):
            with self.subTest(clock=clock),self.assertRaises(ValueError):self.claim(clock=clock)
        sequence=iter([(1099,5099),(1100,5100)])
        with self.assertRaises(ValueError):self.claim(clock=lambda:next(sequence))

    def test_signed_wrong_scope_or_key_rejected(self):
        for changes in ({"scope":["jotasks.py"]},{"revoked":True},{"key_sha256":"0"*64},
                        {"max_claims":9},{"max_claims":True},{"workflow_sha256":"0"*64}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.claim(self.records(policy=self.policy|changes))
        for changes in ({"changed_owner_files":["ops/runner/upgrade.py"]},
                        {"install_authorized":True},{"hardware_action":"ON"},
                        {"previous_head":"f"*40},{"target_head":self.pred}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.claim(self.records(evidence=self.evidence|changes))

    def test_package_or_signature_tamper(self):
        policy,evidence,decision=self.records()
        for raw in ((policy,encode(self.evidence|{"package_content_sha256":"9"*64}),decision),
                    (policy,evidence,encode(json.loads(decision)|{"signature":"0"*128})),
                    (policy,evidence,decision[:-1]+b',"nonce":"duplicate"}')):
            with self.subTest(raw=raw[2][:20]),self.assertRaises(ValueError):self.claim(raw)

    def test_policy_budget_across_generations(self):
        self.claim()
        self.evidence.update(target_head="e"*40,package_content_sha256="4"*64)
        self.policy["generation"]=2
        self.claim(self.records(nonce="5"*64))
        self.policy["generation"]=3
        self.evidence.update(target_head="f"*40,package_content_sha256="6"*64)
        with self.assertRaisesRegex(ValueError,"POLICY_BUDGET"):
            self.claim(self.records(nonce="7"*64))

    def test_concurrent_single_retirement(self):
        raw=self.records()
        def run(_):
            with sqlite3.connect(self.db,timeout=5) as conn:
                try:self.claim(raw,conn=conn);return True
                except (ValueError,sqlite3.IntegrityError):return False
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(run,range(4))),1)

    def test_interruption_rolls_back_without_authority(self):
        raw=self.records()
        def interrupted():raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):self.claim(raw,current=interrupted)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM managed_update_policy_fixture").fetchone()[0],0)
        self.assertFalse(self.conn.in_transaction)

    def test_no_outer_transaction_or_missing_journal(self):
        self.conn.execute("BEGIN")
        with self.assertRaisesRegex(ValueError,"OUTER_TRANSACTION"):self.claim()
        self.conn.rollback()
        with sqlite3.connect(":memory:") as c:
            with self.assertRaises(sqlite3.OperationalError):self.claim(conn=c)

    def test_boot_and_predecessor_drift(self):
        raw=self.records()
        for boot,pred in (("01234567-0123-4567-89ab-0123456789aa",self.pred),(self.boot,"f"*40)):
            with self.assertRaises(ValueError):
                self.claim(raw,current=lambda:(raw[0],raw[1],boot,pred))

    def test_invalid_ci_and_policy_time_bounds(self):
        for c in (self.evidence["ci"]|{"tested_tree":"e"*40},
                  self.evidence["ci"]|{"job_ids":[90,90]},
                  self.evidence["ci"]|{"run_attempt":True}):
            with self.assertRaises(ValueError):self.claim(self.records(evidence=self.evidence|{"ci":c}))
        with self.assertRaises(ValueError):self.claim(self.records(expires_at=1300,expires_boot=5300))
        with self.assertRaises(ValueError):
            self.claim(self.records(policy=self.policy|{"expires_at":100000,"expires_boot":104000}))

    def test_old_generation_and_mutated_same_generation_denied(self):
        self.policy["generation"]=2
        self.claim()
        self.evidence.update(target_head="e"*40,package_content_sha256="4"*64)
        with self.assertRaisesRegex(ValueError,"POLICY_GENERATION_REGRESSION"):
            self.claim(self.records(policy=self.policy|{"generation":1},nonce="5"*64))
        with self.assertRaisesRegex(ValueError,"POLICY_GENERATION_DRIFT"):
            self.claim(self.records(policy=self.policy|{"max_claims":3},nonce="6"*64))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM managed_update_policy_fixture").fetchone()[0],1)

    def test_evidence_change_while_waiting_for_commit(self):
        raw=self.records()
        with self.assertRaisesRegex(ValueError,"CURRENT_BINDING_CHANGED"):
            self.claim(raw,current=lambda:(raw[0],encode(self.evidence|{"tree_sha":"f"*40}),self.boot,self.pred))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM managed_update_policy_fixture").fetchone()[0],0)
