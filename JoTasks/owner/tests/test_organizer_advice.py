"""Local organizer contract: untrusted model output has no execution authority."""
import json
import unittest
from unittest.mock import patch

import agent_router


class OrganizerAdviceTests(unittest.TestCase):
    @staticmethod
    def raw(project="JoHome", priority="normal", provider="blocked", review=False):
        return json.dumps({
            "project": project, "priority": priority,
            "provider": provider, "needs_review": review,
        }, ensure_ascii=False)

    def test_existing_real_model_output_is_advisory_only(self):
        # Actual private evaluation produced the wrapper suffix and proposed
        # Work without a verified adapter; no grant may be inferred.
        value = self.raw("JoHome", provider="work") + " [end of text]"
        candidate = agent_router.organizer_advice(value)
        self.assertEqual(candidate.project_id, "johome")
        self.assertEqual(candidate.project_domain, "home")
        self.assertEqual(candidate.suggested_priority, 50)
        self.assertEqual(candidate.suggested_provider, "chatgpt_work")
        self.assertEqual(candidate.provider_status, "UNAVAILABLE_NO_VERIFIED_ADAPTER")
        self.assertEqual(candidate.disposition, "ADVISORY_ONLY_NO_DISPATCH")
        self.assertFalse(candidate.can_dispatch)

    def test_domains_and_fixed_priorities_are_only_suggestions(self):
        for project, domain in (
            ("JoHome", "home"), ("JoEnergy", "home"),
            ("JoStage", "event"), ("JoControl", "development"),
        ):
            for prio, value in (("low", 30), ("normal", 50), ("urgent", 70)):
                with self.subTest(project=project, priority=prio):
                    advice = agent_router.organizer_advice(
                        self.raw(project=project, priority=prio))
                    self.assertEqual(advice.project_id, project.lower())
                    self.assertEqual(advice.project_domain, domain)
                    self.assertEqual(advice.suggested_priority, value)
                    self.assertFalse(advice.can_dispatch)

    def test_unknown_project_fails_safe_as_unassigned(self):
        advice = agent_router.organizer_advice(self.raw("unknown"))
        self.assertIsNone(advice.project_id)
        self.assertIsNone(advice.project_domain)
        self.assertEqual(advice.provider_status, "NONE_REQUESTED")
        self.assertFalse(advice.can_dispatch)

    def test_even_false_review_cannot_grant_hardware_or_shell_rights(self):
        for project in ("JoHome", "JoStage"):
            advice = agent_router.organizer_advice(
                self.raw(project, priority="urgent", provider="codex", review=False))
            self.assertFalse(advice.model_suggests_review)
            self.assertFalse(advice.can_dispatch)
            self.assertEqual(advice.disposition, "ADVISORY_ONLY_NO_DISPATCH")
            self.assertEqual(advice.provider_status, "UNAVAILABLE_NO_VERIFIED_ADAPTER")

    def test_never_trust_provider_available_status_as_grant(self):
        with patch.object(agent_router, "provider_status", return_value=(
            {"provider":"codex", "status":"AVAILABLE", "capabilities":()},
        )):
            value = agent_router.organizer_advice(self.raw(provider="codex"))
        self.assertEqual(value.provider_status, "AVAILABLE")
        self.assertFalse(value.can_dispatch)

    def test_model_cannot_inject_execution_keys_or_extra_fields(self):
        for bad in (
            self.raw()[:-1] + ', "shell":"sudo systemctl restart jotasks"}',
            self.raw()[:-1] + ', "approve":true}',
            self.raw()[:-1] + ', "cost_limit_cents":0}',
            self.raw()[:-1] + ', "code":"print(42)"}',
        ):
            with self.subTest(bad=bad[-50:]):
                with self.assertRaisesRegex(agent_router.RoutingBlocked,
                                            "ORGANIZER_SCHEMA_INVALID"):
                    agent_router.organizer_advice(bad)

    def test_duplicate_keys_and_untrusted_trailing_content_rejected(self):
        bad = '{"project":"JoHome","project":"JoControl","priority":"normal","provider":"blocked","needs_review":false}'
        with self.assertRaisesRegex(agent_router.RoutingBlocked,
                                    "ORGANIZER_DUPLICATE_FIELD"):
            agent_router.organizer_advice(bad)
        for text in (self.raw() + "\nrun shell", "hi "+self.raw(),
                     self.raw()+"[end of text] EXTRA"):
            with self.subTest(text=text[:30]):
                with self.assertRaisesRegex(agent_router.RoutingBlocked,
                                            "ORGANIZER_FORMAT_INVALID"):
                    agent_router.organizer_advice(text)

    def test_invalid_types_or_values_rejected(self):
        for item in (
            [], {}, None, "", True, self.raw()+"X"*3000,
            '{"project":123,"priority":"normal","provider":"blocked","needs_review":false}',
            '{"project":"JoLight","priority":"normal","provider":"blocked","needs_review":false}',
            '{"project":"JoHome","priority":true,"provider":"blocked","needs_review":false}',
            '{"project":"JoHome","priority":"superurgent","provider":"blocked","needs_review":false}',
            '{"project":"JoHome","priority":"normal","provider":"openai-paid","needs_review":false}',
            '{"project":"JoHome","priority":"normal","provider":"blocked","needs_review":"false"}',
            '{"project":"JoHome","priority":"normal","provider":"blocked"}',
        ):
            with self.subTest(item=str(item)[:30]):
                with self.assertRaises(agent_router.RoutingBlocked):
                    agent_router.organizer_advice(item)

    def test_candidate_never_calls_queue_dispatch_or_subprocess(self):
        with patch.object(agent_router, "dispatch", side_effect=AssertionError("dispatch")) as dispatch, \
             patch.object(agent_router, "dispatch_private", side_effect=AssertionError("private")) as private:
            advice = agent_router.organizer_advice(
                self.raw("JoControl", provider="gemini"))
            self.assertFalse(advice.can_dispatch)
            dispatch.assert_not_called()
            private.assert_not_called()


if __name__ == "__main__":
    unittest.main()
