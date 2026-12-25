"""JoControl PR-B0: pure software-change *proposal* validation.

This module MUST NOT be exposed as a runnable JoTasks/GitHub job kind.
No subprocess, filesystem, network, Git operations, approval issuance,
patch application, or side effect is permitted in this stage.
"""
import hashlib
import json
import re

SCHEMA = "jocontrol-software-change-proposal-v1"
POLICY_REVISION = "b0-portable-doc-or-test-proposal-v1"
TEST_PROFILE = "jotasks-stdlib-simulated"
ALLOWED_INTENTS = {"documentation_only": "docs", "test_only": "tests"}
REQUIRED_FIELDS = frozenset({
    "version", "issue_id", "repository", "base_sha",
    "intent", "paths", "test_profile",
})
MAX_PATHS = 3
MAX_JSON_BYTES = 2048
SHA40 = re.compile(r"[0-9a-f]{40}\Z", re.ASCII)
PATH = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-/]*\Z", re.ASCII)


class ContractRejected(ValueError):
    """Deliberately generic reason codes; no untrusted content in errors."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _reject(code):
    raise ContractRejected(code)


def _validate_path(path, root):
    if not isinstance(path, str) or not 6 <= len(path) <= 130:
        _reject("PATH_INVALID")
    if not PATH.fullmatch(path):
        _reject("PATH_INVALID")
    pieces = path.split("/")
    if len(pieces) < 2 or pieces[0] != root:
        _reject("PATH_OUT_OF_SCOPE")
    if any(not p or p.startswith(".") or p.endswith(".")
           or re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", p.split(".")[0], re.IGNORECASE)
           for p in pieces):
        _reject("PATH_INVALID")
    # Only ordinary documentation or test Python modules in this first
    # dry-run stage; changing CI, workflows or runner settings is never valid.
    if root == "docs" and not path.endswith(".md"):
        _reject("PATH_OUT_OF_SCOPE")
    if root == "tests" and (
        not path.endswith(".py") or not pieces[-1].startswith("test_")
    ):
        _reject("PATH_OUT_OF_SCOPE")


def validate_proposal(data, *, expected_base_sha, expected_repository):
    """Return a BLOCKED plan; *never* grant execution or merge authority.

    expected_repository and expected_base_sha must come from the caller's
    independently established repository and branch head, not the issue body.
    The result is not an approval
    token and must not be used to execute any commands.
    """
    if type(data) is not dict or set(data) != REQUIRED_FIELDS:
        _reject("SCHEMA_INVALID")
    if data["version"] != SCHEMA:
        _reject("VERSION_UNSUPPORTED")
    if type(data["issue_id"]) is not int or not 1 <= data["issue_id"] <= 9999999:
        _reject("ISSUE_ID_INVALID")
    if (type(expected_repository) is not str
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", expected_repository)):
        _reject("TRUSTED_REPOSITORY_INVALID")
    if data["repository"] != expected_repository:
        _reject("REPOSITORY_NOT_ALLOWED")
    if not isinstance(expected_base_sha, str) or not SHA40.fullmatch(expected_base_sha):
        _reject("TRUSTED_BASE_INVALID")
    if (not isinstance(data["base_sha"], str)
            or not SHA40.fullmatch(data["base_sha"])
            or data["base_sha"] != expected_base_sha):
        _reject("STALE_OR_INVALID_BASE")
    intent = data["intent"]
    if type(intent) is not str or intent not in ALLOWED_INTENTS:
        _reject("INTENT_NOT_ALLOWED")
    if data["test_profile"] != TEST_PROFILE:
        _reject("TEST_PROFILE_NOT_ALLOWED")
    paths = data["paths"]
    if (type(paths) is not list or not 1 <= len(paths) <= MAX_PATHS
            or any(type(x) is not str for x in paths)):
        _reject("PATHS_INVALID")
    if len(set(paths)) != len(paths):
        _reject("DUPLICATE_PATHS")
    for path in paths:
        _validate_path(path, ALLOWED_INTENTS[intent])

    # Do not accept conflicting file/directory prefixes or case aliases.
    seen_prefixes = {}
    files = {path.lower() for path in paths}
    if len(files) != len(paths):
        _reject("PATH_ALIAS")
    for path in paths:
        parts = path.split("/")
        for n in range(1, len(parts) + 1):
            prefix = "/".join(parts[:n])
            folded = prefix.lower()
            if (folded in seen_prefixes and seen_prefixes[folded] != prefix
                    or n < len(parts) and folded in files):
                _reject("PATH_ALIAS")
            seen_prefixes[folded] = prefix

    # Limit the normalized proposal size before any external use.
    try:
        normalized = json.dumps(data, sort_keys=True, ensure_ascii=True,
                                separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        _reject("SCHEMA_INVALID")
    if len(normalized.encode("utf-8")) > MAX_JSON_BYTES:
        _reject("PROPOSAL_TOO_LARGE")
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return {
        "schema": SCHEMA,
        "policy_revision": POLICY_REVISION,
        "proposal_sha256": digest,
        "source_issue_id": data["issue_id"],
        "repository": expected_repository,
        "expected_base_sha": expected_base_sha,
        "suggested_branch": "proposal/issue-%d-%s" % (data["issue_id"], digest[:12]),
        "intent": intent,
        "paths": sorted(paths),
        "test_profile": TEST_PROFILE,
        "allowed_next_state": "waiting_for_trusted_operator_approval",
        "decision": "BLOCKED_OPERATOR_APPROVAL_REQUIRED",
        "hardware_action": "NONE",
        "production_deployment": "NONE",
        "code_execution": "NONE",
    }
