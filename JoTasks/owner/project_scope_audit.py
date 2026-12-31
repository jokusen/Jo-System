"""Reauthenticated local project scope audit; never an execution grant."""
import hashlib
import hmac
import json
import re
import secrets
import sqlite3

import project_work_binding as b
import jocontrol_handoff as handoff

SCHEMA = "jocontrol-project-scope-audit-v1"
ACTION = "record-project-scope-only"
DECISION = "LOCAL_SCOPE_RECORDED_AWAITING_EXECUTION_GATES"
HEX64 = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)


def row_inputs(conn, job_id):
    b.require(type(job_id) is int and 0 < job_id < 10**18, "PROJECT_JOB_INVALID")
    row = conn.execute("""SELECT kind,origin,status,attempts,source_ref,result
                          FROM jobs WHERE id=?""", (job_id,)).fetchone()
    b.require(row is not None, "PROJECT_OWNER_RECORD_UNVERIFIED")
    row = tuple(row)
    kind, origin, status, attempts, ref, raw = row
    b.require(kind == handoff.KIND and b.stored_review_summary(
        raw, ref, status=status, attempts=attempts, origin=origin) is not None,
        "PROJECT_OWNER_RECORD_UNVERIFIED")
    record = json.loads(raw)
    b.require("local_scope_audit" not in record, "PROJECT_SCOPE_ALREADY_RECORDED")
    return row, record, b.original_review(record)


def verified_inputs(conn, job_id, read_review):
    row, record, original = row_inputs(conn, job_id)
    _, _, current = read_review(original["issue"], original["work_pr"])
    b.require(b.canonical(current) == b.canonical(original), "PROJECT_SCOPE_CHANGED")
    b.require(row_inputs(conn, job_id)[0] == row, "PROJECT_OWNER_RECORD_CHANGED")
    return row, record, original


def draft(job_id, record, original):
    return {"job_id":job_id, "request_id":original["request_id"],
            "scope_sha256":original["scope_sha256"], "record_sha256":b.sha(record),
            "repository":original["repository"], "repository_id":original["repository_id"],
            "work_pr":original["work_pr"], "head":original["expected_head_sha"],
            "base":original["base_sha"], "test_file":original["allowed_test_file"]}


def sign_receipt(expected, *, key, now):
    # Private host-only adapter calls this after actual session/password checks.
    b.require(type(key) is bytes and len(key)==32 and type(now) is int and now>0,
              "PROJECT_TRUST_INVALID")
    receipt = {"schema":SCHEMA,"action":ACTION,"operator":"jo-operator-local-operator",
               "draft":expected,"approval_id":secrets.token_hex(16),
               "issued_at":now,"expires_at":now+120}
    return receipt | {"mac_sha256":hmac.new(key,b.canonical(receipt),hashlib.sha256).hexdigest()}


def consume(conn, job_id, *, expected_row, current_binding, receipt, key, now):
    b.require(isinstance(conn,sqlite3.Connection) and not conn.in_transaction
              and type(key) is bytes and len(key)==32 and type(now) is int and now>0,
              "PROJECT_TRUST_INVALID")
    conn.execute("BEGIN IMMEDIATE")
    row, record, original = row_inputs(conn, job_id)
    b.require(row==expected_row and b.canonical(current_binding)==b.canonical(original),
              "PROJECT_OWNER_RECORD_CHANGED")
    expected = draft(job_id,record,original)
    b.require(type(receipt) is dict and set(receipt)=={"schema","action","operator",
              "draft","approval_id","issued_at","expires_at","mac_sha256"}
              and receipt["schema"]==SCHEMA and receipt["action"]==ACTION
              and receipt["operator"]=="jo-operator-local-operator"
              and b.canonical(receipt["draft"])==b.canonical(expected)
              and type(receipt["approval_id"]) is str
              and re.fullmatch(r"[a-f0-9]{32}",receipt["approval_id"])
              and type(receipt["issued_at"]) is int and type(receipt["expires_at"]) is int
              and 0<receipt["expires_at"]-receipt["issued_at"]<=120
              and receipt["issued_at"]<=now<receipt["expires_at"]
              and type(receipt["mac_sha256"]) is str and HEX64.fullmatch(receipt["mac_sha256"]),
              "PROJECT_SCOPE_RECEIPT_INVALID")
    mac=hmac.new(key,b.canonical({k:v for k,v in receipt.items() if k!="mac_sha256"}),hashlib.sha256).hexdigest()
    b.require(hmac.compare_digest(mac,receipt["mac_sha256"]),"PROJECT_SCOPE_RECEIPT_INVALID")
    fingerprint=hashlib.sha256(receipt["approval_id"].encode("ascii")).hexdigest()
    for (raw,) in conn.execute("SELECT result FROM jobs WHERE source_ref LIKE 'manual-work-v2:%'"):
        other=json.loads(raw)
        audit=other.get("local_scope_audit")
        if audit is not None:
            b.original_review(other)
            b.require(audit["approval_id_fingerprint"]!=fingerprint,"PROJECT_SCOPE_RECEIPT_REPLAY")
    audit={"schema":SCHEMA,"decision":DECISION,"draft":expected,
           "approval_id_fingerprint":fingerprint,"checked_at":now,
           "execution_authorized":False,"retry_authorized":False,"provider_dispatch":"NONE"}
    updated=record|{"local_scope_audit":audit}
    b.original_review(updated)
    raw=b.canonical(updated).decode("ascii")
    b.require(len(raw)<=b.MAX_OWNER_REVIEW_BYTES,"PROJECT_RECORD_TOO_LARGE")
    cur=conn.execute("""UPDATE jobs SET result=? WHERE id=? AND kind=? AND origin=?
                        AND status=? AND attempts=? AND source_ref=? AND result=?""",
                     (raw,job_id,*row))
    b.require(cur.rowcount==1 and conn.execute("SELECT result FROM jobs WHERE id=?",
              (job_id,)).fetchone()[0]==raw,"PROJECT_OWNER_RECORD_CHANGED")
    return {"job_id":job_id,"decision":DECISION,"execution_authorized":False}


def validate_audit(record, original):
    audit=record.get("local_scope_audit")
    if audit is None:
        return
    initial={k:v for k,v in record.items() if k!="local_scope_audit"}
    b.require(type(audit) is dict and set(audit)=={"schema","decision","draft",
              "approval_id_fingerprint","checked_at","execution_authorized","retry_authorized",
              "provider_dispatch"} and audit["schema"]==SCHEMA and audit["decision"]==DECISION
              and type(audit["draft"]) is dict and type(audit["draft"].get("job_id")) is int
              and 0<audit["draft"]["job_id"]<10**18
              and b.canonical(audit["draft"])==b.canonical(draft(audit["draft"]["job_id"],initial,original))
              and type(audit["approval_id_fingerprint"]) is str and HEX64.fullmatch(audit["approval_id_fingerprint"])
              and type(audit["checked_at"]) is int and audit["checked_at"]>0
              and audit["execution_authorized"] is False and audit["retry_authorized"] is False
              and audit["provider_dispatch"]=="NONE","PROJECT_SCOPE_AUDIT_INVALID")
