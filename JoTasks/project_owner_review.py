"""Existing owner-side registration of a project review, never a dispatch.

The authenticated sole JoTasks owner supplies its existing SQLite connection
and fresh independent review inputs. No database path, schema, second queue,
GitHub/provider action, execution or approval is created by this module.
"""
import json
import sqlite3

from JoControl.software_change_contract import ContractRejected
from . import project_work_binding as b
from .project_scope_review import require,canonical,sha,hex40,integer

KIND="manual_work_handoff_v1"
REVIEW_V1="jocontrol-project-owner-review-v1"
REVIEW_V2="jocontrol-project-owner-review-v2"
MAX_OWNER_REVIEW_BYTES=65536
REVIEW_FIELDS={"schema","project_binding","initial_evidence","initial_evidence_sha256",
               "confirmed_scope_sha256","decision","execution_authorized","retry_authorized","provider_dispatch"}
_DECISION="REGISTERED_PAUSED_NO_AUTHORITY"
_BINDING_EXTRAS={"scope_sha256","decision","owner_registration",
                 "execution_authorized","retry_authorized","provider_dispatch"}


def _parse(raw):
    require(type(raw) is str and 0<len(raw)<=MAX_OWNER_REVIEW_BYTES,"PROJECT_RECORD_INVALID")
    try:
        record=json.loads(raw)
        require(canonical(record).decode("ascii")==raw,"PROJECT_RECORD_INVALID")
        return record
    except (ValueError,TypeError,RecursionError,OverflowError):
        raise ContractRejected("PROJECT_RECORD_INVALID") from None


def basic_record(record,*,allow_legacy_occupancy=False):
    """Check local structural custody, not fresh scope evidence or authority.

    Older V1 records can occupy their identity for collision checks only.
    They never become a V2 summary, audit or execution grant.
    """
    try:
        require(type(record) is dict,"PROJECT_RECORD_INVALID")
        if record.get("schema")==REVIEW_V1:
            require(allow_legacy_occupancy is True
                    and set(record)==REVIEW_FIELDS-{"initial_evidence","initial_evidence_sha256"}
                    and len(canonical(record))<=16384,"PROJECT_RECORD_INVALID")
        else:
            require(set(record)-{"local_scope_audit"}==REVIEW_FIELDS
                    and record.get("schema")==REVIEW_V2
                    and type(record.get("initial_evidence")) is dict
                    and sha(record["initial_evidence"])==record["initial_evidence_sha256"],
                    "PROJECT_RECORD_INVALID")
        require(record.get("decision")==_DECISION and record.get("execution_authorized") is False
                and record.get("retry_authorized") is False and record.get("provider_dispatch")=="NONE",
                "PROJECT_RECORD_INVALID")
        value=record["project_binding"]
        require(type(value) is dict and value.get("schema")==b.SCHEMA
                and value.get("decision")=="PROJECT_BINDING_REVIEWED_NO_AUTHORITY"
                and value.get("owner_registration")=="NOT_SUPPORTED_FOR_PROJECT"
                and value.get("execution_authorized") is False and value.get("retry_authorized") is False
                and value.get("provider_dispatch")=="NONE" and integer(value.get("work_pr"),1,9999999)
                and isinstance(value.get("work_branch"),str)
                and hex40(value.get("expected_head_sha")) and hex40(value.get("expected_tree_sha"))
                and value.get("scope_sha256")==record["confirmed_scope_sha256"]==
                    sha({k:v for k,v in value.items() if k not in _BINDING_EXTRAS}),
                "PROJECT_RECORD_INVALID")
        identity=b.request_identity(value["repository_id"],value["issue"])
        require(value["source_ref"]==identity["source_ref"] and value["request_id"]==identity["request_id"],
                "PROJECT_RECORD_INVALID")
        if "local_scope_audit" in record:
            from .project_scope_audit import validate_audit
            require(record["local_scope_audit"] is not None,"PROJECT_SCOPE_AUDIT_INVALID")
            validate_audit(record,value)
        return value
    except ContractRejected:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError,OverflowError) as exc:
        raise ContractRejected("PROJECT_RECORD_INVALID") from exc


def original_review(record,*,pins):
    """Reconstruct exactly the original confirmed review from private evidence."""
    stored=basic_record(record)
    try:
        evidence=record["initial_evidence"]
        require(set(evidence)=={"proposal","project_evidence","issue","pull","work_commit","work_files_complete"},
                "PROJECT_INITIAL_EVIDENCE_CHANGED")
        restored=b.review_binding(pins=pins,**evidence)
        require(canonical(restored)==canonical(stored),"PROJECT_INITIAL_BINDING_CHANGED")
        projected=b.initial_evidence(pins=pins,**evidence)
        require(canonical(projected)==canonical(evidence),"PROJECT_INITIAL_EVIDENCE_CHANGED")
        return restored
    except ContractRejected:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError,OverflowError) as exc:
        raise ContractRejected("PROJECT_INITIAL_EVIDENCE_INVALID") from exc


