import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from JoLight.delivery.validate_delivery_bundle import (
    BundleError,
    validate_bundle,
    validate_parent_tree,
)


PARENT = "a" * 40
CONTENT = "print('safe')\n"
DIGEST = hashlib.sha256(CONTENT.encode("utf-8")).hexdigest()
EMPTY_DIGEST = hashlib.sha256(b"").hexdigest()


def canonical_schema():
    schema_path = Path(__file__).resolve().parents[1] / "JoLight/delivery/delivery-bundle.schema.json"
    return json.loads(schema_path.read_text(encoding="utf-8"))


def schema_accepts_file_entry(entry):
    """Evaluate the canonical schema's small file-entry oneOf contract."""
    branches = canonical_schema()["properties"]["files"]["items"]["oneOf"]

    def accepts(branch):
        if any(name not in entry for name in branch["required"]):
            return False
        properties = branch["properties"]
        if branch.get("additionalProperties") is False and set(entry) - set(properties):
            return False
        for name, value in entry.items():
            rule = properties[name]
            if "const" in rule and value != rule["const"]:
                return False
            if "enum" in rule and value not in rule["enum"]:
                return False
            if rule.get("type") == "string" and not isinstance(value, str):
                return False
            if "minLength" in rule and len(value) < rule["minLength"]:
                return False
            if "pattern" in rule and re.fullmatch(rule["pattern"], value) is None:
                return False
        return True

    return sum(accepts(branch) for branch in branches) == 1


def schema_accepts_identifier(name, value):
    rule = canonical_schema()["properties"][name]
    if not isinstance(value, str):
        return False
    if len(value) < rule.get("minLength", 0):
        return False
    if len(value) > rule.get("maxLength", len(value)):
        return False
    if "pattern" in rule and re.fullmatch(rule["pattern"], value) is None:
        return False
    blocked = rule.get("not", {}).get("pattern")
    if blocked and re.search(blocked, value):
        return False
    return True


def valid_bundle():
    return {
        "schema": "jolight-delivery-v1",
        "repository": "example/Jo-System",
        "parent_sha": PARENT,
        "target_branch": "p0/example",
        "scope": "example-scope",
        "commit_message": "Add example",
        "hardware_action": "NONE",
        "files": [
            {
                "path": "jolight/example.py",
                "action": "add",
                "mode": "100644",
                "sha256": DIGEST,
                "content_utf8": CONTENT,
            }
        ],
        "tests": [{"name": "unit", "status": "PASS", "command": "python -m unittest"}],
    }


