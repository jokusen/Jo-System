"""Non-authorizing SQLite transaction candidate for prelaunch review.

Only the disposable fixture schema is supported. No connection is opened,
no schema is installed, and no receipt, approval, launch or signal is issued.
A future owner integration must provide independent trusted observations and
reviewed schema/transaction custody; this module is not that integration.
"""
from dataclasses import asdict
import json
import sqlite3

import project_prelaunch_contract as contract
import project_prelaunch_decision as decision

# Proposed storage shape exercised only in isolated databases. The installed
# owner schema is deliberately not changed by this candidate.
FIXTURE_SCHEMA = """
CREATE TABLE prelaunch_review_fixture (
    job INTEGER PRIMARY KEY,
    request TEXT UNIQUE NOT NULL,
    unit TEXT UNIQUE NOT NULL,
    intent TEXT NOT NULL,
    phase TEXT NOT NULL CHECK(phase IN ('RESERVED','OBSERVED','CLEANUP_PENDING')),
    observation TEXT,
    outcome TEXT,
    decision_id TEXT UNIQUE,
    decision_digest TEXT,
    challenge_digest TEXT UNIQUE,
    CHECK(challenge_digest IS NULL OR length(challenge_digest)=64),
    CHECK((decision_id IS NULL AND decision_digest IS NULL)
       OR (decision_id IS NOT NULL AND decision_digest IS NOT NULL
           AND phase='CLEANUP_PENDING' AND outcome='MATCH_PROTECTED_REVIEW_ONLY')),
    CHECK((phase='RESERVED' AND observation IS NULL AND outcome IS NULL)
       OR (phase='OBSERVED' AND observation IS NOT NULL AND outcome IS NULL)
       OR (phase='CLEANUP_PENDING' AND outcome IS NOT NULL))
)
"""
CANCEL_REASONS = frozenset({"REVOKED", "TIMED_OUT", "PROCESS_EXIT",
                            "CANCELLED", "HANDOFF_UNCERTAIN"})


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _transaction(conn):
    _require(type(conn) is sqlite3.Connection and conn.in_transaction,
             "CALLER_TRANSACTION_REQUIRED")


def _encode(record):
    return json.dumps(asdict(record), sort_keys=True, separators=(",", ":"),
                      allow_nan=False)


def _binding(intent):
    _require(type(intent) is contract.Intent and intent.valid(), "INTENT_INVALID")
    return _encode(intent)


def _row(conn, intent):
    _transaction(conn)
    binding = _binding(intent)
    row = conn.execute(
        """SELECT request,unit,intent,phase,observation,outcome
           FROM prelaunch_review_fixture WHERE job=?""", (intent.job,)).fetchone()
    _require(row is not None and tuple(row[:3]) == (intent.request,intent.unit,binding),
             "INTENT_MISMATCH")
    return tuple(row)


def _retire(conn, intent, phase, reason):
    changed = conn.execute(
        """UPDATE prelaunch_review_fixture SET phase='CLEANUP_PENDING',outcome=?
           WHERE job=? AND intent=? AND phase=?""",
        (reason,intent.job,_binding(intent),phase)).rowcount
    _require(changed == 1, "TRANSITION_CONFLICT")
    return {"phase":"CLEANUP_PENDING","result":reason,
            "authorizes_execution":False,"receipt_created":False}


def reserve(conn, intent):
    """Record a fixture intent once. Duplicate job/request/unit never reopens."""
    _transaction(conn)
    binding = _binding(intent)
    conn.execute(
        """INSERT INTO prelaunch_review_fixture(job,request,unit,intent,phase)
           VALUES(?,?,?,?,'RESERVED')""",
        (intent.job,intent.request,intent.unit,binding))
    return {"phase":"RESERVED","authorizes_execution":False,"receipt_created":False}


def observe(conn, intent, measured, *, now, boot_now, boot, revoked):
    """Persist the exact first synthetic sample, or retire the intent."""
    row = _row(conn,intent)
    _require(row[3] == "RESERVED", "INTENT_NOT_RESERVED")
    result = contract.review(intent,measured,measured,now=now,boot_now=boot_now,
                             boot=boot,consumed=False,revoked=revoked)
    if result["result"] != "MATCH_REVIEW_ONLY":
        return _retire(conn,intent,"RESERVED",result["result"])
    changed = conn.execute(
        """UPDATE prelaunch_review_fixture SET phase='OBSERVED',observation=?
           WHERE job=? AND intent=? AND phase='RESERVED'""",
        (_encode(measured),intent.job,_binding(intent))).rowcount
    _require(changed == 1, "TRANSITION_CONFLICT")
    return {"phase":"OBSERVED","authorizes_execution":False,"receipt_created":False}


def _decode(raw):
    _require(type(raw) is str and 0 < len(raw) <= 8192, "OBSERVATION_STORAGE")
    try:
        data = json.loads(raw)
        intent = contract.Intent(**data.pop("intent"))
        process = data.pop("process")
        process["namespaces"] = tuple(process["namespaces"])
        sample = contract.Observation(intent,contract.Process(**process),**data)
        # Reject duplicate keys, alternate types/encodings and unrecognised fields.
        _require(_encode(sample) == raw, "OBSERVATION_STORAGE")
        return sample
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):
        raise ValueError("OBSERVATION_STORAGE") from None


def retire_review(conn, intent, current, *, now, boot_now, boot, revoked):
    """Compare against the persisted first sample, then retire even on a match.

    A match is deliberately not a receipt or a handoff. No external operation
    may be driven by this fixture result. Caller owns commit/rollback.
    """
    row = _row(conn,intent)
    _require(row[3] == "OBSERVED", "INTENT_NOT_OBSERVED")
    try:
        measured = _decode(row[4])
    except ValueError:
        return _retire(conn,intent,"OBSERVED","OBSERVATION_STORAGE_INVALID")
    result = contract.review(intent,measured,current,now=now,boot_now=boot_now,
                             boot=boot,consumed=False,revoked=revoked)
    return _retire(conn,intent,"OBSERVED",result["result"])