def register_review(conn,proposal,*,pins,project_evidence,issue,pull,work_commit,
                    work_files_complete,confirmed_scope,at):
    """Begin the existing owner transaction and register only a paused draft.

    The caller must commit before exposing a persisted receipt. On error
    this helper rolls back its own transaction. No execution authorization.
    """
    require(isinstance(conn,sqlite3.Connection) and not conn.in_transaction,
            "OWNER_TRANSACTION_REQUIRED")
    args=dict(pins=pins,project_evidence=project_evidence,issue=issue,pull=pull,
              work_commit=work_commit,work_files_complete=work_files_complete)
    value=b.review_binding(proposal,**args)
    require(type(confirmed_scope) is str and confirmed_scope==value["scope_sha256"],
            "PROJECT_SCOPE_ACK_MISMATCH")
    require(type(at) is str and 0<len(at)<=64 and at.isprintable(),"OWNER_TIME_INVALID")
    evidence=b.initial_evidence(proposal,**args)
    record={"schema":REVIEW_V2,"project_binding":value,"initial_evidence":evidence,
            "initial_evidence_sha256":sha(evidence),"confirmed_scope_sha256":confirmed_scope,
            "decision":_DECISION,"execution_authorized":False,"retry_authorized":False,"provider_dispatch":"NONE"}
    original_review(record,pins=pins)
    encoded=canonical(record).decode("ascii")
    require(len(encoded)<=MAX_OWNER_REVIEW_BYTES,"PROJECT_RECORD_TOO_LARGE")
    ref=value["source_ref"]
    title=value["repository"].split("/")[-1]+" – Prüfauftrag #"+str(value["issue"])

    conn.execute("BEGIN IMMEDIATE")
    try:
        row=conn.execute("""SELECT id,kind,title,status,origin,attempts,result
                            FROM jobs WHERE source_ref=?""",(ref,)).fetchone()
        if row is not None:
            job_id,kind,old_title,status,origin,attempts,result=row
            require(integer(job_id) and kind==KIND and old_title==title and status=="paused"
                    and origin=="jocontrol" and type(attempts) is int and attempts==0,
                    "PROJECT_REQUEST_ALREADY_BOUND")
            # A local scope-only audit may have been appended since the
            # initial registration. Revalidate it, retain it byte-for-byte,
            # and compare the original registration independently.
            existing=_parse(result)
            require(canonical(original_review(existing,pins=pins))==canonical(value),
                    "PROJECT_REQUEST_ALREADY_BOUND")
            existing_audit=existing.get("local_scope_audit")
            if existing_audit is not None:
                require(existing_audit["draft"]["job_id"]==job_id,"PROJECT_SCOPE_AUDIT_INVALID")
            initial={k:v for k,v in existing.items() if k!="local_scope_audit"}
            require(canonical(initial).decode("ascii")==encoded,"PROJECT_REQUEST_ALREADY_BOUND")
        else:
            # The stored namespace is occupied regardless of lifecycle.
            # Other reviewed revisions remain valid occupancy; do not
            # reinterpret all historical records against today's new pins.
            for other_ref,other_kind,other_origin,raw in conn.execute(
                    "SELECT source_ref,kind,origin,result FROM jobs WHERE source_ref LIKE 'manual-work-v2:%'"):
                other=basic_record(_parse(raw),allow_legacy_occupancy=True)
                require(other["source_ref"]==other_ref and other_kind==KIND and other_origin=="jocontrol",
                        "PROJECT_OWNER_RECORD_UNVERIFIED")
                require(other["repository_id"]!=value["repository_id"]
                        or (other["work_pr"]!=value["work_pr"] and other["work_branch"]!=value["work_branch"]),
                        "PROJECT_WORK_PR_ALREADY_BOUND")
            cur=conn.execute("""INSERT INTO jobs(kind,title,status,origin,source_ref,created,result)
               VALUES(?,?,'paused','jocontrol',?,?,?)""",(KIND,title,ref,at,encoded))
            job_id=cur.lastrowid
            verified=conn.execute("""SELECT kind,status,origin,attempts,result FROM jobs
                                     WHERE id=? AND source_ref=?""",(job_id,ref)).fetchone()
            require(integer(job_id) and verified is not None and tuple(verified)==
                    (KIND,"paused","jocontrol",0,encoded),"PROJECT_OWNER_READBACK_MISMATCH")
        return {"job_id":job_id,"request_id":value["request_id"],"decision":_DECISION,
                "execution_authorized":False,"transaction_pending":True}
    except BaseException:
        conn.rollback()
        raise


def stored_review_summary(raw,source_ref,*,status,attempts,origin,job_id,pins):
    """Display only an exact locally stored paused V2 review, never a grant."""
    try:
        require(status=="paused" and type(attempts) is int and attempts==0 and origin=="jocontrol"
                and integer(job_id),"PROJECT_RECORD_INVALID")
        record=_parse(raw)
        value=original_review(record,pins=pins)
        require(value["source_ref"]==source_ref,"PROJECT_RECORD_INVALID")
        audit=record.get("local_scope_audit")
        if audit is not None:
            require(audit["draft"]["job_id"]==job_id,"PROJECT_SCOPE_AUDIT_INVALID")
        return {"repository":value["repository"],"issue":value["issue"],"work_pr":value["work_pr"],
                "test_file":value["allowed_test_file"],"decision":_DECISION,
                "scope_audit":"recorded" if audit is not None else "available"}
    except (ValueError,KeyError,TypeError,AttributeError,RecursionError,OverflowError):
        return None
