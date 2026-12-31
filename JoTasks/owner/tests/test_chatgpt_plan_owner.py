import json
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

import ai_software
import chatgpt_plan_owner as direct
import codex_jobs
import control
import intervals_delivery
import intervals_functional
import jotasks
import test_codex_jobs as fixtures


class DirectOwnerTests(unittest.TestCase):
    def setUp(self):
        fixtures.CodexOwnerTests.setUp(self)
        self.task = codex_jobs.Task("a"*32,self.parent,kind=ai_software.KIND,
                                   external_grant_id="e"*32,timeout_seconds=120)
        self.runtime = direct.Runtime(self.root,self.parent,"e"*32,"fixture-model",
                                     int(time.time())-1,int(time.time())+300)
        self.bound = ai_software.request(self.task.request_id,self.parent)
        self.source = "def merge_intervals(intervals):\n    return []\n"
        self.candidate = ai_software.candidate(json.dumps({k:self.bound[k] for k in
            ("task_id","parent_sha","spec_sha256")} |
            {"path":"intervals.py","content":self.source}),self.bound)
        wiring=patch.multiple(jotasks,APP_SERVER_RUNTIME=self.runtime,APP_SERVER_CONFIGURED=True,
            CODEX_RUNTIME=None,LOCAL_SMOKE_RUNTIME=None,DELIVERY_RUNTIME=None,RUNNER_OWNER=None,
            INTERVALS_DELIVERY_RUNTIME=None)
        wiring.start();self.addCleanup(wiring.stop)

    def message(self):
        return dict(action="queue",kind=control.SOFTWARE_KIND,title="",priority=50,
                    repeat_seconds=0,request_id=self.task.request_id)

    def test_real_gate_blocks_at_ingress_without_consuming_grant(self):
        with patch.object(direct.catalog,"existing_store") as store, patch.object(direct.transport,"_exchange") as call:
            with self.assertRaisesRegex(ValueError,"DIRECT_TEXT_POLICY_NOT_ACCEPTED"):
                control.enqueue(self.message(),jotasks.route_control_job)
            self.assertEqual(jotasks.list_jobs(),[])
            with jotasks.db() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM codex_external_grants").fetchone()[0],0)
            store.assert_not_called();call.assert_not_called()

    def test_existing_owner_rechecks_execution_gate(self):
        with patch.object(direct.catalog,"existing_store") as store, patch.object(direct.transport,"_exchange") as call:
            job=jotasks.queue_codex_task(self.task)
            self.assertTrue(jotasks.run_next())
            row=jotasks.list_jobs()[0]
            self.assertEqual(json.loads(row["result"])["reason"],"DIRECT_TEXT_POLICY_NOT_ACCEPTED")
            store.assert_not_called();call.assert_not_called()
            self.assertFalse(jotasks.run_next())

    def test_simulated_accepted_policy_uses_existing_claim_checkpoint_and_verifier(self):
        @contextmanager
        def fake_store(path):
            yield 1
        check={"functional_tests":"PASSED","functional_reason":"FUNCTIONAL_157_CASES",
               "functional_receipt":{"functional_pass":True,"cases":157}}
        # Real policy predicate, pinned task parent, synthetic peer only.
        # Test patches are not actual grants or receipts.
        self.parent=direct.intervals_ci_contract.BASELINE_SHA
        self.task=replace(self.task,parent_sha=self.parent)
        self.runtime=replace(self.runtime,parent_sha=self.parent)
        self.bound=ai_software.request(self.task.request_id,self.parent)
        self.candidate=ai_software.candidate(json.dumps({k:self.bound[k] for k in
            ("task_id","parent_sha","spec_sha256")} |
            {"path":"intervals.py","content":self.source}),self.bound)
        self.assertTrue(direct.policy_accepted(self.runtime))
        with patch.object(jotasks,"APP_SERVER_RUNTIME",self.runtime), \
             patch.object(direct.renewal,"renew_if_due",return_value={"state":"NOT_DUE"}), \
             patch.object(direct.catalog,"existing_store",side_effect=fake_store), \
             patch.object(direct.catalog,"session",return_value="fixture-token"), \
             patch.object(direct.transport,"_exchange",return_value={
                "state":"TRANSCRIPT_PARSED","candidate":self.candidate,
                "response_id":"resp_fixture",
                "reported_usage":{"input_tokens":400,"output_tokens":500,"total_tokens":900}}) as post, \
             patch.object(intervals_functional,"run",return_value=check) as verifier:
            job=control.enqueue(self.message(),jotasks.route_control_job)
            self.assertEqual(control.enqueue(self.message(),jotasks.route_control_job),job)
            self.assertTrue(jotasks.run_next())
            before=jotasks.list_jobs()[0]
            value=json.loads(before["result"])
            self.assertEqual(value["executor"],direct.EXECUTOR)
            self.assertEqual(value["token_limit_policy"],direct.POLICY)
            self.assertEqual(value["files"][0]["content"],self.source)
            self.assertEqual(value["functional_tests"],"PASSED")
            self.assertIsNone(value["cost_cents"])
            self.assertEqual(value["response_id"],"resp_fixture")
            self.assertFalse(value["hard_generation_cap_verified"])
            self.assertFalse(value["credit_policy_verified"])
            self.assertEqual(value["delivery_status"],"NOT_DELIVERED")
            with self.assertRaises(ValueError):intervals_delivery._artifact(before["result"])
            jotasks.init(recover_running=True)
            with jotasks.db() as c:c.execute("UPDATE jobs SET status='queued' WHERE id=?",(job,))
            self.assertTrue(jotasks.run_next())
            self.assertEqual(jotasks.list_jobs()[0]["result"],before["result"])
            post.assert_called_once();verifier.assert_called_once()
            with self.assertRaisesRegex(ValueError,"EXTERNAL_GRANT_CONSUMED"):
                jotasks.queue_codex_task(replace(self.task,request_id="c"*32))

    def test_saved_direct_candidate_recovers_once_without_model_replay(self):
        @contextmanager
        def fake_store(path):
            yield 1
        check={"functional_tests":"PASSED","functional_reason":"FUNCTIONAL_157_CASES",
               "functional_receipt":{"functional_pass":True,"cases":157}}
        with patch.object(direct,"policy_accepted",return_value=True), \
             patch.object(direct.renewal,"renew_if_due",return_value={"state":"NOT_DUE"}), \
             patch.object(direct.catalog,"existing_store",side_effect=fake_store), \
             patch.object(direct.catalog,"session",return_value="fixture-token"), \
             patch.object(direct.transport,"_exchange",return_value={
                "state":"TRANSCRIPT_PARSED","candidate":self.candidate,
                "response_id":"resp_fixture",
                "reported_usage":{"input_tokens":400,"output_tokens":500,"total_tokens":900}}) as post, \
             patch.object(intervals_functional,"run",side_effect=[KeyboardInterrupt(),check]) as verify:
            control.enqueue(self.message(),jotasks.route_control_job)
            with self.assertRaises(KeyboardInterrupt):
                jotasks.run_next()
            before=json.loads(jotasks.list_jobs()[0]["result"])
            self.assertEqual(before["files"][0]["content"],self.source)
            self.assertTrue(codex_jobs.is_validation_checkpoint(jotasks.list_jobs()[0]["result"]))
            jotasks.init(recover_running=True)
            self.assertTrue(jotasks.run_next())
            self.assertFalse(jotasks.run_next())
            after=json.loads(jotasks.list_jobs()[0]["result"])
            self.assertEqual(after["files"],before["files"])
            self.assertEqual(after["functional_tests"],"PASSED")
            self.assertEqual(after["executor"],direct.EXECUTOR)
            self.assertEqual(after["delivery_status"],"NOT_DELIVERED")
            post.assert_called_once()
            self.assertEqual(verify.call_count,2)

    def test_unavailable_session_blocks_without_exchange(self):
        with patch.object(direct,"policy_accepted",return_value=True), \
             patch.object(direct.renewal,"renew_if_due",return_value={"state":"RENEWAL_RECONCILIATION_REQUIRED"}), \
             patch.object(direct.catalog,"existing_store") as store, \
             patch.object(direct.transport,"_exchange") as call:
            control.enqueue(self.message(),jotasks.route_control_job)
            self.assertTrue(jotasks.run_next())
            self.assertEqual(json.loads(jotasks.list_jobs()[0]["result"])["reason"],"DIRECT_TEXT_SESSION_UNAVAILABLE")
            store.assert_not_called();call.assert_not_called()

    def test_uncertain_transfer_keeps_sanitized_diagnostic_and_consumes_once(self):
        @contextmanager
        def fake_store(path):
            yield 1
        self.parent=direct.intervals_ci_contract.BASELINE_SHA
        self.task=replace(self.task,parent_sha=self.parent)
        self.runtime=replace(self.runtime,parent_sha=self.parent)
        with patch.object(jotasks,"APP_SERVER_RUNTIME",self.runtime), \
             patch.object(direct.renewal,"renew_if_due",return_value={"state":"NOT_DUE"}), \
             patch.object(direct.catalog,"existing_store",side_effect=fake_store), \
             patch.object(direct.catalog,"session",return_value="fixture-token"), \
             patch.object(direct.transport,"_exchange",return_value={
                "state":"TRANSFER_UNCERTAIN","candidate":None,"diagnostic":"SSE_RESPONSE_BINDING",
                "raw":"PRIVATE_PROVIDER_STRING"}) as post, \
             patch.object(intervals_functional,"run") as verifier:
            job=control.enqueue(self.message(),jotasks.route_control_job)
            self.assertTrue(jotasks.run_next())
            row=jotasks.list_jobs()[0]
            value=json.loads(row["result"])
            self.assertEqual(value["phase"],"UNCERTAIN")
            self.assertEqual(value["reason"],"DIRECT_TEXT_TRANSFER_NOT_COMPLETED")
            self.assertEqual(value["transfer_diagnostic"],"SSE_RESPONSE_BINDING")
            self.assertFalse(value["model_call_verified"])
            self.assertEqual(value["delivery_status"],"NOT_DELIVERED")
            self.assertNotIn("PRIVATE_PROVIDER_STRING",row["result"])
            self.assertFalse(jotasks.run_next())
            with self.assertRaisesRegex(ValueError,"EXTERNAL_GRANT_CONSUMED"):
                jotasks.queue_codex_task(replace(self.task,request_id="c"*32))
            post.assert_called_once()
            verifier.assert_not_called()

    def test_runtime_cannot_claim_old_hard_token_policy_or_expired_grant(self):
        for runtime in (replace(self.runtime,token_limit_policy="HARD_ENFORCED"),
                        replace(self.runtime,expires_at=int(time.time())-1),
                        replace(self.runtime,grant_id="d"*32)):
            with self.assertRaises(ValueError):runtime.validate(self.task)

class DirectGrantLoaderTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        import intervals_ci_contract
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.cfg=self.root/"cfg";self.cfg.mkdir(mode=0o700)
        self.data=self.root/"data";self.data.mkdir(mode=0o700)
        (self.data/"chatgpt-plan-scratch").mkdir(mode=0o700)
        self.path=self.cfg/direct.GRANT_FILE
        now=int(time.time())
        self.grant=dict(schema="jotasks-chatgpt-plan-grant-v1",approved=True,
            allowed_task=ai_software.KIND,model_calls=1,max_cost_cents=0,
            grant_id="e"*32,parent_sha=intervals_ci_contract.BASELINE_SHA,
            model="fixture-model",approved_at=now-1,expires_at=now+120,
            token_limit_policy=direct.POLICY,
            cost_policy="existing_chatgpt_subscription_only",timeout_seconds=120)

    def put(self, value):
        self.path.write_text(json.dumps(value))
        self.path.chmod(0o600)

    def test_absence_creates_nothing(self):
        self.assertIsNone(direct.load(self.cfg,self.data))
        self.assertFalse(self.path.exists())

    def test_real_gate_accepts_exact_pilot_without_credentials(self):
        self.put(self.grant)
        with patch.object(direct.catalog,"existing_store") as store, \
             patch.object(direct.transport,"_exchange") as call:
            runtime=direct.load(self.cfg,self.data)
            self.assertTrue(direct.policy_accepted(runtime))
            self.assertEqual(runtime.diagnostic_root,self.cfg)
            self.assertEqual(runtime.scratch_root,self.data/"chatgpt-plan-scratch")
            self.assertEqual(runtime.grant_id,self.grant["grant_id"])
            store.assert_not_called();call.assert_not_called()

    def test_real_gate_rejects_nonpilot_invalid_expired_and_untrusted_runtime(self):
        self.put(self.grant)
        runtime=direct.load(self.cfg,self.data)
        for candidate in (None, replace(runtime,parent_sha="b"*40),
                          replace(runtime,token_limit_policy="HARD_ENFORCED"),
                          replace(runtime,cost_policy="paid"),
                          replace(runtime,timeout_seconds=121),
                          replace(runtime,expires_at=int(time.time())-1),
                          replace(runtime,scratch_root=self.root/"missing")):
            self.assertFalse(direct.policy_accepted(candidate))
        runtime.scratch_root.chmod(0o755)
        self.assertFalse(direct.policy_accepted(runtime))
        runtime.scratch_root.chmod(0o700)
        alias=self.root/"alias";alias.symlink_to(runtime.scratch_root)
        self.assertFalse(direct.policy_accepted(replace(runtime,scratch_root=alias)))

    def test_config_pins_single_call_baseline_and_private_metadata(self):
        with patch.object(direct,"policy_accepted",return_value=True):
            self.put(self.grant)
            self.assertEqual(direct.load(self.cfg,self.data).grant_id,"e"*32)
            for change in ({"model_calls":True},{"model_calls":2},{"max_cost_cents":1},
                           {"parent_sha":"b"*40},{"token_limit_policy":"HARD_ENFORCED"},
                           {"expires_at":int(time.time())-1},{"unexpected":True},{"diagnostic_root":str(self.root)}):
                self.put(self.grant|change)
                with self.assertRaises(ValueError):direct.load(self.cfg,self.data)
            self.put(self.grant);self.path.chmod(0o644)
            with self.assertRaises(ValueError):direct.load(self.cfg,self.data)
            self.path.unlink()
            self.path.symlink_to(self.cfg/"missing")
            with self.assertRaises(OSError):direct.load(self.cfg,self.data)

    def test_owner_conflicting_config_disables_both_external_paths(self):
        self.put(self.grant)
        (self.cfg/"codex-appserver.json").write_text("{}")
        with patch.multiple(jotasks,CFG=self.cfg,DATA=self.data,APP_SERVER_CONFIGURED=False,
                             APP_SERVER_RUNTIME=None,CODEX_RUNTIME=None,LOCAL_SMOKE_RUNTIME=None,
                             DELIVERY_RUNTIME=None,RUNNER_OWNER=None), \
             patch.object(direct,"load") as dl, \
             patch("codex_appserver.load") as cl, \
             patch("software_acceptance_config.load",return_value=(None,None)), \
             patch("runner_owner.load",return_value=(None,None)):
            jotasks.load_acceptance_runtime()
            self.assertTrue(jotasks.APP_SERVER_CONFIGURED)
            self.assertIsNone(jotasks.APP_SERVER_RUNTIME)
            dl.assert_not_called();cl.assert_not_called()
