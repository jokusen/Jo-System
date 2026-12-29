"""Existing local project scope audit, never an execution grant.

Authenticated owner supplies its existing connection, fresh independent
binding, operator identity and private HMAC key. No credentials are loaded,
no session login, no grant or code/provider execution is performed here.
"""
import hashlib
import hmac
import re
import secrets
import sqlite3

from . import project_owner_review as owner
from .project_scope_review import require,canonical,sha,integer

SCHEMA="jocontrol-project-scope-audit-v1"
ACTION="record-project-scope-only"
DECISION="LOCAL_SCOPE_RECORDED_AWAITING_EXECUTION_GATES"
HEX64=re.compile(r"[a-f0-9]{64}\Z",re.ASCII)
_DRAFT_FIELDS={"job_id","request_id","scope_sha256","record_sha256","repository",
               "repository_id","work_pr","head","base","test_file"}


def _same(left,right):
    try:
        return canonical(left)==canonical(right)
    except (TypeError,ValueError,RecursionError,OverflowError):
        return False


def row_inputs(conn,job_id,*,pins):
    require(integer(job_id),"PROJECT_JOB_INVALID")
    row=conn.execute("""SELECT kind,origin,status,attempts,source_ref,result
                       FROM jobs WHERE id=?""",(job_id,)).fetchone()
    require(row is not None,"PROJECT_OWNER_RECORD_UNVERIFIED")
    row=tuple(row)
    kind,origin,status,attempts,ref,raw=row
    require(kind==owner.KIND and owner.stored_review_summary(
        raw,ref,status=status,attempts=attempts,origin=origin,job_id=job_id,pins=pins) is not None,
        "PROJECT_OWNER_RECORD_UNVERIFIED")
    record=owner._parse(raw)
    require("local_scope_audit" not in record,"PROJECT_SCOPE_ALREADY_RECORDED")
    return row,record,owner.original_review(record,pins=pins)


def verified_inputs(conn,job_id,read_review,*,pins):
    row,record,original=row_inputs(conn,job_id,pins=pins)
    current=read_review(original["issue"],original["work_pr"])
    require(_same(current,original),"PROJECT_SCOPE_CHANGED")
    require(row_inputs(conn,job_id,pins=pins)[0]==row,"PROJECT_OWNER_RECORD_CHANGED")
    return row,record,original


def draft(job_id,record,original):
    return {"job_id":job_id,"request_id":original["request_id"],
            "scope_sha256":original["scope_sha256"],"record_sha256":sha(record),
            "repository":original["repository"],"repository_id":original["repository_id"],
            "work_pr":original["work_pr"],"head":original["expected_head_sha"],
            "base":original["base_sha"],"test_file":original["allowed_test_file"]}


def _trust(key,now,operator):
    require(type(key) is bytes and len(key)==32 and integer(now)
            and type(operator) is str and 0<len(operator)<=128 and operator.isprintable(),
            "PROJECT_TRUST_INVALID")


def sign_receipt(expected,*,key,now,operator):
    """Existing authenticated caller signs only a local scope-audit receipt."""
    _trust(key,now,operator)
    require(type(expected) is dict and set(expected)==_DRAFT_FIELDS
            and len(canonical(expected))<=4096,"PROJECT_SCOPE_DRAFT_INVALID")
    receipt={"schema":SCHEMA,"action":ACTION,"operator":operator,
             "draft":expected,"approval_id":secrets.token_hex(16),
             "issued_at":now,"expires_at":now+120}
    return receipt|{"mac_sha256":hmac.new(key,canonical(receipt),hashlib.sha256).hexdigest()}


