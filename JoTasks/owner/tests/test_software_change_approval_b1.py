"""Offline-only negative tests: simulated receipt issuer, never a service."""
import copy
import hashlib
import hmac
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import software_change_contract as b0
import software_change_approval_b1 as b1

BASE = "2c42f831e9140578562ac3c04e97078c0a3a1340"
KEY = b"test-only-fixed-key-not-for-host-use!!"
NOW = 1792410000
OP = "jo-operator-local-operator"
_MISSING = object()


def proposal(**kwargs):
    data = {"version": b0.SCHEMA, "issue_id": 31, "repository": b0.REPOSITORY,
            "base_sha": BASE, "intent": "documentation_only",
            "paths": ["docs/README.md"], "test_profile": b0.TEST_PROFILE}
    data.update(kwargs)
    return data


def signed_receipt(p=None, **kwargs):
    p = proposal() if p is None else p
    plan = b0.validate_proposal(p, expected_base_sha=BASE)
    fields = {"schema": b1.SCHEMA, "approval_id": "a" * 32,
              "operator_id": OP, "proposal_sha256": plan["proposal_sha256"],
              "repository": p["repository"], "base_sha": p["base_sha"],
              "issued_at": NOW - 10, "expires_at": NOW + 100,
              "action": b1.ACTION}
    fields.update(kwargs)
    raw = json.dumps(fields, sort_keys=True, ensure_ascii=True,
                     separators=(",", ":"), allow_nan=False).encode("ascii")
    fields["mac_sha256"] = hmac.new(KEY, raw, hashlib.sha256).hexdigest()
    return fields


