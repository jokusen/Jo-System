"""Offline contract tests; no host, credentials, network or real devices."""
import unittest
from unittest.mock import Mock

from JoTasks.agent_router import Task, RoutingBlocked, dispatch, provider_status, project_domain, validate


ID = "0123456789abcdef0123456789abcdef"


class AgentRouterTests(unittest.TestCase):
    def test_project_domains_do_not_mix_home_development_and_event(self):
        for project in ("jotasks", "jocontrol"):
            self.assertEqual(project_domain(project), "development")
        for project in ("johome", "joenergy"):
            self.assertEqual(project_domain(project), "home")
        for project in ("jostage", "jolight", "visionlab", "jocam", "jopower"):
            self.assertEqual(project_domain(project), "event")

    def test_undeclared_project_never_claims_a_scope(self):
        for project in ("", "JoHome", "unknown", "pa", None, False, 0):
            with self.subTest(project=project):
                with self.assertRaisesRegex(RoutingBlocked, "PROJECT_SCOPE_NOT_ADMITTED"):
                    project_domain(project)

    def test_local_diagnostic_cannot_be_relabelled_as_home_or_live_event(self):
        for project in ("johome", "joenergy", "jostage", "jolight",
                        "visionlab", "jocam", "jopower", "jocontrol", "unknown"):
            owner = Mock(return_value=50)
            lookup = Mock(side_effect=AssertionError("lookup before scope check"))
            with self.subTest(project=project):
                with self.assertRaisesRegex(RoutingBlocked, "PROJECT_SCOPE_NOT_ADMITTED"):
                    dispatch(Task(ID, "local.system.read", project_id=project),
                             submit=owner, lookup=lookup)
                owner.assert_not_called()
                lookup.assert_not_called()

    def test_existing_local_diagnostic_contract_kept(self):
        self.assertEqual(validate(Task(ID, "local.system.read")), "system")
        self.assertEqual(validate(Task(ID, "local.system.read", project_id="jotasks")), "system")

    def test_inventory_does_not_claim_unverified_ai_providers(self):
        providers = provider_status()
        self.assertEqual(providers[0]["provider"], "local_jotasks")
        self.assertEqual(providers[0]["status"], "AVAILABLE_VIA_OWNER_CALLBACK")
        self.assertTrue({"codex", "chatgpt_work", "gemini"}.issubset(
                        {p["provider"] for p in providers[1:]}))  # Additional providers allowed.
        self.assertTrue(all(p["status"] == "UNAVAILABLE_NO_VERIFIED_ADAPTER"
                            for p in providers[1:]))

    def test_local_owner_is_invoked_once_with_fixed_one_shot_kind(self):
        for capability, kind in (
            ("local.system.read", "system"),
            ("local.services.read", "services"),
            ("local.root_capacity.read", "safe_root_capacity_v1"),
        ):
            with self.subTest(capability=capability):
                owner = Mock(return_value=123)
                saved = [None]
                def lookup(ref):
                    return saved[0]
                def submit(*a, **kw):
                    result = owner(*a, **kw)
                    saved[0] = dict(id=result, kind=kind, title="Diagnose", priority=70,
                                    repeat_seconds=0, origin="agent_router",
                                    source_ref=kw["source_ref"])
                    return result
                task = Task(ID, capability, priority=70, title="Diagnose")
                receipt = dispatch(task, submit=submit, lookup=lookup)
                owner.assert_called_once_with(kind, "Diagnose", 70, 0,
                                              origin="agent_router",
                                              source_ref="agent-router-v1:" + ID)
                self.assertEqual(receipt.job_id, 123)
                self.assertEqual(receipt.provider, "local_jotasks")
                self.assertEqual(receipt.kind, kind)
                self.assertEqual(receipt.mode, "QUEUED_TO_EXISTING_WORKER")

    def test_no_provider_action_on_invalid_requests(self):
        inputs = [
            Task("bad", "local.system.read"),
            Task(ID, "software_change"),
            Task(ID, "codex"),
            Task(ID, "local.system.read", priority=True),
            Task(ID, "local.system.read", priority=100),
            Task(ID, "local.system.read", title="a\nmalicious"),
            Task(ID, "local.system.read", title="a" * 81),
            Task(ID, "local.system.read", max_cost_cents=True),
            Task(ID, "local.system.read", max_cost_cents=-1),
            Task(ID, "local.system.read", risk_class="ISOLATED_CODE"),
            Task(ID, "local.system.read", risk_class="HARDWARE"),
        ]
        for task in inputs:
            with self.subTest(task=task):
                owner = Mock(return_value=1)
                with self.assertRaises(RoutingBlocked):
                    dispatch(task, submit=owner, lookup=lambda ref: None)
                owner.assert_not_called()

    def test_owner_missing_or_uncertain_never_reports_success(self):
        with self.assertRaisesRegex(RoutingBlocked, "OWNER_NOT_AVAILABLE"):
            dispatch(Task(ID, "local.system.read"), submit=None, lookup=lambda ref: None)
        for result in (None, True, 0, "2", -1):
            with self.subTest(result=result):
                with self.assertRaisesRegex(RoutingBlocked, "INVALID_OWNER_RECEIPT"):
                    dispatch(Task(ID, "local.system.read"), submit=Mock(return_value=result), lookup=lambda ref: None)
        with self.assertRaisesRegex(RoutingBlocked, "OWNER_REJECTED_OR_UNCERTAIN"):
            dispatch(Task(ID, "local.system.read"), submit=Mock(side_effect=TimeoutError("secret")), lookup=lambda ref: None)

    def test_idempotent_replay_keeps_same_job(self):
        row = dict(id=51, kind="system", title="Status", priority=50,
                   repeat_seconds=0, origin="agent_router",
                   source_ref="agent-router-v1:" + ID)
        owner = Mock(side_effect=AssertionError("must not submit again"))
        receipt = dispatch(Task(ID, "local.system.read", title="Status"),
                           submit=owner, lookup=lambda ref: row)
        self.assertEqual(receipt.job_id, 51)
        owner.assert_not_called()

    def test_conflicting_reuse_of_request_id_does_not_enqueue(self):
        row = dict(id=51, kind="services", title="Status", priority=50,
                   repeat_seconds=0, origin="agent_router",
                   source_ref="agent-router-v1:" + ID)
        owner = Mock(return_value=51)
        with self.assertRaisesRegex(RoutingBlocked, "REQUEST_ID_CONFLICT"):
            dispatch(Task(ID, "local.system.read", title="Status"),
                     submit=owner, lookup=lambda ref: row)
        owner.assert_not_called()

    def test_post_write_mismatch_and_lookup_failure_are_blocking(self):
        owner = Mock(return_value=77)
        with self.assertRaisesRegex(RoutingBlocked, "OWNER_RECEIPT_MISMATCH"):
            dispatch(Task(ID, "local.system.read"), submit=owner,
                     lookup=lambda ref: None)
        self.assertEqual(owner.call_count, 1)
        with self.assertRaisesRegex(RoutingBlocked, "OWNER_LOOKUP_FAILED"):
            dispatch(Task(ID, "local.system.read"), submit=owner,
                     lookup=Mock(side_effect=RuntimeError("secret")))
        self.assertEqual(owner.call_count, 1)

    def test_no_mutation_in_validation(self):
        task = Task(ID, "local.root_capacity.read")
        self.assertEqual(validate(task), "safe_root_capacity_v1")
        self.assertEqual(task, Task(ID, "local.root_capacity.read"))

    def test_valid_budget_does_not_imply_paid_external_provider(self):
        owner = Mock(return_value=1)
        def lookup(_):
            return dict(id=1,kind="system",title="Systemstatus (nur lesend)",
                        priority=50,repeat_seconds=0,origin="agent_router",
                        source_ref="agent-router-v1:"+ID)
        receipt = dispatch(Task(ID, "local.system.read", max_cost_cents=500),
                           submit=owner, lookup=lookup)
        self.assertEqual(receipt.provider, "local_jotasks")
        self.assertEqual(owner.call_count, 0)


if __name__ == "__main__":
    unittest.main()
