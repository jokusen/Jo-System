"""B1a: side-effect-free verification of externally issued local approval receipts.

No approval issuance, key storage, persistence, replay consumption, worker hook,
GitHub, shell or production action. A valid MAC is NOT an execution permit.
"""
import hashlib
import hmac
import json
import re

from software_change_contract import validate_proposal, ContractRejected

SCHEMA = "jocontrol-local-approval-receipt-v1"
ACTION = "prepare-isolated-development-only"
REQUIRED = frozenset({"schema", "approval_id", "operator_id", "proposal_sha256",
                      "repository", "base_sha", "issued_at", "expires_at",
                      "action", "mac_sha256"})
SIGNED_FIELDS = REQUIRED - {"mac_sha256"}
HEX32 = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
HEX64 = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
MAX_RECEIPT_BYTES = 1200
MAX_LIFETIME_SECONDS = 600


class ApprovalRejected(ValueError):
    """Reject without echoing untrusted values, receipt or secret."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _reject(code):
    raise ApprovalRejected(code)


def verify_approval_receipt(proposal, receipt, *, expected_base_sha,
                            trusted_operator_id, trusted_now, trusted_key):
    """Validate receipt and return only a *blocked* audit observation.

    trusted_* MUST come from an independent, authenticated local host context;
    none may be copied from a GitHub issue, model response or receipt itself.
    No caller is allowed to execute a plan based on this return value.
    A future trusted single-writer must atomically consume/revoke receipt IDs
    before it may advance a separate B2 workflow (NOT IMPLEMENTED HERE).
    """
    if (type(trusted_operator_id) is not str or trusted_operator_id != "jo-operator-local-operator"
            or type(trusted_now) is not int or trusted_now <= 0
            or type(trusted_key) is not bytes or len(trusted_key) < 32):
        _reject("TRUST_CONTEXT_INVALID")
    try:
        plan = validate_proposal(proposal, expected_base_sha=expected_base_sha)
    except (ContractRejected, TypeError, ValueError, OverflowError):
        _reject("PROPOSAL_INVALID")
    if type(receipt) is not dict or set(receipt) != REQUIRED:
        _reject("RECEIPT_SCHEMA_INVALID")
    if receipt["schema"] != SCHEMA or receipt["action"] != ACTION:
        _reject("RECEIPT_SCOPE_INVALID")
    if (type(receipt["approval_id"]) is not str
            or not HEX32.fullmatch(receipt["approval_id"])):
        _reject("RECEIPT_ID_INVALID")
    if (type(receipt["operator_id"]) is not str
            or receipt["operator_id"] != trusted_operator_id):
        _reject("OPERATOR_MISMATCH")
    if (type(receipt["proposal_sha256"]) is not str
            or receipt["proposal_sha256"] != plan["proposal_sha256"]):
        _reject("PROPOSAL_MISMATCH")
    if (type(receipt["repository"]) is not str
            or receipt["repository"] != plan["repository"]
            or type(receipt["base_sha"]) is not str
            or receipt["base_sha"] != plan["expected_base_sha"]):
        _reject("RECEIPT_SCOPE_INVALID")
    issued, expires = receipt["issued_at"], receipt["expires_at"]
    if (type(issued) is not int or type(expires) is not int or issued <= 0
            or expires <= issued or expires - issued > MAX_LIFETIME_SECONDS):
        _reject("RECEIPT_TIME_INVALID")
    if trusted_now < issued or trusted_now >= expires:
        _reject("RECEIPT_EXPIRED_OR_FUTURE")
    mac = receipt["mac_sha256"]
    if type(mac) is not str or not HEX64.fullmatch(mac):
        _reject("MAC_INVALID")
    try:
        signed = json.dumps({k: receipt[k] for k in SIGNED_FIELDS},
                            sort_keys=True, ensure_ascii=True,
                            separators=(",", ":"), allow_nan=False).encode("ascii")
    except (TypeError, ValueError, OverflowError):
        _reject("RECEIPT_SCHEMA_INVALID")
    if len(signed) + len(mac) + 25 > MAX_RECEIPT_BYTES:
        _reject("RECEIPT_TOO_LARGE")
    expected_mac = hmac.new(trusted_key, signed, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, expected_mac):
        _reject("MAC_MISMATCH")
    return {
        "schema": SCHEMA,
        "proposal_sha256": plan["proposal_sha256"],
        "expected_base_sha": plan["expected_base_sha"],
        "approval_id_fingerprint": hashlib.sha256(receipt["approval_id"].encode("ascii")).hexdigest(),
        "decision": "BLOCKED_PENDING_TRUSTED_ATOMIC_CONSUMPTION",
        "allowed_next_state": "waiting_for_local_approval_integration",
        "code_execution": "NONE",
        "production_deployment": "NONE",
        "hardware_action": "NONE",
    }

# Separate signing domain: a B1 documentation/test approval cannot authorize
# even the recording of a correction consent. No execution grant is issued.
CORRECTION_SCHEMA = "jocontrol-correction-consent-v1"
CORRECTION_ACTION = "record-correction-consent-only"
CORRECTION_FIELDS = frozenset({"schema","action","approval_id","operator_id",
    "draft_sha256","job_id","request_id","base_sha","max_attempts",
    "issued_at","expires_at","mac_sha256"})


def verify_correction_receipt(draft, receipt, *, expected_base_sha,
                              trusted_operator_id, trusted_now, trusted_key):
    """Reuse the local B1 signing rules in a distinct non-executing domain.

    The owner must recompute the draft from its own persisted evidence;
    trusted parent/time/key/operator must be independently obtained locally.
    No issuance, renewal, provider authority or execution follows from this.
    """
    if (trusted_operator_id != "jo-operator-local-operator"
            or type(trusted_now) is not int or trusted_now <= 0
            or type(trusted_key) is not bytes or len(trusted_key) < 32):
        _reject("TRUST_CONTEXT_INVALID")
    if (type(draft) is not dict or draft.get("schema") != "jotasks-correction-draft-v1"
            or draft.get("decision") != "BLOCKED_OPERATOR_APPROVAL_REQUIRED"
            or draft.get("execution_authorized") is not False
            or draft.get("retry_authorized") is not False
            or type(draft.get("repair_iterations_authorized")) is not int
            or draft["repair_iterations_authorized"] != 0
            or draft.get("hardware_action") != "NONE"
            or draft.get("allowed_files") != ["intervals.py"]
            or type(expected_base_sha) is not str
            or not re.fullmatch(r"[a-f0-9]{40}", expected_base_sha)
            or draft.get("parent_sha") != expected_base_sha
            or type(draft.get("job_id")) is not int or draft["job_id"] < 1
            or type(draft.get("request_id")) is not str or not HEX32.fullmatch(draft["request_id"])
            or type(draft.get("draft_sha256")) is not str or not HEX64.fullmatch(draft["draft_sha256"])):
        _reject("CORRECTION_DRAFT_INVALID")
    try:
        canonical=json.dumps({k:v for k,v in draft.items() if k!="draft_sha256"},
            sort_keys=True,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode("ascii")
    except (ValueError,TypeError,OverflowError,RecursionError):
        _reject("CORRECTION_DRAFT_INVALID")
    if len(canonical)>4096 or hashlib.sha256(canonical).hexdigest()!=draft["draft_sha256"]:
        _reject("CORRECTION_DRAFT_INVALID")
    if type(receipt) is not dict or set(receipt)!=CORRECTION_FIELDS:
        _reject("RECEIPT_SCHEMA_INVALID")
    if (receipt["schema"]!=CORRECTION_SCHEMA or receipt["action"]!=CORRECTION_ACTION
            or receipt["operator_id"]!=trusted_operator_id
            or type(receipt["approval_id"]) is not str or not HEX32.fullmatch(receipt["approval_id"])
            or type(receipt["job_id"]) is not int or receipt["job_id"]!=draft["job_id"]
            or receipt["request_id"]!=draft["request_id"]
            or receipt["draft_sha256"]!=draft["draft_sha256"]
            or receipt["base_sha"]!=expected_base_sha
            or type(receipt["max_attempts"]) is not int or receipt["max_attempts"]!=1):
        _reject("RECEIPT_SCOPE_INVALID")
    issued,expires=receipt["issued_at"],receipt["expires_at"]
    if (type(issued) is not int or type(expires) is not int or issued<=0
            or not 1<=expires-issued<=MAX_LIFETIME_SECONDS
            or not issued<=trusted_now<expires):
        _reject("RECEIPT_EXPIRED_OR_INVALID")
    mac=receipt["mac_sha256"]
    if type(mac) is not str or not HEX64.fullmatch(mac):
        _reject("MAC_INVALID")
    try:
        signed=json.dumps({k:receipt[k] for k in CORRECTION_FIELDS-{"mac_sha256"}},
            sort_keys=True,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode("ascii")
    except (ValueError,TypeError,OverflowError,RecursionError):
        _reject("RECEIPT_SCHEMA_INVALID")
    if len(signed)+len(mac)+25>MAX_RECEIPT_BYTES or not hmac.compare_digest(
            mac,hmac.new(trusted_key,signed,hashlib.sha256).hexdigest()):
        _reject("MAC_MISMATCH")
    return {"draft_sha256":draft["draft_sha256"],
            "approval_id_fingerprint":hashlib.sha256(receipt["approval_id"].encode("ascii")).hexdigest(),
            "checked_at":trusted_now,"expires_at":expires,"requested_max_attempts":1,
            "decision":"CONSENT_RECORDED_EXECUTION_BLOCKED",
            "execution_authorized":False,"repair_iterations_authorized":0}