class ApprovalB1Tests(unittest.TestCase):
    def check(self, p=_MISSING, receipt=_MISSING, **kwargs):
        p = proposal() if p is _MISSING else p
        receipt = signed_receipt(p) if receipt is _MISSING else receipt
        args = {"expected_base_sha": BASE, "trusted_operator_id": OP,
                "trusted_now": NOW, "trusted_key": KEY}
        args.update(kwargs)
        return b1.verify_approval_receipt(p, receipt, **args)

    def rejected(self, code, p=_MISSING, receipt=_MISSING, **kwargs):
        with self.assertRaises(b1.ApprovalRejected) as ctx:
            self.check(p, receipt, **kwargs)
        self.assertEqual(ctx.exception.code, code)

    def test_valid_mac_never_approves_execution(self):
        result = self.check()
        self.assertEqual(result["decision"], "BLOCKED_PENDING_TRUSTED_ATOMIC_CONSUMPTION")
        self.assertEqual(result["code_execution"], "NONE")
        self.assertEqual(result["hardware_action"], "NONE")
        self.assertEqual(result["production_deployment"], "NONE")
        self.assertNotIn("mac_sha256", result)
        self.assertNotIn("approval_id", result)
        self.assertNotIn("trusted_key", result)

    def test_test_only_proposal_inherits_b0_scope(self):
        p = proposal(intent="test_only", paths=["tests/test_example.py"])
        self.assertTrue(self.check(p)["decision"].startswith("BLOCKED"))

    def test_mismatched_base_is_invalid(self):
        self.rejected("PROPOSAL_INVALID", expected_base_sha="b" * 40)

    def test_disallowed_proposal_is_invalid(self):
        p = proposal(paths=["../etc/passwd"])
        self.rejected("PROPOSAL_INVALID", p, signed_receipt())

    def test_invalid_proposal_types_are_rejected(self):
        for p in (None, "{}", [], {"paths": ["docs/README.md"]}):
            with self.subTest(p=repr(p)):
                self.rejected("PROPOSAL_INVALID", p, signed_receipt())

    def test_missing_and_extra_receipt_fields(self):
        r = signed_receipt()
        for key in r:
            with self.subTest(key=key):
                bad = dict(r); del bad[key]
                self.rejected("RECEIPT_SCHEMA_INVALID", receipt=bad)
        bad = dict(r, approved=True)
        self.rejected("RECEIPT_SCHEMA_INVALID", receipt=bad)

    def test_receipt_must_be_plain_dictionary(self):
        for x in (None, [], "{}", 2):
            with self.subTest(x=x):
                self.rejected("RECEIPT_SCHEMA_INVALID", receipt=x)

    def test_receipt_wrong_schema_or_action(self):
        for key, value in (("schema", "v2"), ("action", "deploy")):
            with self.subTest(key=key):
                self.rejected("RECEIPT_SCOPE_INVALID", receipt=signed_receipt(**{key: value}))

    def test_id_is_strict_hex128(self):
        for x in (True, None, "1", "G" * 32):
            with self.subTest(x=x):
                self.rejected("RECEIPT_ID_INVALID", receipt=signed_receipt(approval_id=x))

    def test_local_operator_identity_is_pinned(self):
        self.rejected("OPERATOR_MISMATCH", receipt=signed_receipt(operator_id="github-jo-reference-owner"))
        self.rejected("TRUST_CONTEXT_INVALID", trusted_operator_id="other-user")

    def test_other_proposal_same_branch_cannot_reuse_receipt(self):
        self.rejected("PROPOSAL_MISMATCH", p=proposal(issue_id=99), receipt=signed_receipt())
        self.rejected("PROPOSAL_MISMATCH", p=proposal(paths=["docs/other.md"]), receipt=signed_receipt())

    def test_different_path_order_is_not_reusable(self):
        p = proposal(paths=["docs/a.md", "docs/b.md"])
        other = proposal(paths=["docs/b.md", "docs/a.md"])
        self.rejected("PROPOSAL_MISMATCH", p=other, receipt=signed_receipt(p))

    def test_repo_and_base_in_receipt_are_pinned(self):
        self.rejected("RECEIPT_SCOPE_INVALID", receipt=signed_receipt(repository="jo-reference-owner/JoLightAI"))
        self.rejected("RECEIPT_SCOPE_INVALID", receipt=signed_receipt(base_sha="f"*40))

    def test_future_receipt_is_not_valid(self):
        self.rejected("RECEIPT_EXPIRED_OR_FUTURE", receipt=signed_receipt(issued_at=NOW+1, expires_at=NOW+40))

    def test_receipt_expires_on_boundary(self):
        self.rejected("RECEIPT_EXPIRED_OR_FUTURE", receipt=signed_receipt(issued_at=NOW-10, expires_at=NOW))

    def test_receipt_ttl_max_ten_minutes(self):
        self.rejected("RECEIPT_TIME_INVALID", receipt=signed_receipt(issued_at=NOW-2, expires_at=NOW+600))
        self.assertTrue(self.check(receipt=signed_receipt(issued_at=NOW-1, expires_at=NOW+599))["decision"].startswith("BLOCKED"))

    def test_invalid_time_types_and_ranges(self):
        for k, v in (("issued_at", True), ("expires_at", "tomorrow"),
                     ("issued_at", -1), ("expires_at", NOW-20)):
            with self.subTest(k=k, v=v):
                self.rejected("RECEIPT_TIME_INVALID", receipt=signed_receipt(**{k: v}))

    def test_malformed_mac_rejected(self):
        for mac in (True, None, "0", "F"*64, "g"*64):
            with self.subTest(mac=mac):
                r = signed_receipt(); r["mac_sha256"] = mac
                self.rejected("MAC_INVALID", receipt=r)

    def test_unsigned_tampering_detected(self):
        r = signed_receipt()
        for k, v in (("expires_at", NOW+200), ("approval_id", "b"*32)):
            with self.subTest(k=k):
                x = dict(r); x[k] = v
                self.rejected("MAC_MISMATCH", receipt=x)

    def test_wrong_key_rejected(self):
        self.rejected("MAC_MISMATCH", trusted_key=b"x"*32)

    def test_short_and_missing_secret_are_fail_closed(self):
        for key in (None, "password", b"abc", [], True):
            with self.subTest(key=repr(key)):
                self.rejected("TRUST_CONTEXT_INVALID", trusted_key=key)

    def test_trusted_now_must_be_integer(self):
        for x in (0, True, "100", 2.2, None):
            with self.subTest(now=x):
                self.rejected("TRUST_CONTEXT_INVALID", trusted_now=x)

    def test_no_side_effect_modules(self):
        src = (Path(__file__).resolve().parents[1] / "software_change_approval_b1.py").read_text()
        for term in ("import os", "import socket", "import subprocess", "import sqlite3",
                     "requests", "git push", "open(", "def issue_approval(", "def execute("):
            with self.subTest(term=term):
                self.assertNotIn(term, src)

    def test_no_mutation_and_no_secret_or_receipt_in_result(self):
        p, r = proposal(), signed_receipt()
        oldp, oldr = copy.deepcopy(p), copy.deepcopy(r)
        output = self.check(p, r)
        self.assertEqual((p, r), (oldp, oldr))
        self.assertNotIn(KEY.decode(), repr(output))
        self.assertNotIn(r["mac_sha256"], repr(output))

    def test_invalid_key_does_not_leak_value_in_error(self):
        key = b"bad"
        with self.assertRaises(b1.ApprovalRejected) as e:
            self.check(trusted_key=key)
        self.assertNotIn("bad", str(e.exception))


if __name__ == "__main__":
    unittest.main()
