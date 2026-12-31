"""B1c: single-writer, atomic **non-executing** local B0 approval intake.

The only caller is the existing trusted JoTasks owner, never an HTTP route,
GitHub workflow, model, browser, or separate database. Reuses B0/B1a/B1b.
Consumption is not an execution/provider/sandbox/merge grant; the only
persisted effect is an approval audit in the existing PAUSED manual handoff.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3

import jocontrol_handoff
from jocontrol_software_scope import revalidate, ScopeRejected
from software_change_contract import REPOSITORY, SCHEMA, TEST_PROFILE
from software_change_approval_b1 import verify_approval_receipt, ApprovalRejected

REQUEST_ID = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
AUDIT_SCHEMA = "jocontrol-scoped-local-approval-b1c-v1"
AUDIT_DECISION = "LOCAL_SCOPE_RECORDED_AWAITING_EXECUTION_GATES"
PRIVILEGES = ("NONE", "NO_MODEL_OR_PROVIDER_DISPATCH")
MAX_RESULT_BYTES = 8192


class IntakeBlocked(ValueError):
    """Stable, non-sensitive refusal reason."""

    pass


def _deny(reason):
    raise IntakeBlocked(reason)


def _proposal(scope: dict) -> dict:
    return {
        "version": SCHEMA,
        "issue_id": scope["source_issue_id"],
        "repository": REPOSITORY,
        "base_sha": scope["expected_base_sha"],
        "intent": scope["intent"],
        "paths": scope["paths"],
        "test_profile": TEST_PROFILE,
    }


def _record(conn, request_id):
    if (type(request_id) is not str or not REQUEST_ID.fullmatch(request_id)):
        _deny("REQUEST_ID_INVALID")
    row = conn.execute(
        """SELECT id,kind,origin,source_ref,status,attempts,result
           FROM jobs WHERE source_ref=?""",
        (jocontrol_handoff.PREFIX + request_id,),
    ).fetchone()
    if (row is None or row["kind"] != jocontrol_handoff.KIND
            or row["origin"] != "jocontrol"
            or row["status"] != "paused" or row["attempts"] != 0
            or row["source_ref"] != jocontrol_handoff.PREFIX + request_id
            or type(row["result"]) is not str
            or not 1 <= len(row["result"].encode("utf-8")) <= MAX_RESULT_BYTES):
        _deny("HANDOFF_NOT_ELIGIBLE")
    try:
        record = json.loads(row["result"])
    except (ValueError, TypeError):
        _deny("HANDOFF_INVALID")
    if (type(record) is not dict or "scope" not in record
            or "approval" in record or "proof" in record
            or type(record.get("pr")) is not int
            or type(record.get("parent")) is not str
            or not jocontrol_handoff.SHA.fullmatch(record["parent"])):
        _deny("SCOPE_OR_STATE_INVALID")
    try:
        revalidate(record["scope"], pr=record["pr"], parent=record["parent"])
    except (ScopeRejected, ValueError, TypeError, KeyError):
        _deny("SCOPE_INVALID")
    return row, record


def _check_current_pr(pull, record):
    """Only an independently fetched official PR snapshot is considered."""
    try:
        if (type(pull) is not dict or type(pull.get("number")) is not int
                or pull["number"] != record["pr"]
                or pull["state"] != "open" or pull["draft"] is not True
                or pull["head"]["repo"]["full_name"] != REPOSITORY
                or pull["base"]["repo"]["full_name"] != REPOSITORY
                or pull["head"]["sha"] != record["parent"]):
            _deny("PR_NOT_AT_EXPECTED_PARENT")
        jocontrol_handoff.scoped_pr_snapshot(pull, record)
    except (KeyError, TypeError, AttributeError, jocontrol_handoff.Conflict):
        _deny("PR_PROOF_UNAVAILABLE")


def _count_digest(conn, digest):
    # json_valid guard is a CASE, not an unchecked json_extract on an
    # untrusted/malformed legacy result. The BEGIN IMMEDIATE owner lock covers
    # uniqueness checks and the target compare-and-swap update.
    return conn.execute(
        """SELECT count(*) FROM jobs
           WHERE kind=? AND origin='jocontrol'
             AND source_ref LIKE 'manual-work:%'
             AND CASE WHEN json_valid(result)
                 THEN json_extract(result, '$.scope.proposal_sha256') = ?
                 ELSE 0 END""",
        (jocontrol_handoff.KIND, digest),
    ).fetchone()[0]


def _count_consumed_id(conn, fingerprint):
    return conn.execute(
        """SELECT count(*) FROM jobs
           WHERE kind=? AND origin='jocontrol'
             AND CASE WHEN json_valid(result)
                 THEN json_extract(result, '$.approval.approval_id_fingerprint') = ?
                 ELSE 0 END""",
        (jocontrol_handoff.KIND, fingerprint),
    ).fetchone()[0]


def consume_once(conn, *, request_id, private_receipt, trusted_key, trusted_now,
                 trusted_operator_id, current_pull):
    """Atomically record a locally reauthenticated B1a receipt, nothing else.

    conn MUST be a new existing-owner sqlite connection without a transaction.
    The caller MUST supply the independently read current GitHub PR, a key
    protected on the host, trusted server time and a B1b private receipt.
    Caller commits using the existing db() context manager; any raised error
    rolls back the BEGIN IMMEDIATE. No model call/worker queue/authority mint.
    """
    if not isinstance(conn, sqlite3.Connection) or conn.in_transaction:
        _deny("OWNER_TRANSACTION_REQUIRED")
    conn.execute("BEGIN IMMEDIATE")
    return consume_in_transaction(conn, request_id=request_id,
        private_receipt=private_receipt, trusted_key=trusted_key, trusted_now=trusted_now,
        trusted_operator_id=trusted_operator_id, current_pull=current_pull)


def consume_in_transaction(conn, *, request_id, private_receipt, trusted_key,
                           trusted_now, trusted_operator_id, current_pull):
    """Apply the same signed scope receipt checks within an atomic owner batch."""
    if not isinstance(conn, sqlite3.Connection) or not conn.in_transaction:
        _deny("OWNER_TRANSACTION_REQUIRED")
    if (type(trusted_now) is not int or trusted_now <= 0 or
            type(trusted_key) is not bytes or len(trusted_key) < 32 or
            trusted_operator_id != "jo-operator-local-operator" or
            type(private_receipt) is not dict):
        _deny("TRUST_CONTEXT_INVALID")
    # Serialized writer avoids replay in concurrent sessions/processes without
    # needing a new table, separate queue, schema migration or runner.
    row, record = _record(conn, request_id)
    _check_current_pr(current_pull, record)
    scope = record["scope"]
    proposal = _proposal(scope)
    try:
        verified = verify_approval_receipt(
            proposal, private_receipt, expected_base_sha=record["parent"],
            trusted_operator_id=trusted_operator_id, trusted_now=trusted_now,
            trusted_key=trusted_key)
    except (ApprovalRejected, TypeError, ValueError):
        _deny("RECEIPT_UNVERIFIED")
    if verified.get("decision") != "BLOCKED_PENDING_TRUSTED_ATOMIC_CONSUMPTION":
        _deny("RECEIPT_NOT_ADMITTED")
    if verified.get("proposal_sha256") != scope["proposal_sha256"]:
        _deny("RECEIPT_SCOPE_MISMATCH")
    fingerprint = verified["approval_id_fingerprint"]
    if (type(fingerprint) is not str or
            not re.fullmatch(r"[a-f0-9]{64}", fingerprint)):
        _deny("RECEIPT_FINGERPRINT_INVALID")
    if _count_digest(conn, scope["proposal_sha256"]) != 1:
        # B1a receipts are PR/scope-bound, but not request-ID-bound.
        # Therefore ANY duplicate pending handoff for the same signed scope
        # blocks all consumption rather than picking the wrong request.
        _deny("AMBIGUOUS_SCOPE")
    if _count_consumed_id(conn, fingerprint) != 0:
        _deny("APPROVAL_REPLAY")
    audit = {
        "schema": AUDIT_SCHEMA,
        "decision": AUDIT_DECISION,
        "approval_id_fingerprint": fingerprint,
        "proposal_sha256": scope["proposal_sha256"],
        "request_id_digest": hashlib.sha256(request_id.encode("ascii")).hexdigest(),
        "checked_at": trusted_now,
        "code_execution": "NONE",
        "provider_dispatch": "NONE",
        "hardware_action": "NONE",
        "production_deployment": "NONE",
        "waiting_for": [
            "SIGNED_OWNER_EXECUTION_AUTHORITY",
            "VERIFIED_PROVIDER_ADAPTER",
            "HARD_TOKEN_AND_COST_BUDGET",
            "ISOLATED_SANDBOX",
            "EXACT_HEAD_DELIVERY_AND_CI",
        ],
    }
    out = json.dumps(record | {"approval": audit}, sort_keys=True,
                     ensure_ascii=True, separators=(",", ":"))
    if len(out.encode("utf-8")) > MAX_RESULT_BYTES:
        _deny("APPROVAL_AUDIT_TOO_LARGE")
    cur = conn.execute(
        """UPDATE jobs SET result=?
           WHERE id=? AND source_ref=? AND kind=? AND origin='jocontrol'
             AND status='paused' AND attempts=0 AND result=?""",
        (out, row["id"], row["source_ref"], jocontrol_handoff.KIND,
         row["result"]),
    )
    if cur.rowcount != 1:
        _deny("OWNER_CAS_CONFLICT")
    return {
        "schema": AUDIT_SCHEMA,
        "job_id": row["id"],
        "request_id": request_id,
        "proposal_sha256": scope["proposal_sha256"],
        "approval_id_fingerprint": fingerprint,
        "decision": AUDIT_DECISION,
        "code_execution": "NONE",
        "provider_dispatch": "NONE",
        "hardware_action": "NONE",
        "production_deployment": "NONE",
    }