class DeliveryBundleValidationTests(unittest.TestCase):
    def test_canonical_schema_binds_modes_to_non_delete_actions(self):
        add = dict(valid_bundle()["files"][0])
        self.assertTrue(schema_accepts_file_entry(add))
        add["action"] = "update"
        add["mode"] = "100755"
        self.assertTrue(schema_accepts_file_entry(add))

        for invalid in (
            {key: value for key, value in add.items() if key != "mode"},
            {**add, "mode": "100600"},
            {"path": "old.py", "action": "delete", "mode": "100644", "sha256": EMPTY_DIGEST},
        ):
            with self.subTest(entry=invalid):
                self.assertFalse(schema_accepts_file_entry(invalid))
        self.assertTrue(schema_accepts_file_entry(
            {"path": "old.py", "action": "delete", "sha256": EMPTY_DIGEST}
        ))

    def test_canonical_identifier_contract_matches_runtime_validator(self):
        self.assertTrue(schema_accepts_identifier("target_branch", "p0/example"))
        self.assertTrue(schema_accepts_identifier("scope", "example-scope"))
        validate_bundle(valid_bundle())

        for invalid in ("feature+delivery", "bad..branch", "bad/", "a" * 201):
            with self.subTest(target_branch=invalid):
                self.assertFalse(schema_accepts_identifier("target_branch", invalid))
                bundle = valid_bundle()
                bundle["target_branch"] = invalid
                with self.assertRaisesRegex(BundleError, "canonical identifier contract"):
                    validate_bundle(bundle)

        for invalid in ("phase6/fixture-discovery", "scope+extra", "a" * 201):
            with self.subTest(scope=invalid):
                self.assertFalse(schema_accepts_identifier("scope", invalid))
                bundle = valid_bundle()
                bundle["scope"] = invalid
                with self.assertRaisesRegex(BundleError, "canonical identifier contract"):
                    validate_bundle(bundle)

    def test_valid_bundle(self):
        result = validate_bundle(
            valid_bundle(),
            repository="example/Jo-System",
            expected_parent=PARENT,
            target_branch="p0/example",
            expected_scope="example-scope",
        )
        self.assertTrue(result["ok"])
        self.assertTrue(result["has_complete_file_contents"])
        self.assertFalse(result["parent_tree_checked"])

    def test_stale_parent_is_rejected(self):
        with self.assertRaisesRegex(BundleError, "stale parent"):
            validate_bundle(valid_bundle(), expected_parent="b" * 40)

    def test_scope_mismatch_is_rejected(self):
        with self.assertRaisesRegex(BundleError, "scope mismatch"):
            validate_bundle(valid_bundle(), expected_scope="other-scope")

    def test_path_traversal_is_rejected(self):
        bundle = valid_bundle()
        bundle["files"][0]["path"] = "../secret.txt"
        with self.assertRaisesRegex(BundleError, "unsafe repository path"):
            validate_bundle(bundle)

    def test_git_metadata_paths_are_rejected(self):
        for path in (".git/evil", "src/.git/config"):
            with self.subTest(path=path):
                bundle = valid_bundle()
                bundle["files"][0]["path"] = path
                with self.assertRaisesRegex(BundleError, "unsafe repository path"):
                    validate_bundle(bundle)

    def test_hash_mismatch_is_rejected(self):
        bundle = valid_bundle()
        bundle["files"][0]["content_utf8"] = "changed\n"
        with self.assertRaisesRegex(BundleError, "sha256 mismatch"):
            validate_bundle(bundle)

    def test_hardware_action_must_be_none(self):
        bundle = valid_bundle()
        bundle["hardware_action"] = "DMX"
        with self.assertRaisesRegex(BundleError, "hardware_action"):
            validate_bundle(bundle)

    def test_unknown_top_level_field_is_rejected(self):
        bundle = valid_bundle()
        bundle["surprise"] = True
        with self.assertRaisesRegex(BundleError, "unknown top-level fields"):
            validate_bundle(bundle)

    def test_patch_is_optional_but_paths_must_match(self):
        bundle = valid_bundle()
        bundle["unified_patch"] = (
            "diff --git a/jolight/example.py b/jolight/example.py\n"
            "new file mode 100644\n"
        )
        result = validate_bundle(bundle)
        self.assertTrue(result["has_unified_patch"])
        self.assertTrue(result["has_complete_file_contents"])

    def test_git_generated_patch_with_spaces_unicode_and_quotes(self):
        for name in ("two words.txt", "café.txt", 'quote"file.txt'):
            for quote in ("true", "false"):
                with self.subTest(name=name, quote=quote), tempfile.TemporaryDirectory() as tmp:
                    subprocess.run(["git", "init", "-q", tmp], check=True)
                    (Path(tmp) / name).write_text(CONTENT, encoding="utf-8")
                    subprocess.run(["git", "-C", tmp, "add", "--", name], check=True)
                    patch = subprocess.check_output(
                        ["git", "-C", tmp, "-c", f"core.quotePath={quote}", "diff", "--cached"],
                        text=True)
                    bundle = valid_bundle()
                    bundle["files"][0]["path"] = name
                    bundle["unified_patch"] = patch
                    self.assertTrue(validate_bundle(bundle)["has_unified_patch"])

    def test_patch_cannot_replace_final_file_contents(self):
        bundle = valid_bundle()
        del bundle["files"][0]["content_utf8"]
        bundle["unified_patch"] = (
            "diff --git a/jolight/example.py b/jolight/example.py\n"
            "new file mode 100644\n"
        )
        with self.assertRaisesRegex(BundleError, "content_utf8 is required"):
            validate_bundle(bundle)

    def test_patch_extra_path_is_rejected(self):
        bundle = valid_bundle()
        bundle["unified_patch"] = (
            "diff --git a/jolight/example.py b/jolight/example.py\n"
            "diff --git a/jolight/extra.py b/jolight/extra.py\n"
        )
        with self.assertRaisesRegex(BundleError, "patch/manifest path mismatch"):
            validate_bundle(bundle)

    def test_binary_patch_is_rejected(self):
        bundle = valid_bundle()
        bundle["unified_patch"] = (
            "diff --git a/jolight/example.py b/jolight/example.py\n"
            "GIT binary patch\n"
        )
        with self.assertRaisesRegex(BundleError, "binary patches are forbidden"):
            validate_bundle(bundle)

    def test_text_containing_binary_patch_words_is_not_a_binary_patch(self):
        bundle = valid_bundle()
        contents = "GIT binary patch\nBinary files a/test and b/test differ\n"
        bundle["files"][0]["content_utf8"] = contents
        bundle["files"][0]["sha256"] = hashlib.sha256(contents.encode()).hexdigest()
        bundle["unified_patch"] = (
            "diff --git a/jolight/example.py b/jolight/example.py\n"
            "@@ -0,0 +1,2 @@\n+GIT binary patch\n+Binary files a/test and b/test differ\n"
        )
        self.assertTrue(validate_bundle(bundle)["has_unified_patch"])

    def test_explicit_null_content_on_delete_is_rejected(self):
        bundle = valid_bundle()
        bundle["files"] = [{
            "path": "jolight/old.py", "action": "delete",
            "sha256": EMPTY_DIGEST, "content_utf8": None,
        }]
        with self.assertRaisesRegex(BundleError, "must not contain content_utf8"):
            validate_bundle(bundle)

    def test_invalid_and_delete_modes_are_rejected(self):
        bundle = valid_bundle()
        bundle["files"][0]["mode"] = "100600"
        with self.assertRaisesRegex(BundleError, "mode must be 100644 or 100755"):
            validate_bundle(bundle)
        bundle["files"] = [{
            "path": "jolight/old.py", "action": "delete", "mode": "100644",
            "sha256": EMPTY_DIGEST,
        }]
        with self.assertRaisesRegex(BundleError, "delete entry must not contain mode"):
            validate_bundle(bundle)

    def test_manifest_ancestor_collision_is_rejected(self):
        bundle = valid_bundle()
        child = dict(bundle["files"][0])
        child["path"] = "jolight/example.py"
        bundle["files"] = [
            {
                "path": "jolight", "action": "add", "mode": "100644",
                "sha256": DIGEST, "content_utf8": CONTENT,
            },
            child,
        ]
        with self.assertRaisesRegex(BundleError, "ancestor"):
            validate_bundle(bundle)

    def test_parent_tree_directory_entry_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.invalid"], check=True)
            subprocess.run(["git", "-C", str(root), "config", "user.name", "test"], check=True)
            (root / "jolight").mkdir()
            (root / "jolight" / "existing.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-qm", "seed"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            bundle = valid_bundle()
            bundle["parent_sha"] = parent
            bundle["files"] = [{
                "path": "jolight", "action": "update", "mode": "100644",
                "sha256": DIGEST, "content_utf8": CONTENT,
            }]
            validate_bundle(bundle)
            with self.assertRaisesRegex(BundleError, "directory"):
                validate_parent_tree(bundle, repo_root=str(root), parent_sha=parent)

    def test_parent_must_be_commit_object_not_peelable_tag(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            subprocess.run(["git", "-C", tmp, "config", "user.email", "test@example.invalid"], check=True)
            subprocess.run(["git", "-C", tmp, "config", "user.name", "test"], check=True)
            subprocess.run(["git", "-C", tmp, "commit", "--allow-empty", "-qm", "seed"], check=True)
            subprocess.run(["git", "-C", tmp, "tag", "-am", "tag", "tag"], check=True)
            tag = subprocess.check_output(["git", "-C", tmp, "rev-parse", "tag"], text=True).strip()
            bundle = valid_bundle()
            bundle["parent_sha"] = tag
            with self.assertRaises(BundleError):
                validate_bundle(bundle, parent_repo_root=tmp)

    def test_parent_tree_action_semantics_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.invalid"], check=True)
            subprocess.run(["git", "-C", str(root), "config", "user.name", "test"], check=True)
            (root / "existing.txt").write_text("old\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-qm", "seed"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            bundle = valid_bundle()
            bundle["parent_sha"] = parent
            bundle["files"][0]["path"] = "existing.txt"
            with self.assertRaisesRegex(BundleError, "add path already exists"):
                validate_parent_tree(bundle, repo_root=str(root), parent_sha=parent)


if __name__ == "__main__":
    unittest.main()
