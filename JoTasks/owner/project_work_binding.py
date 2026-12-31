"""Non-authorizing repository-aware binding for the existing JoControl owner.

No SQLite write, network transport, source execution, or provider action.
Legacy JoTasks request IDs remain exactly unchanged. The new JoData source
ref is deliberately not admitted by the current runtime handoff dispatcher.
Inputs other than the proposal must come from a trusted independent read.
"""
import hashlib
import json
import re

import software_change_contract as contract
import jocontrol_work_pilot as legacy

SCHEMA = "jocontrol-project-work-binding-v2"
PROPOSAL_MARKER = "JOTASK-PROPOSAL/2\n"
SHA40 = re.compile(r"[a-f0-9]{40}\Z", re.ASCII)


def require(ok, code):
    if not ok:
        raise contract.ContractRejected(code)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False).encode("ascii")


def sha(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def request_identity(repository_id, issue_number):
    """Stable identity: changes of title, scope or base do not permit replay."""
    require(type(repository_id) is int and repository_id in (990000000006, 990000000010),
            "REPOSITORY_NOT_ALLOWED")
    require(type(issue_number) is int and 1 <= issue_number <= 9999999,
            "ISSUE_NUMBER_INVALID")
    if repository_id == 990000000006:
        request = legacy.issue_request_id(issue_number)
        return {"request_id": request, "source_ref": "manual-work:" + request}
    request = sha(["jocontrol-work-issue-v2", repository_id, issue_number])[:32]
    return {"request_id": request,
            "source_ref": "manual-work-v2:" + str(repository_id) + ":" + request}


def repo_identity(value, pins):
    return (type(value) is dict and type(value.get("id")) is int
            and value["id"] == pins["repository_id"]
            and value.get("full_name") == pins["repository"])


def owned(value, pins):
    return (type(value) is dict and type(value.get("id")) is int
            and value["id"] == pins["owner_id"] and value.get("login") == "jo-reference-owner")


def hex40(value):
    return type(value) is str and SHA40.fullmatch(value) is not None


def review_binding(proposal, *, project_evidence, issue, pull, work_commit):
    """Derive a deterministic draft, not an owner admission or grant.

    project_evidence includes current before/after base and historical exact CI.
    The proposed draft PR must add only its inert issue marker on the reviewed
    base. The eventual capsule must separately prove the full source bytes.
    """
    reviewed = contract.review_project_test_scope(proposal, **project_evidence)
    pins = reviewed["pins"]
    try:
        require(type(issue) is dict and type(issue.get("number")) is int
                and issue["state"] == "open" and "pull_request" not in issue
                and owned(issue["user"], pins)
                and issue["repository_url"] ==
                "https://api.github.com/repos/" + pins["repository"]
                and type(issue["body"]) is str
                and issue["body"].encode("ascii") ==
                PROPOSAL_MARKER.encode("ascii") + canonical(proposal),
                "PROJECT_ISSUE_UNVERIFIED")
        identity = request_identity(pins["repository_id"], issue["number"])
        branch = "pilot/project-work-issue-" + str(issue["number"])
        marker = "docs/work-pilot/issue-" + str(issue["number"]) + ".md"
        require(type(pull) is dict and type(pull.get("number")) is int
                and 1 <= pull["number"] <= 9999999 and pull["number"] != issue["number"]
                and owned(pull["user"], pins)
                and pull["state"] == "open" and pull["draft"] is True
                and repo_identity(pull["head"]["repo"], pins)
                and repo_identity(pull["base"]["repo"], pins)
                and pull["head"]["ref"] == branch
                and pull["base"]["ref"] == pins["branch"]
                and pull["base"]["sha"] == pins["base_sha"]
                and hex40(pull["head"]["sha"])
                and pull["head"]["sha"] != pins["base_sha"],
                "PROJECT_WORK_PR_UNVERIFIED")
        head = pull["head"]["sha"]
        require(type(work_commit) is dict and work_commit["sha"] == head
                and [x["sha"] for x in work_commit["parents"]] == [pins["base_sha"]]
                and hex40(work_commit["commit"]["tree"]["sha"])
                and work_commit["commit"]["tree"]["sha"] != pins["tree_sha"]
                and type(work_commit["files"]) is list and len(work_commit["files"]) == 1,
                "PROJECT_WORK_COMMIT_UNVERIFIED")
        f = work_commit["files"][0]
        require(f["filename"] == marker and f["status"] == "added"
                and type(f["deletions"]) is int and f["deletions"] == 0
                and type(f["additions"]) is int and 1 <= f["additions"] <= 100
                and "previous_filename" not in f
                and type(f["patch"]) is str and 0 < len(f["patch"]) <= 4096,
                "PROJECT_WORK_MARKER_UNVERIFIED")
        binding = {
            "schema": SCHEMA, **identity,
            "repository": pins["repository"], "repository_id": pins["repository_id"],
            "issue": issue["number"], "work_pr": pull["number"],
            "target_branch": pins["branch"], "base_sha": pins["base_sha"],
            "work_branch": branch, "expected_head_sha": head,
            "expected_tree_sha": work_commit["commit"]["tree"]["sha"],
            "allowed_test_file": pins["test_file"], "test_profile": pins["profile"],
            "review_scope_sha256": reviewed["scope_sha256"],
            "capsule_expectation": {
                "repository": pins["repository"], "repository_id": pins["repository_id"],
                "head": head, "tree": work_commit["commit"]["tree"]["sha"],
                "test_file": pins["test_file"], "expected_tests": reviewed["baseline_test_count"],
                "status": "NOT_BUILT_OR_VERIFIED",
            },
            "ci_expectation": {
                "repository_id": pins["repository_id"], "work_pr": pull["number"],
                "workflow_id": pins["workflow_id"], "path": pins["workflow"],
                "event": "pull_request", "jobs": ["portable-application", "portable-core"],
                "status": "NO_DELIVERY_OBSERVED",
            },
        }
    except (KeyError, TypeError, AttributeError, IndexError, UnicodeError):
        raise contract.ContractRejected("PROJECT_BINDING_EVIDENCE_INVALID") from None
    return {**binding, "scope_sha256": sha(binding),
            "decision": "PROJECT_BINDING_REVIEWED_NO_AUTHORITY",
            "owner_registration": "NOT_SUPPORTED_FOR_PROJECT",
            "execution_authorized": False, "retry_authorized": False,
            "provider_dispatch": "NONE"}


def review_ci_identity(binding, *, original, delivered_head, run):
    """Check a future CI identity against a freshly regenerated binding.

    This is not completion evidence. Exact diff, attempt/jobs, newest-run
    discovery, native isolation, approvals and owner transaction remain
    required. No result can be used by the legacy completion path.
    """
    require(type(binding) is dict and canonical(binding) == canonical(original)
            and binding.get("schema") == SCHEMA
            and binding.get("execution_authorized") is False
            and binding.get("owner_registration") == "NOT_SUPPORTED_FOR_PROJECT",
            "PROJECT_BINDING_CHANGED")
    require(hex40(delivered_head) and delivered_head not in (
        binding["base_sha"], binding["expected_head_sha"]), "PROJECT_DELIVERY_HEAD_INVALID")
    ci = binding["ci_expectation"]
    try:
        require(type(run) is dict and type(run["id"]) is int and run["id"] > 0
                and type(run["run_attempt"]) is int and run["run_attempt"] > 0
                and repo_identity(run["repository"], binding)
                and repo_identity(run["head_repository"], binding)
                and run["workflow_id"] == ci["workflow_id"]
                and run["path"] == ci["path"] and run["event"] == ci["event"]
                and run["head_sha"] == delivered_head
                and run["head_branch"] == binding["work_branch"],
                "PROJECT_CI_IDENTITY_MISMATCH")
        matches = run["pull_requests"]
        require(type(matches) is list and len(matches) == 1
                and type(matches[0]["number"]) is int
                and matches[0]["number"] == binding["work_pr"]
                and matches[0]["head"]["sha"] == delivered_head
                and matches[0]["head"]["ref"] == binding["work_branch"]
                and matches[0]["base"]["sha"] == binding["base_sha"]
                and matches[0]["base"]["ref"] == binding["target_branch"]
                and type(matches[0]["head"]["repo"]["id"]) is int
                and type(matches[0]["base"]["repo"]["id"]) is int
                and matches[0]["head"]["repo"]["id"] == binding["repository_id"]
                and matches[0]["base"]["repo"]["id"] == binding["repository_id"],
                "PROJECT_CI_PR_MISMATCH")
    except (KeyError, TypeError, AttributeError, IndexError):
        raise contract.ContractRejected("PROJECT_CI_EVIDENCE_INVALID") from None
    return {"decision": "PROJECT_CI_IDENTITY_ONLY", "run": run["id"],
            "attempt": run["run_attempt"], "head": delivered_head,
            "scope_sha256": binding["scope_sha256"], "completion_authorized": False,
            "execution_authorized": False, "provider_dispatch": "NONE"}


MAX_OWNER_REVIEW_BYTES = 65536
REVIEW_V1 = "jocontrol-project-owner-review-v1"
REVIEW_V2 = "jocontrol-project-owner-review-v2"
REVIEW_FIELDS = {"schema", "project_binding", "confirmed_scope_sha256",
                 "decision", "execution_authorized", "retry_authorized", "provider_dispatch"}


def initial_evidence(proposal, *, project_evidence, issue, pull, work_commit):
    """Project only the public fields used by the independent initial review.

    The caller has already checked the authenticated snapshots. Do not retain
    arbitrary API metadata, issue comments, headers or author contact data.
    Historical snapshots are NOT fresh delivery evidence or a signed grant.
    """
    def pick(value, *keys):
        return {key: value[key] for key in keys}
    def actor(value):
        return pick(value, "id", "login")
    def side(value):
        return pick(value, "ref", "sha") | {"repo": pick(value["repo"], "id", "full_name")}
    def branch(value):
        return {"name": value["name"], "commit": pick(value["commit"], "sha")}
    def commit(value):
        return {"sha": value["sha"], "commit": {"tree": pick(value["commit"]["tree"], "sha")}}
    try:
        e = project_evidence
        repo = pick(e["repository"], "full_name", "id", "default_branch", "archived",
                    "disabled", "private") | {"owner": pick(e["repository"]["owner"], "id")}
        t = e["tree"]
        entries = [{k: row[k] for k in ("path", "type", "mode", "sha", "size") if k in row}
                   for row in t["tree"]]
        entries.sort(key=lambda x: x["path"])
        ci = pick(e["ci"], "id", "head_sha", "head_branch", "workflow_id", "path",
                  "event", "status", "conclusion", "run_attempt")
        for key in ("repository", "head_repository"):
            ci[key] = pick(e["ci"][key], "id")
        jobs = [pick(j, "name", "run_id", "run_attempt", "head_sha", "status", "conclusion",
                     "runner_group_name", "labels") |
                {"steps": [pick(step, "name", "status", "conclusion") for step in j["steps"]]}
                for j in e["jobs"]]
        jobs.sort(key=lambda x: x["name"])
        wc = commit(work_commit)
        wc["parents"] = [pick(x, "sha") for x in work_commit["parents"]]
        wc["files"] = [pick(x, "filename", "status", "deletions", "additions", "patch")
                       for x in work_commit["files"]]
        result = {
            "proposal": proposal,
            "project_evidence": {"repository": repo, "branch_before": branch(e["branch_before"]),
                "branch_after": branch(e["branch_after"]), "commit": commit(e["commit"]),
                "tree": pick(t, "sha", "truncated") | {"tree": entries},
                "ci": ci, "jobs": jobs},
            "issue": pick(issue, "number", "state", "repository_url", "body") |
                     {"user": actor(issue["user"])},
            "pull": pick(pull, "number", "state", "draft") |
                    {"user": actor(pull["user"]), "head": side(pull["head"]), "base": side(pull["base"])},
            "work_commit": wc,
        }
        # JSON round trip detaches mutable references from the caller.
        raw = canonical(result)
        require(len(raw) <= MAX_OWNER_REVIEW_BYTES - 8192, "PROJECT_INITIAL_EVIDENCE_TOO_LARGE")
        return json.loads(raw)
    except (KeyError, TypeError, AttributeError, IndexError, UnicodeError, OverflowError):
        raise contract.ContractRejected("PROJECT_INITIAL_EVIDENCE_INVALID") from None


def original_review(record):
    """Reconstruct exactly the original confirmed binding, not permission.

    Only called with the existing owner record, never with worker-supplied
    proof. Legacy v1 records deliberately cannot enter this next stage.
    """
    require(type(record) is dict and record.get("schema") == REVIEW_V2
            and set(record) - {"local_scope_audit"} == REVIEW_FIELDS | {"initial_evidence", "initial_evidence_sha256"}
            and record.get("decision") == "REGISTERED_PAUSED_NO_AUTHORITY"
            and record.get("execution_authorized") is False
            and record.get("retry_authorized") is False
            and record.get("provider_dispatch") == "NONE",
            "PROJECT_INITIAL_EVIDENCE_REQUIRED")
    try:
        evidence = record["initial_evidence"]
        require(type(evidence) is dict and set(evidence) == {
                    "proposal", "project_evidence", "issue", "pull", "work_commit"}
                and sha(evidence) == record["initial_evidence_sha256"]
                and canonical(initial_evidence(**evidence)) == canonical(evidence),
                "PROJECT_INITIAL_EVIDENCE_CHANGED")
        restored = review_binding(**evidence)
        require(canonical(restored) == canonical(record["project_binding"])
                and restored["scope_sha256"] == record["confirmed_scope_sha256"],
                "PROJECT_INITIAL_BINDING_CHANGED")
        if "local_scope_audit" in record:
            from project_scope_audit import validate_audit
            require(record["local_scope_audit"] is not None, "PROJECT_SCOPE_AUDIT_INVALID")
            validate_audit(record, restored)
        return restored
    except (KeyError, TypeError, AttributeError, IndexError, UnicodeError, OverflowError):
        raise contract.ContractRejected("PROJECT_INITIAL_EVIDENCE_INVALID") from None


def register_review(conn, proposal, *, project_evidence, issue, pull,
                    work_commit, confirmed_scope, at):
    """Existing owner transaction for a paused, non-dispatchable project draft.

    The caller must be the authenticated local owner, using independently
    fetched snapshots and explicit confirmation of the displayed scope hash.
    This is not a generic HTTP endpoint, an approval receipt or a start grant.
    """
    import sqlite3
    import jocontrol_handoff as handoff

    require(isinstance(conn, sqlite3.Connection) and not conn.in_transaction,
            "OWNER_TRANSACTION_REQUIRED")
    binding = review_binding(proposal, project_evidence=project_evidence,
                             issue=issue, pull=pull, work_commit=work_commit)
    require(type(confirmed_scope) is str and confirmed_scope == binding["scope_sha256"],
            "PROJECT_SCOPE_ACK_MISMATCH")
    require(type(at) is str and 0 < len(at) <= 64, "OWNER_TIME_INVALID")
    ref = binding["source_ref"]
    evidence = initial_evidence(proposal, project_evidence=project_evidence,
                                issue=issue, pull=pull, work_commit=work_commit)
    record = {
        "schema": REVIEW_V2,
        "project_binding": binding,
        "initial_evidence": evidence,
        "initial_evidence_sha256": sha(evidence),
        "confirmed_scope_sha256": confirmed_scope,
        "decision": "REGISTERED_PAUSED_NO_AUTHORITY",
        "execution_authorized": False,
        "retry_authorized": False,
        "provider_dispatch": "NONE",
    }
    original_review(record)
    encoded = canonical(record).decode("ascii")
    require(len(encoded) <= MAX_OWNER_REVIEW_BYTES, "PROJECT_RECORD_TOO_LARGE")
    title = "JoData – Prüfauftrag #" + str(binding["issue"])

    conn.execute("BEGIN IMMEDIATE")
    # Any previously occupied ref remains consumed, even if its contents
    # or lifecycle changed. Exact paused readback is idempotent, not a retry.
    row = conn.execute("""SELECT id,kind,title,status,origin,attempts,result
                          FROM jobs WHERE source_ref=?""", (ref,)).fetchone()
    if row is not None:
        job_id, kind, existing_title, status, origin, attempts, result = row
        require(kind == handoff.KIND and existing_title == title
                and status == "paused" and origin == "jocontrol"
                and attempts == 0 and result == encoded,
                "PROJECT_REQUEST_ALREADY_BOUND")
        return {"job_id": job_id, "request_id": binding["request_id"],
                "decision": record["decision"], "execution_authorized": False}

    # The legacy manual-work namespace is intentionally not searched by PR
    # number: identical numbers in different repositories are independent.
    # A malformed occupied project record is ambiguous, not an available PR.
    for (other_ref, other_kind, other_origin, raw) in conn.execute(
        """SELECT source_ref,kind,origin,result FROM jobs
           WHERE source_ref LIKE 'manual-work-v2:%'"""):
        try:
            other = json.loads(raw)["project_binding"]
            other_id = request_identity(other["repository_id"], other["issue"])
            require(other_id["source_ref"] == other_ref
                    and other_id["request_id"] == other["request_id"]
                    and other_kind == handoff.KIND and other_origin == "jocontrol"
                    and type(other["work_pr"]) is int and other["work_pr"] > 0
                    and type(other["work_branch"]) is str,
                    "PROJECT_OWNER_RECORD_UNVERIFIED")
        except (ValueError, KeyError, TypeError, AttributeError):
            raise contract.ContractRejected("PROJECT_OWNER_RECORD_UNVERIFIED") from None
        require(other["repository_id"] != binding["repository_id"]
                or (other["work_pr"] != binding["work_pr"]
                    and other["work_branch"] != binding["work_branch"]),
                "PROJECT_WORK_PR_ALREADY_BOUND")

    cur = conn.execute(
        """INSERT INTO jobs(kind,title,status,origin,source_ref,created,result)
           VALUES(?,?,'paused','jocontrol',?,?,?)""",
        (handoff.KIND, title, ref, at, encoded))
    verified = conn.execute("""SELECT kind,status,origin,attempts,result
                               FROM jobs WHERE id=? AND source_ref=?""",
                            (cur.lastrowid, ref)).fetchone()
    require(verified is not None and tuple(verified) ==
            (handoff.KIND, "paused", "jocontrol", 0, encoded),
            "PROJECT_OWNER_READBACK_MISMATCH")
    return {"job_id": cur.lastrowid, "request_id": binding["request_id"],
            "decision": record["decision"], "execution_authorized": False}


def stored_review_summary(raw, source_ref, *, status, attempts, origin):
    """Display only an exact locally stored paused review, never a grant."""
    try:
        require(status == "paused" and attempts == 0 and origin == "jocontrol"
                and type(raw) is str and len(raw) <= MAX_OWNER_REVIEW_BYTES, "PROJECT_RECORD_INVALID")
        record = json.loads(raw)
        require(canonical(record).decode("ascii") == raw
                and ((record.get("schema") == REVIEW_V1 and set(record) == REVIEW_FIELDS
                      and len(raw) <= 16384)
                     or (record.get("schema") == REVIEW_V2 and set(record) - {"local_scope_audit"} ==
                         REVIEW_FIELDS | {"initial_evidence", "initial_evidence_sha256"}))
                and record["decision"] == "REGISTERED_PAUSED_NO_AUTHORITY"
                and record["execution_authorized"] is False
                and record["retry_authorized"] is False
                and record["provider_dispatch"] == "NONE", "PROJECT_RECORD_INVALID")
        b = original_review(record) if record["schema"] == REVIEW_V2 else record["project_binding"]
        p = contract.JODATA_REVIEW
        extras = {"scope_sha256", "decision", "owner_registration",
                  "execution_authorized", "retry_authorized", "provider_dispatch"}
        payload = {k:v for k,v in b.items() if k not in extras}
        identity = request_identity(b["repository_id"], b["issue"])
        require(b["schema"] == SCHEMA and b["repository"] == p["repository"]
                and b["repository_id"] == p["repository_id"]
                and b["source_ref"] == identity["source_ref"] == source_ref
                and b["request_id"] == identity["request_id"]
                and b["allowed_test_file"] == p["test_file"]
                and b["base_sha"] == p["base_sha"]
                and b["test_profile"] == p["profile"]
                and hex40(b["expected_head_sha"]) and hex40(b["expected_tree_sha"])
                and type(b["work_pr"]) is int and 1 <= b["work_pr"] <= 9999999
                and b["decision"] == "PROJECT_BINDING_REVIEWED_NO_AUTHORITY"
                and b["owner_registration"] == "NOT_SUPPORTED_FOR_PROJECT"
                and b["execution_authorized"] is False and b["retry_authorized"] is False
                and b["provider_dispatch"] == "NONE"
                and sha(payload) == b["scope_sha256"] == record["confirmed_scope_sha256"],
                "PROJECT_RECORD_INVALID")
        return {"repository":p["repository"], "issue":b["issue"], "work_pr":b["work_pr"],
                 "test_file":p["test_file"], "decision":"REGISTERED_PAUSED_NO_AUTHORITY",
                "scope_audit":("recorded" if "local_scope_audit" in record else
                               "available" if record["schema"] == REVIEW_V2 else "unavailable")}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
