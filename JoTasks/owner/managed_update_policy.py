"""Bounded, signed managed-update policy contract (fixture only).

No production entry point, signer, privilege, install, or new owner.
The inputs model independently protected policy/evidence and clock samples.
A successful fixture claim is never a live installation authorization.
"""
import json
import re
import sqlite3

import project_signed_review as crypto

SCHEMA = "jotasks-managed-update-policy-fixture-v1"
DECISION = "jotasks-managed-update-decision-fixture-v1"
DOMAIN = b"JoTasks managed update decision fixture v1\0"
SCOPE = frozenset({"chatgpt_plan_responses.py", "chatgpt_plan_transport.py",
                   "tests/test_chatgpt_plan_responses.py", "tests/test_chatgpt_plan_transport.py"})
REPO = 990000000006
PR = 131
BASE = "f42325e22cc90b1a7c41dd4fff90d2d537195c94"
WORKFLOW = "addd4dda4cbe19d340214ce5fe41ec7dc513391094d5e6953752af53679e025e"
MAX_POLICY_SECONDS = 86400
MAX_DECISION_SECONDS = 120
MAX_CLAIMS = 8
MAX_RECORD = 4096
HEX = re.compile(r"[0-9a-f]{64}\Z")
HEAD = re.compile(r"[0-9a-f]{40}\Z")
BOOT = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
SIGNATURE = re.compile(r"[0-9a-f]{128}\Z")
POLICY_FIELDS = frozenset(("schema","policy_id","generation","boot","key_sha256",
    "repository_id","pr","base","workflow_sha256","scope","starts_at","expires_at",
    "starts_boot","expires_boot","max_claims","revoked"))
EVIDENCE_FIELDS = frozenset(("schema","repository_id","pr","base","previous_head",
    "target_head","package_content_sha256","tree_sha","changed_owner_files","ci",
    "install_authorized","root_private_claims_verified","hardware_action"))
CI_FIELDS = frozenset(("run_id","run_attempt","job_ids","workflow_sha256",
                       "tested_commit","tested_tree"))
DECISION_FIELDS = frozenset(("schema","policy_sha256","evidence_sha256","nonce",
    "issued_at","issued_boot","expires_at","expires_boot","signature"))
# Disposable test journal only. Never migrate or create this table in production.
FIXTURE_SCHEMA = """CREATE TABLE managed_update_policy_fixture (
    nonce TEXT PRIMARY KEY, policy_id TEXT NOT NULL, generation INTEGER NOT NULL,
    target_head TEXT NOT NULL UNIQUE, package_digest TEXT NOT NULL UNIQUE,
    decision_digest TEXT NOT NULL UNIQUE, policy_digest TEXT NOT NULL,
    phase TEXT NOT NULL CHECK(phase='RETIRED_REVIEW_ONLY')
)"""


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def integer(value, low=1, high=2**63-1):
    return type(value) is int and low <= value <= high