def consume(conn,job_id,*,expected_row,current_binding,receipt,key,now,operator,pins):
    """Stage an audit in the existing owner transaction, commit remains caller-owned."""
    _trust(key,now,operator)
    require(isinstance(conn,sqlite3.Connection) and not conn.in_transaction,
            "PROJECT_TRUST_INVALID")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row,record,original=row_inputs(conn,job_id,pins=pins)
        require(row==expected_row and _same(current_binding,original),
                "PROJECT_OWNER_RECORD_CHANGED")
        expected=draft(job_id,record,original)
        require(type(receipt) is dict and set(receipt)=={"schema","action","operator",
                "draft","approval_id","issued_at","expires_at","mac_sha256"}
                and receipt["schema"]==SCHEMA and receipt["action"]==ACTION
                and receipt["operator"]==operator and _same(receipt["draft"],expected)
                and type(receipt["approval_id"]) is str and re.fullmatch(r"[a-f0-9]{32}",receipt["approval_id"])
                and integer(receipt["issued_at"]) and integer(receipt["expires_at"])
                and 0<receipt["expires_at"]-receipt["issued_at"]<=120
                and receipt["issued_at"]<=now<receipt["expires_at"]
                and type(receipt["mac_sha256"]) is str and HEX64.fullmatch(receipt["mac_sha256"]),
                "PROJECT_SCOPE_RECEIPT_INVALID")
        mac=hmac.new(key,canonical({k:v for k,v in receipt.items() if k!="mac_sha256"}),hashlib.sha256).hexdigest()
        require(hmac.compare_digest(mac,receipt["mac_sha256"]),"PROJECT_SCOPE_RECEIPT_INVALID")
        fingerprint=hashlib.sha256(receipt["approval_id"].encode("ascii")).hexdigest()
        for other_id,other_ref,other_kind,other_origin,raw in conn.execute(
                "SELECT id,source_ref,kind,origin,result FROM jobs WHERE source_ref LIKE 'manual-work-v2:%'"):
            other=owner._parse(raw)
            other_binding=owner.basic_record(other,allow_legacy_occupancy=True)
            require(other_binding["source_ref"]==other_ref and other_kind==owner.KIND
                    and other_origin=="jocontrol","PROJECT_OWNER_RECORD_UNVERIFIED")
            previous=other.get("local_scope_audit")
            if previous is not None:
                require(previous["draft"]["job_id"]==other_id,"PROJECT_SCOPE_AUDIT_INVALID")
                require(previous["approval_id_fingerprint"]!=fingerprint,"PROJECT_SCOPE_RECEIPT_REPLAY")
        recorded={"schema":SCHEMA,"decision":DECISION,"draft":expected,
                  "approval_id_fingerprint":fingerprint,"checked_at":now,
                  "execution_authorized":False,"retry_authorized":False,"provider_dispatch":"NONE"}
        updated=record|{"local_scope_audit":recorded}
        owner.original_review(updated,pins=pins)
        raw=canonical(updated).decode("ascii")
        require(len(raw)<=owner.MAX_OWNER_REVIEW_BYTES,"PROJECT_RECORD_TOO_LARGE")
        cur=conn.execute("""UPDATE jobs SET result=? WHERE id=? AND kind=? AND origin=?
                    AND status=? AND attempts=? AND source_ref=? AND result=?""",(raw,job_id,*row))
        persisted=conn.execute("SELECT result FROM jobs WHERE id=?",(job_id,)).fetchone()
        require(cur.rowcount==1 and persisted is not None and persisted[0]==raw,"PROJECT_OWNER_RECORD_CHANGED")
        return {"job_id":job_id,"decision":DECISION,"execution_authorized":False,"transaction_pending":True}
    except BaseException:
        conn.rollback()
        raise


def validate_audit(record,original):
    """Structural check of a stored audit, not a credential or execution proof."""
    audit=record.get("local_scope_audit")
    if audit is None:
        return
    initial={k:v for k,v in record.items() if k!="local_scope_audit"}
    require(type(audit) is dict and set(audit)=={"schema","decision","draft","approval_id_fingerprint",
            "checked_at","execution_authorized","retry_authorized","provider_dispatch"}
            and audit["schema"]==SCHEMA and audit["decision"]==DECISION
            and type(audit["draft"]) is dict and integer(audit["draft"].get("job_id"))
            and canonical(audit["draft"])==canonical(draft(audit["draft"]["job_id"],initial,original))
            and type(audit["approval_id_fingerprint"]) is str and HEX64.fullmatch(audit["approval_id_fingerprint"])
            and integer(audit["checked_at"]) and audit["execution_authorized"] is False
            and audit["retry_authorized"] is False and audit["provider_dispatch"]=="NONE",
            "PROJECT_SCOPE_AUDIT_INVALID")
