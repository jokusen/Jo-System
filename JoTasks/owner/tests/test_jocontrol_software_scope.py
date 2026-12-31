"""B0 scope binding for manual Work handoff: proposal, never authority."""
import copy
import unittest

from jocontrol_software_scope import (
    MODE, ScopeRejected, from_form, revalidate, require_commit_scope,
)
from software_change_contract import (
    SCHEMA, POLICY_REVISION, REPOSITORY, TEST_PROFILE,
    validate_proposal,
)


PR = 64
BASE = "b" * 40
FILES = ["docs/structured_scope.md", "docs/scope_contract.md"]


def input_fields(intent="documentation_only", paths=None, ack="on"):
    return {"intent": intent, "paths": "\n".join(paths if paths is not None else FILES),
            "scope_ack": ack}


def commit(scope, files=None, *, marker=True):
    lines = ["Change", "", "JoTasks-Request: " + "a"*32]
    if marker:
        lines.append("JoTasks-Scope: " + scope["proposal_sha256"])
    return {
        "commit": {"message": "\n".join(lines)},
        "files": (files if files is not None else [
            {"filename": "docs/structured_scope.md", "status": "modified",
             "patch": "@@ -1 +1 @@\n-before\n+after"},
        ]),
    }


class ScopeContractTests(unittest.TestCase):
    def setUp(self):
        self.scope = from_form(input_fields(), pr=PR, parent=BASE)

    def test_test_only_trailer_is_bound_to_pr_and_parent(self):
        path = "tests/test_new_scope.py"
        files = [{"filename": path, "status": "modified",
                  "patch": "@@ -1 +1 @@\n-before\n+after"}]
        for other_pr, other_parent in ((PR + 1, BASE), (PR, "c" * 40)):
            with self.subTest(other_pr=other_pr, other_parent=other_parent):
                first = from_form(input_fields("test_only", [path]), pr=PR, parent=BASE)
                second = from_form(input_fields("test_only", [path]),
                                   pr=other_pr, parent=other_parent)
                self.assertNotEqual(first["proposal_sha256"], second["proposal_sha256"])
                for own, foreign, pr, parent in (
                    (first, second, PR, BASE),
                    (second, first, other_pr, other_parent),
                ):
                    with self.subTest(pr=pr, parent=parent):
                        valid = commit(own, files)
                        self.assertIsNone(require_commit_scope(valid, own, pr=pr, parent=parent))
                        duplicate = copy.deepcopy(valid)
                        duplicate["commit"]["message"] += "\nJoTasks-Scope: " + own["proposal_sha256"]
                        for invalid in (commit(foreign, files), duplicate):
                            with self.assertRaises(ScopeRejected):
                                require_commit_scope(invalid, own, pr=pr, parent=parent)
                            self.assertIsNone(require_commit_scope(valid, own, pr=pr, parent=parent))

    def test_reuses_exact_existing_b0_contract_digest(self):
        self.assertEqual(self.scope["schema"], SCHEMA)
        self.assertEqual(self.scope["policy_revision"], POLICY_REVISION)
        self.assertEqual(self.scope["repository"], REPOSITORY)
        self.assertEqual(self.scope["source_issue_id"], PR)
        self.assertEqual(self.scope["test_profile"], TEST_PROFILE)
        self.assertEqual(self.scope["expected_base_sha"], BASE)
        proposal = {
            "version": SCHEMA, "issue_id": PR, "repository": REPOSITORY,
            "base_sha": BASE, "intent": "documentation_only",
            "paths": sorted(FILES), "test_profile": TEST_PROFILE,
        }
        original = validate_proposal(proposal, expected_base_sha=BASE)
        self.assertEqual(self.scope["proposal_sha256"], original["proposal_sha256"])
        self.assertEqual(self.scope["decision"], MODE)
        self.assertIs(self.scope["execution_authorized"], False)
        self.assertIsNone(revalidate(self.scope, pr=PR, parent=BASE))

    def test_only_explicit_ack_and_complete_form(self):
        for changes in (
            {"scope_ack": ""},
            {"scope_ack": "yes"},
            {"intent": "run_shell"},
            {"paths": ""},
            {"paths": "docs/ok.md\n"},
        ):
            if changes.get("paths") == "docs/ok.md\n":
                # A single trailing newline is allowed by splitlines.
                continue
            with self.subTest(changes=changes):
                with self.assertRaises(ScopeRejected):
                    from_form(input_fields() | changes, pr=PR, parent=BASE)
        for fields in ({}, {"intent": "documentation_only", "paths": "docs/a.md"},
                       input_fields() | {"model": "codex"}):
            with self.assertRaises(ScopeRejected):
                from_form(fields, pr=PR, parent=BASE)

    def test_docs_and_tests_paths_are_narrow_and_non_executable(self):
        t = from_form(input_fields("test_only", ["tests/test_new_scope.py"]),
                      pr=PR, parent=BASE)
        self.assertEqual(t["paths"], ["tests/test_new_scope.py"])
        for intent, paths in (
            ("documentation_only", ["jotasks.py"]),
            ("documentation_only", ["docs/../../secrets.md"]),
            ("documentation_only", [".github/workflows/regression.yml"]),
            ("documentation_only", ["docs/scripts.sh"]),
            ("test_only", ["tests/setup.py"]),
            ("test_only", ["docs/guide.md"]),
            ("test_only", ["tests/test_ok.py", "tests/test_ok.py"]),
            ("test_only", ["tests/test_a.py"] * 4),
            ("test_only", ["tests/.hidden/test_x.py"]),
            ("documentation_only", ["docs/hello world.md"]),
            ("documentation_only", ["docs/<script>.md"]),
        ):
            with self.subTest(intent=intent, paths=paths):
                with self.assertRaises(ScopeRejected):
                    from_form(input_fields(intent, paths), pr=PR, parent=BASE)

    def test_tampering_with_record_hash_or_permission_is_rejected(self):
        for changes in (
            {"proposal_sha256": "0"*64},
            {"decision": "APPROVED"},
            {"execution_authorized": True},
            {"source_issue_id": 65},
            {"repository": "jo-reference-owner/JoHome"},
            {"expected_base_sha": "c"*40},
            {"paths": ["docs/unlisted.md"]},
            {"paths": ["docs/structured_scope.md", "docs/scope_contract.md", "../secret"]},
            {"intent": "test_only"},
            {"test_profile": "custom"},
            {"extra": "x"},
        ):
            with self.subTest(changes=changes):
                with self.assertRaises(ScopeRejected):
                    revalidate(copy.deepcopy(self.scope) | changes, pr=PR, parent=BASE)
        with self.assertRaises(ScopeRejected):
            revalidate(self.scope, pr=PR+1, parent=BASE)
        with self.assertRaises(ScopeRejected):
            revalidate(self.scope, pr=PR, parent="c"*40)

    def test_delivery_must_have_exact_scope_marker_and_allowed_text_files(self):
        self.assertIsNone(require_commit_scope(commit(self.scope), self.scope,
                                               pr=PR, parent=BASE))
        changed = [{"filename": x, "status": "added",
                    "patch": "@@ -0,0 +1 @@\n+content"} for x in FILES]
        self.assertIsNone(require_commit_scope(
            commit(self.scope, changed), self.scope, pr=PR, parent=BASE))
        for bad in (
            commit(self.scope, marker=False),
            commit(self.scope, [{"filename": "jotasks.py", "status": "modified",
                                 "patch": "@@ -1 +1 @@\n+hack"}]),
            commit(self.scope, [{"filename": "docs/structured_scope.md",
                                 "status": "removed", "patch": "@@ -1,1 +0,0 @@\n-content"}]),
            commit(self.scope, [{"filename": "docs/structured_scope.md",
                                 "status": "renamed", "previous_filename": "docs/old.md",
                                 "patch": "@@ -1 +1 @@\n-old\n+new"}]),
            commit(self.scope, [{"filename": "docs/structured_scope.md",
                                 "status": "modified"}]),
            commit(self.scope, [{"filename": "docs/structured_scope.md",
                                 "status": "modified", "patch": ""}]),
            commit(self.scope, [{"filename": "docs/structured_scope.md",
                                 "status": "modified", "patch": "x"*100001}]),
            commit(self.scope, []),
            commit(self.scope, None) | {"files": "invalid"},
            commit(self.scope, [{"filename": "docs/structured_scope.md",
                                 "status": "modified", "patch": "@@"}] * 2),
        ):
            with self.subTest(bad=str(bad)[:65]):
                with self.assertRaises(ScopeRejected):
                    require_commit_scope(bad, self.scope, pr=PR, parent=BASE)

    def test_no_standalone_authorization_even_for_valid_proposal(self):
        self.assertFalse(self.scope["execution_authorized"])
        self.assertEqual(self.scope["decision"], "BLOCKED_OPERATOR_APPROVAL_REQUIRED")
        self.assertNotIn("execute", self.scope)
        self.assertNotIn("provider", self.scope)


if __name__ == "__main__":
    unittest.main()
