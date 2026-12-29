"""Structured, *non-authorizing* scope for existing JoControl manual Work handoffs.

This is an adapter for the pre-existing B0 dry-run contract, not a second
policy engine, grant issuer, executor, database, queue, or provider adapter.
Only a GitHub-visible commit with a complete file list restricted to declared
documentation/test paths can acquire a CI delivery observation. It cannot gain execution authority.
"""
from __future__ import annotations


from JoControl.software_change_contract import (
    ALLOWED_INTENTS, ContractRejected, MAX_PATHS, POLICY_REVISION,
    SCHEMA, TEST_PROFILE, validate_proposal, SHA40,
)

FORM_KEYS = frozenset({"intent", "paths", "scope_ack"})
STORED_KEYS = frozenset({
    "schema", "policy_revision", "proposal_sha256", "source_issue_id",
    "repository", "expected_base_sha", "intent", "paths",
    "test_profile", "decision", "execution_authorized",
})
MODE = "BLOCKED_OPERATOR_APPROVAL_REQUIRED"
MAX_PATHS_TEXT = 450
MAX_PATCH = 100_000


class ScopeRejected(ValueError):
    """Stable failure reason; never echo model or user input."""

    pass


def _reject(reason):
    raise ScopeRejected(reason)


def from_form(fields: dict, *, pr: int, parent: str, repository: str) -> dict:
    """Validate the explicit UI acknowledgement, then re-use B0 validation.

    A PR on GitHub is also an issue-numbered object; source_issue_id here
    identifies the linked existing Draft PR, not an independently verified
    task issue. This does not authorize any code execution.
    """
    if type(fields) is not dict or set(fields) != FORM_KEYS:
        _reject("STRUCTURED_SCOPE_REQUIRED")
    if fields["scope_ack"] != "on":
        _reject("OPERATOR_SCOPE_ACK_REQUIRED")
    intent = fields["intent"]
    if type(intent) is not str or intent not in ALLOWED_INTENTS:
        _reject("SCOPE_INTENT_NOT_ADMITTED")
    raw = fields["paths"]
    if (type(raw) is not str or not 1 <= len(raw) <= MAX_PATHS_TEXT
            or "\x00" in raw):
        _reject("SCOPE_PATHS_INVALID")
    paths = [line.strip() for line in raw.splitlines()]
    if (not 1 <= len(paths) <= MAX_PATHS or
            any(not path for path in paths)):
        _reject("SCOPE_PATHS_INVALID")
    proposal = {
        "version": SCHEMA, "issue_id": pr, "repository": repository,
        "base_sha": parent, "intent": intent,
        "paths": sorted(paths), "test_profile": TEST_PROFILE,
    }
    try:
        result = validate_proposal(proposal, expected_base_sha=parent, expected_repository=repository)
    except (ContractRejected, TypeError, ValueError, OverflowError):
        _reject("SCOPE_B0_CONTRACT_REJECTED")
    return {
        "schema": SCHEMA,
        "policy_revision": result["policy_revision"],
        "proposal_sha256": result["proposal_sha256"],
        "source_issue_id": result["source_issue_id"],
        "repository": result["repository"],
        "expected_base_sha": result["expected_base_sha"],
        "intent": result["intent"],
        "paths": result["paths"],
        "test_profile": result["test_profile"],
        "decision": MODE,
        "execution_authorized": False,
    }


def revalidate(scope, *, pr: int, parent: str, repository: str) -> None:
    """Never trust serialized SQLite JSON or a model-supplied scope blindly."""
    if type(scope) is not dict or set(scope) != STORED_KEYS:
        _reject("STORED_SCOPE_SCHEMA_INVALID")
    if (scope.get("decision") != MODE or
            scope.get("execution_authorized") is not False or
            scope.get("schema") != SCHEMA or
            scope.get("policy_revision") != POLICY_REVISION or
            scope.get("repository") != repository or
            type(scope.get("source_issue_id")) is not int or scope.get("source_issue_id") != pr or
            scope.get("expected_base_sha") != parent):
        _reject("STORED_SCOPE_NOT_ADMITTED")
    proposal = {
        "version": SCHEMA, "issue_id": pr, "repository": repository,
        "base_sha": parent, "intent": scope.get("intent"),
        "paths": scope.get("paths"), "test_profile": scope.get("test_profile"),
    }
    try:
        verified = validate_proposal(proposal, expected_base_sha=parent, expected_repository=repository)
    except (ContractRejected, ValueError, TypeError):
        _reject("STORED_SCOPE_INVALID")
    if verified["proposal_sha256"] != scope.get("proposal_sha256") or verified["paths"] != scope.get("paths"):
        _reject("STORED_SCOPE_HASH_MISMATCH")


def require_commit_scope(commit, scope, *, pr: int, parent: str, head: str, repository: str, files_complete: bool) -> None:
    """Constrain a *delivery observation* to the declared exact paths.

    The caller independently obtains the exact head, repository and complete
    GitHub commit-files list; this function checks the single-parent binding. A response with missing, malformed, renamed,
    deleted, binary, oversized or unlisted files is refused; no partial
    success, no best-effort assumptions, no bypass via green CI alone.
    """
    revalidate(scope, pr=pr, parent=parent, repository=repository)
    if (files_complete is not True or type(head) is not str or SHA40.fullmatch(head) is None
            or head == parent):
        _reject("COMMIT_FILES_UNVERIFIED")
    if type(commit) is not dict or commit.get("sha") != head:
        _reject("COMMIT_DETAILS_UNAVAILABLE")
    parents = commit.get("parents")
    if type(parents) is not list or len(parents) != 1 or type(parents[0]) is not dict or parents[0].get("sha") != parent:
        _reject("COMMIT_PARENT_UNVERIFIED")
    message = commit.get("commit", {}).get("message") if type(commit.get("commit")) is dict else None
    if type(message) is not str:
        _reject("COMMIT_MESSAGE_INVALID")
    marker = "JoTasks-Scope: " + scope["proposal_sha256"]
    if [line for line in message.splitlines() if line.startswith("JoTasks-Scope:")] != [marker]:
        _reject("COMMIT_SCOPE_TRAILER_MISMATCH")

    files = commit.get("files")
    declared = set(scope["paths"])
    if (type(files) is not list or not 1 <= len(files) <= len(declared)
            or len(declared) > MAX_PATHS):
        _reject("COMMIT_FILES_UNVERIFIED")
    observed = set()
    for row in files:
        if type(row) is not dict:
            _reject("COMMIT_FILE_INVALID")
        name = row.get("filename")
        if (type(name) is not str or name not in declared or name in observed
                or row.get("status") not in ("modified", "added")
                or "previous_filename" in row
                or type(row.get("patch")) is not str
                or not 1 <= len(row["patch"]) <= MAX_PATCH):
            _reject("COMMIT_FILE_OUT_OF_SCOPE")
        observed.add(name)
    # A proper subset is acceptable: it may touch fewer files, never more.
    # No execution right is ever issued by this function.
