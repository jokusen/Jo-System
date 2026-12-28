from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import unittest

from JoLight.delivery.delivery_capsule import CapsuleError, bundle_metadata
from JoLight.delivery.validate_delivery_bundle import BundleError, validate_bundle


CONTENT = "print('safe')\n"
DIGEST = hashlib.sha256(CONTENT.encode("utf-8")).hexdigest()


def valid_bundle(*, branch: str = "feature/delivery", path: str = "jolight/example.py") -> dict:
    return {
        "schema": "jolight-delivery-v1",
        "repository": "example/Jo-System",
        "parent_sha": "a" * 40,
        "target_branch": branch,
        "scope": "final-p2-contract-v1",
        "commit_message": "Test final delivery contract",
        "hardware_action": "NONE",
        "files": [{
            "path": path,
            "action": "add",
            "mode": "100644",
            "sha256": DIGEST,
            "content_utf8": CONTENT,
        }],
        "tests": [{"name": "unit", "status": "PASS"}],
    }


def schema_accepts_target_branch(value: str) -> bool:
    schema_path = Path(__file__).resolve().parents[1] / "JoLight/delivery/delivery-bundle.schema.json"
    rule = json.loads(schema_path.read_text(encoding="utf-8"))["properties"]["target_branch"]
    if len(value) < rule.get("minLength", 0) or len(value) > rule.get("maxLength", 10**9):
        return False
    if re.fullmatch(rule["pattern"], value) is None:
        return False
    forbidden = rule.get("not", {}).get("pattern")
    if forbidden and re.search(forbidden, value) is not None:
        return False
    return True


class FinalDeliveryContractTests(unittest.TestCase):
    def test_git_valid_branch_contract_is_shared(self):
        for branch in ("feature/delivery", "phase6/fixture-discovery", "release/v1.2-rc1"):
            with self.subTest(branch=branch):
                self.assertTrue(schema_accepts_target_branch(branch))
                self.assertEqual(validate_bundle(valid_bundle(branch=branch))["target_branch"], branch)
                self.assertEqual(bundle_metadata(valid_bundle(branch=branch))["target_branch"], branch)

    def test_git_rejected_branch_components_fail_in_all_layers(self):
        for branch in (
            "feature/.hidden",
            "feature/topic.lock",
            "feature/topic.lock/next",
            "feature/a..b",
            "feature/end.",
        ):
            with self.subTest(branch=branch):
                self.assertFalse(schema_accepts_target_branch(branch))
                with self.assertRaises(BundleError):
                    validate_bundle(valid_bundle(branch=branch))
                with self.assertRaises(CapsuleError):
                    bundle_metadata(valid_bundle(branch=branch))

    def test_case_variants_of_git_metadata_path_are_rejected(self):
        for path in (".Git/evil", "src/.GIT/config", "a/.gIt/index", ".git/config"):
            with self.subTest(path=path):
                with self.assertRaises(BundleError):
                    validate_bundle(valid_bundle(path=path))
                with self.assertRaises(CapsuleError):
                    bundle_metadata(valid_bundle(path=path))


if __name__ == "__main__":
    unittest.main()