def match(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def canonical(raw, fields):
    need(type(raw) is bytes and 0 < len(raw) <= MAX_RECORD, "RECORD_SIZE")
    def unique(pairs):
        out = {}
        for k,v in pairs:
            need(k not in out, "DUPLICATE_FIELD")
            out[k] = v
        return out
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    need(type(value) is dict and set(value) == fields and raw == crypto.encode(value),
         "RECORD_FIELDS_OR_ENCODING")
    return value


def times(start, end, mono_start, mono_end, now, mono, limit):
    need(all(integer(n) for n in (start,end,mono_start,mono_end,now,mono)),
         "CLOCK_TYPE")
    need(0 < end-start == mono_end-mono_start <= limit
         and start <= now < end and mono_start <= mono < mono_end
         and abs((now-start)-(mono-mono_start)) <= 2, "CLOCK_OR_EXPIRY")


def paths(value):
    return (type(value) is list and 0 < len(value) <= len(SCOPE)
            and all(type(p) is str and p in SCOPE for p in value)
            and value == sorted(set(value)))


def validate_policy(raw, *, now, mono, boot):
    p = canonical(raw, POLICY_FIELDS)
    need(p["schema"] == SCHEMA and match(HEX,p["policy_id"])
         and integer(p["generation"]) and match(BOOT,boot) and p["boot"] == boot
         and match(HEX,p["key_sha256"]) and integer(p["repository_id"])
         and p["repository_id"] == REPO and integer(p["pr"]) and p["pr"] == PR
         and p["base"] == BASE and p["workflow_sha256"] == WORKFLOW
         and paths(p["scope"]) and integer(p["max_claims"],1,MAX_CLAIMS)
         and p["revoked"] is False, "POLICY_SCOPE_OR_REVOKED")
    times(p["starts_at"],p["expires_at"],p["starts_boot"],p["expires_boot"],
          now,mono,MAX_POLICY_SECONDS)
    return p


def validate_evidence(raw, policy, *, predecessor):
    e = canonical(raw,EVIDENCE_FIELDS)
    need(e["schema"] == "jotasks-managed-release-evidence-v1"
         and e["repository_id"] == policy["repository_id"] and e["pr"] == policy["pr"]
         and e["base"] == policy["base"] and match(HEAD,predecessor)
         and e["previous_head"] == predecessor and match(HEAD,e["target_head"])
         and e["target_head"] != predecessor and match(HEAD,e["tree_sha"])
         and match(HEX,e["package_content_sha256"]) and paths(e["changed_owner_files"])
         and set(e["changed_owner_files"]) <= set(policy["scope"])
         and e["install_authorized"] is False and e["root_private_claims_verified"] is False
         and e["hardware_action"] == "NONE", "EVIDENCE_SCOPE")
    c = e["ci"]
    need(type(c) is dict and set(c) == CI_FIELDS and integer(c["run_id"])
         and integer(c["run_attempt"]) and type(c["job_ids"]) is list
         and len(c["job_ids"]) == 2 and all(integer(j) for j in c["job_ids"])
         and c["job_ids"] == sorted(set(c["job_ids"]))
         and c["workflow_sha256"] == policy["workflow_sha256"]
         and match(HEAD,c["tested_commit"]) and c["tested_tree"] == e["tree_sha"],
         "EVIDENCE_CI")
    return e


def verify(policy_raw, evidence_raw, decision_raw, key, *, now, mono, boot, predecessor):
    p = validate_policy(policy_raw, now=now, mono=mono, boot=boot)
    e = validate_evidence(evidence_raw,p,predecessor=predecessor)
    d = canonical(decision_raw, DECISION_FIELDS)
    need(d["schema"] == DECISION and d["policy_sha256"] == crypto.digest(policy_raw)
         and d["evidence_sha256"] == crypto.digest(evidence_raw)
         and match(HEX,d["nonce"]) and match(SIGNATURE,d["signature"]),
         "DECISION_BINDING")
    times(d["issued_at"],d["expires_at"],d["issued_boot"],d["expires_boot"],
          now,mono,MAX_DECISION_SECONDS)
    need(p["starts_at"] <= d["issued_at"] < d["expires_at"] <= p["expires_at"]
         and p["starts_boot"] <= d["issued_boot"] < d["expires_boot"] <= p["expires_boot"],
         "DECISION_OUTSIDE_POLICY")
    crypto.validate_key(key,p["key_sha256"])
    signed = {k:v for k,v in d.items() if k != "signature"}
    crypto.verify_signature(key,DOMAIN+crypto.encode(signed),bytes.fromhex(d["signature"]))
    return p,e,d


def retire_fixture(conn, policy_raw, evidence_raw, decision_raw, key, *,
                   current, clock, boot, predecessor):
    """Retire a bounded decision in a disposable journal, never authorize.

    current() and clock() are trusted *fixture seams*, not IPC or worker facts.
    Current policy, predecessor, boot and both clocks must be reread after
    verification and under the write lock. Commit before returning a result.
    No production journal schema/entry point exists in this module.
    """
    need(not conn.in_transaction, "OUTER_TRANSACTION")
    now,mono = clock()
    started = crypto.clock_sample()
    p,e,d = verify(policy_raw,evidence_raw,decision_raw,key,now=now,mono=mono,
                   boot=boot,predecessor=predecessor)
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Count across generations of the same policy; a generation bump
        # cannot renew an exhausted budget in this fixture journal.
        n, latest = conn.execute(
            "SELECT count(*),max(generation) FROM managed_update_policy_fixture WHERE policy_id=?",
            (p["policy_id"],)).fetchone()
        need(latest is None or p["generation"] >= latest, "POLICY_GENERATION_REGRESSION")
        previous = conn.execute(
            "SELECT DISTINCT policy_digest FROM managed_update_policy_fixture WHERE policy_id=? AND generation=?",
            (p["policy_id"],p["generation"])).fetchall()
        need(not previous or previous == [(crypto.digest(policy_raw),)], "POLICY_GENERATION_DRIFT")
        need(n < p["max_claims"], "POLICY_BUDGET")
        conn.execute("""INSERT INTO managed_update_policy_fixture
            (nonce,policy_id,generation,target_head,package_digest,decision_digest,policy_digest,phase)
            VALUES(?,?,?,?,?,?,?,'RETIRED_REVIEW_ONLY')""",
            (d["nonce"],p["policy_id"],p["generation"],e["target_head"],e["package_content_sha256"],
             crypto.digest(decision_raw),crypto.digest(policy_raw)))
        fresh_policy,fresh_evidence,fresh_boot,fresh_predecessor = current()
        need((fresh_policy,fresh_evidence,fresh_boot,fresh_predecessor)
             == (policy_raw,evidence_raw,boot,predecessor), "CURRENT_BINDING_CHANGED")
        later,later_mono = clock()
        ended = crypto.clock_sample()
        elapsed = tuple(b-a for a,b in zip(started,ended))
        need(min(elapsed)>=0 and abs(elapsed[0]-elapsed[1])<=2_000_000_000
             and later>=now and later_mono>=mono
             and abs((later-now)-(later_mono-mono))<=2, "VERIFICATION_CLOCK_CHANGED")
        advance = max((max(elapsed)+999_999_999)//1_000_000_000,later-now,later_mono-mono)
        # Re-evaluate the exact signed envelope at a conservative fresh clock.
        times(p["starts_at"],p["expires_at"],p["starts_boot"],p["expires_boot"],
              now+advance,mono+advance,MAX_POLICY_SECONDS)
        times(d["issued_at"],d["expires_at"],d["issued_boot"],d["expires_boot"],
              now+advance,mono+advance,MAX_DECISION_SECONDS)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return dict(result="SIGNED_POLICY_MATCH_RETIRED_REVIEW_ONLY",
                decision_sha256=crypto.digest(decision_raw),
                install_authorized=False, root_action="NONE", hardware_action="NONE")