def cancel(conn, intent, reason):
    _require(type(reason) is str and reason in CANCEL_REASONS, "CANCEL_REASON")
    row = _row(conn,intent)
    _require(row[3] in ("RESERVED","OBSERVED"), "INTENT_ALREADY_RETIRED")
    return _retire(conn,intent,row[3],reason)


def recover(conn):
    """Retire all unfinished fixture intents without replay.

    Preserve the binding and recorded observation for later independent
    cleanup. Even a retired matching review remains CLEANUP_PENDING:
    this module cannot establish real process/unit absence.
    """
    _transaction(conn)
    return conn.execute(
        """UPDATE prelaunch_review_fixture SET phase='CLEANUP_PENDING',
                  outcome='RECOVERY_NO_REPLAY'
           WHERE phase IN ('RESERVED','OBSERVED')""").rowcount


def retire_protected_fixture(conn,intent,current,*,run,uid,now,boot_now,boot,revoked):
    """Retire exactly once under the same caller-owned SQLite transaction.

    Private fixture path only. The caller must commit before interpreting
    the review result. No production authorization or external action.
    """
    row=_row(conn,intent)
    _require(row[3]=="OBSERVED","INTENT_NOT_OBSERVED")
    try:
        measured=_decode(row[4])
        decision_id,digest=decision._read_fixture(run,uid,intent,measured,current,
                now=now,boot_now=boot_now,boot=boot,revoked=revoked)
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        return _retire(conn,intent,"OBSERVED","PROTECTED_DECISION_DENIED")
    if conn.execute("SELECT 1 FROM prelaunch_review_fixture WHERE decision_id=?",
                    (decision_id,)).fetchone() is not None:
        return _retire(conn,intent,"OBSERVED","PROTECTED_DECISION_REUSED")
    changed=conn.execute("""UPDATE prelaunch_review_fixture
        SET phase='CLEANUP_PENDING',outcome='MATCH_PROTECTED_REVIEW_ONLY',
            decision_id=?,decision_digest=?
        WHERE job=? AND intent=? AND phase='OBSERVED' AND decision_id IS NULL""",
        (decision_id,digest,intent.job,_binding(intent))).rowcount
    _require(changed==1,"TRANSITION_CONFLICT")
    return {"phase":"CLEANUP_PENDING","result":"MATCH_PROTECTED_REVIEW_ONLY",
            "authorizes_execution":False,"receipt_created":False}


def register_signed_fixture(conn,intent,challenge):
    """Bind exactly one challenge to an observed fixture, before signing.

    Caller must commit registration before publishing the challenge.
    Recovery never reconstructs an in-memory challenge.
    """
    import project_signed_review as signed
    row=_row(conn,intent)
    _require(row[3]=="OBSERVED","INTENT_NOT_OBSERVED")
    _require(type(challenge) is signed.FixtureChallenge,"REVIEW_CHALLENGE")
    measured=_decode(row[4])
    _require(challenge._intent==intent and challenge._measured==measured,
             "REVIEW_CHALLENGE_BINDING")
    changed=conn.execute("""UPDATE prelaunch_review_fixture SET challenge_digest=?
        WHERE job=? AND intent=? AND phase='OBSERVED' AND challenge_digest IS NULL""",
        (signed.digest(challenge.challenge),intent.job,_binding(intent))).rowcount
    _require(changed==1,"CHALLENGE_ALREADY_REGISTERED")
    return {"phase":"OBSERVED","authorizes_execution":False,"receipt_created":False}


def retire_signed_fixture(conn,intent,current,*,challenge,raw,now,boot_now,boot,revoked):
    """Signed review fixture: atomic retirement, never a dispatch decision."""
    import project_signed_review as signed
    row=_row(conn,intent)
    _require(row[3]=="OBSERVED","INTENT_NOT_OBSERVED")
    try:
        _require(type(challenge) is signed.FixtureChallenge,"REVIEW_CHALLENGE")
        binding=conn.execute("SELECT challenge_digest FROM prelaunch_review_fixture WHERE job=?",(intent.job,)).fetchone()
        _require(binding is not None and binding[0]==signed.digest(challenge.challenge),
                 "CHALLENGE_NOT_REGISTERED")
        measured=_decode(row[4])
        decision_id,digest=challenge.consume(raw,intent,measured,current,
                now=now,boot_now=boot_now,boot=boot,revoked=revoked)
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        return _retire(conn,intent,"OBSERVED","SIGNED_REVIEW_DENIED")
    if conn.execute("SELECT 1 FROM prelaunch_review_fixture WHERE decision_id=?",
                    (decision_id,)).fetchone() is not None:
        return _retire(conn,intent,"OBSERVED","PROTECTED_DECISION_REUSED")
    changed=conn.execute("""UPDATE prelaunch_review_fixture
        SET phase='CLEANUP_PENDING',outcome='MATCH_PROTECTED_REVIEW_ONLY',
            decision_id=?,decision_digest=?
        WHERE job=? AND intent=? AND phase='OBSERVED' AND decision_id IS NULL""",
        (decision_id,digest,intent.job,_binding(intent))).rowcount
    _require(changed==1,"TRANSITION_CONFLICT")
    return {"phase":"CLEANUP_PENDING","result":"MATCH_PROTECTED_REVIEW_ONLY",
            "authorizes_execution":False,"receipt_created":False}
