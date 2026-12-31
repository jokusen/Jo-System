"""Non-executing preparation of a single external Work handoff.

Internal owner-side contract only. This module has no HTTP entry point, key,
network client, provider dispatch, GitHub writer or execution authority.
The separately authorized caller must supply a fresh official PR snapshot.
A persisted preparation is not a grant, and never starts or resumes a job.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3

import jocontrol_handoff as handoff
import jocontrol_owner_approval as approval
from jocontrol_software_scope import revalidate, ScopeRejected

FIELD = "work_pilot_preparation"
SCHEMA = "jocontrol-work-pilot-preparation-v1"
DECISION = "PREPARED_NOT_AUTHORIZED"
TARGET = "integration/reference-fixture"
WORK_BRANCH = re.compile(r"pilot/work-task-[a-z0-9][a-z0-9-]{0,62}\Z", re.ASCII)


class PreparationBlocked(ValueError):
    """Stable non-sensitive refusal; no raw request contents."""


# Explicit, inert proposal intake. Never interpret ordinary issue text as work.
ISSUE_MARKER = "JOTASK-PROPOSAL/1\n"
ISSUE_LABEL = "jotask-proposal"
ISSUE_LIMIT = 30
ISSUE_REPO_URL = "https://api.github.com/repos/" + handoff.REPO
ISSUE_OWNER_ID = 990000000001


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_KEY")
        result[key] = value
    return result


def _issue_candidate(issue, base):
    """Treat issue fields only as untrusted proposal data, never authority."""
    from software_change_contract import (validate_proposal, ContractRejected,
                                           SCHEMA as B0_SCHEMA, TEST_PROFILE)
    user = issue.get("user")
    labels = issue.get("labels")
    body = issue.get("body")
    number = issue.get("number")
    title = issue.get("title")
    if (type(number) is not int or not 1 <= number <= 9999999
            or type(title) is not str or not 1 <= len(title) <= 120
            or not title.isprintable() or not title.strip()
            or issue.get("state") != "open" or "pull_request" in issue
            or issue.get("repository_url") != ISSUE_REPO_URL
            or type(user) is not dict or type(user.get("id")) is not int
            or user["id"] != ISSUE_OWNER_ID or user.get("login") != "jo-reference-owner"
            or type(labels) is not list
            or not any(type(label) is dict and label.get("name") == ISSUE_LABEL
                       for label in labels)
            or type(body) is not str or len(body) > 2000
            or not body.startswith(ISSUE_MARKER)):
        return None
    try:
        data = json.loads(body[len(ISSUE_MARKER):], object_pairs_hook=_unique_pairs)
        if (type(data) is not dict
                or set(data) != {"base_sha", "priority", "test_file", "depends_on"}
                or type(data["priority"]) is not int
                or not 0 <= data["priority"] <= 100
                or type(data["depends_on"]) is not list
                or len(data["depends_on"]) > ISSUE_LIMIT
                or any(type(n) is not int or not 1 <= n <= 9999999 or n == number
                       for n in data["depends_on"])
                or len(set(data["depends_on"])) != len(data["depends_on"])):
            return None
        # Dependencies express completion order only, not integration,
        # execution authorization or permission to change a stale base.
        proposal = {"version": B0_SCHEMA, "issue_id": number,
                    "repository": handoff.REPO, "base_sha": data["base_sha"],
                    "intent": "test_only", "paths": [data["test_file"]],
                    "test_profile": TEST_PROFILE}
        plan = validate_proposal(proposal, expected_base_sha=base)
    except (ValueError, TypeError, RecursionError, ContractRejected):
        return None
    candidate = {"issue": number, "title": title, "priority": data["priority"],
                 "base_sha": base, "test_file": plan["paths"][0],
                 "proposal_sha256": plan["proposal_sha256"],
                 "test_profile": TEST_PROFILE}
    if data["depends_on"]:
        candidate["depends_on"] = sorted(data["depends_on"])
    candidate["selection_sha256"] = hashlib.sha256(json.dumps(
        candidate, sort_keys=True, ensure_ascii=True,
        separators=(",", ":")).encode("ascii")).hexdigest()
    return candidate


def issue_numbers(items):
    if (type(items) is not list or len(items) > ISSUE_LIMIT
            or any(type(item) is not dict for item in items)):
        raise PreparationBlocked("ISSUE_SNAPSHOT_UNVERIFIED")
    numbers = [item.get("number") for item in items]
    if (any(type(n) is not int or not 1 <= n <= 9999999 for n in numbers)
            or len(set(numbers)) != len(numbers)):
        raise PreparationBlocked("ISSUE_SNAPSHOT_UNVERIFIED")
    return numbers


def issue_request_id(number):
    if type(number) is not int or not 1 <= number <= 9999999:
        raise PreparationBlocked("ISSUE_NUMBER_INVALID")
    # Independent of mutable scope/title/base: one durable admission per issue.
    return hashlib.sha256(("jocontrol-work-issue-v1:" + handoff.REPO +
                           ":" + str(number)).encode("ascii")).hexdigest()[:32]


def registered_issue_numbers(conn, items):
    numbers = issue_numbers(items)
    refs = {handoff.PREFIX + issue_request_id(n): n for n in numbers}
    if not refs:
        return set()
    rows = conn.execute("SELECT source_ref FROM jobs WHERE source_ref IN (" +
                        ",".join("?" for _ in refs) + ")", tuple(refs)).fetchall()
    # Any existing row occupying the deterministic ID is consumed or ambiguous.
    return {refs[row[0]] for row in rows}


def _completion_monitor_valid(record):
    if "native_batch_id" not in record:
        return record.get("monitor") is True
    receipt = record.get("native_receipt")
    return (record.get("monitor") is False
            and type(record["native_batch_id"]) is int and record["native_batch_id"] > 0
            and type(receipt) is dict and receipt.get("proof") == record.get("proof")
            and type(receipt.get("functional")) is dict
            and type(receipt.get("tree")) is str and handoff.SHA.fullmatch(receipt["tree"]) is not None)


def completed_issue_numbers(conn, items, *, current_base):
    """Reuse durable owner-accepted completion, never a GitHub label or title.

    Order-only dependencies can reference a closed issue. The exact scoped
    preparation and its accepted CI proof must belong to that issue's own
    deterministic request. This does not certify integration or grant a turn.
    """
    issue_numbers(items)
    numbers = {n for item in items
               if (candidate := _issue_candidate(item, current_base)) is not None
               for n in candidate.get("depends_on", ())}
    if not numbers:
        return set()
    refs = {handoff.PREFIX + issue_request_id(n): n for n in numbers}
    rows = conn.execute(
        "SELECT id,source_ref,kind,origin,status,attempts,result FROM jobs "
        "WHERE source_ref IN (" + ",".join("?" for _ in refs) + ")", tuple(refs)).fetchall()
    counts = {}
    completed = set()
    for row in rows:
        number = refs[row[1]]
        counts[number] = counts.get(number, 0) + 1
        if row[2:6] != (handoff.KIND, "jocontrol", "done", 0):
            continue
        try:
            request = issue_request_id(number)
            if (type(row[6]) is not str
                    or not 1 <= len(row[6].encode("utf-8")) <= approval.MAX_RESULT_BYTES):
                continue
            record = json.loads(row[6], object_pairs_hook=_unique_pairs)
            binding = record["issue_binding"]
            proof = record["proof"]
            if (binding["schema"] != "jocontrol-work-issue-binding-v1"
                    or type(binding["issue"]) is not int or binding["issue"] != number
                    or type(binding["work_branch"]) is not str
                    or not WORK_BRANCH.fullmatch(binding["work_branch"])
                    or not _scope_audit_matches(record, request)
                    or not _completion_monitor_valid(record)
                    or record[FIELD] != _metadata(row[0], request, record, binding["work_branch"])
                    or type(proof) is not dict or set(proof) != {"head", "run", "ci", "checked"}
                    or proof["ci"] != "passed" or type(proof["run"]) is not int
                    or proof["run"] < 1 or type(proof["head"]) is not str
                    or not handoff.SHA.fullmatch(proof["head"])
                    or proof["head"] == record["parent"]
                    or type(proof["checked"]) is not str or not proof["checked"]
                    or record["pr_base_ref"] != TARGET
                    or not handoff.SHA.fullmatch(record["pr_base_sha"])
                    or "source_receipt" in record):
                continue
            revalidate(record["scope"], pr=record["pr"], parent=record["parent"])
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
            continue
        completed.add(number)
    return {n for n in completed if counts[n] == 1}


def issue_preview(items, *, current_base, checked_base, registered=(), completed=()):
    """Select one deterministic proposal; no persistence or execution rights.

    Both base observations and the complete bounded issue list must come
    from the existing owner reader. This is not a PR-bound B1c scope digest.
    """
    if (type(current_base) is not str or not handoff.SHA.fullmatch(current_base)
            or checked_base != current_base):
        raise PreparationBlocked("ISSUE_SNAPSHOT_UNVERIFIED")
    numbers = issue_numbers(items)
    if (type(registered) not in (set, tuple, frozenset)
            or any(type(n) is not int or n not in numbers for n in registered)):
        raise PreparationBlocked("ISSUE_REGISTRATION_SNAPSHOT_UNVERIFIED")
    if (type(completed) not in (set, tuple, frozenset)
            or any(type(n) is not int or not 1 <= n <= 9999999 for n in completed)):
        raise PreparationBlocked("ISSUE_DEPENDENCY_SNAPSHOT_UNVERIFIED")
    candidates = [candidate for item in items if item["number"] not in registered
                  if (candidate := _issue_candidate(item, current_base)) is not None
                  if set(candidate.get("depends_on", ())) <= set(completed)]
    candidates.sort(key=lambda item: (-item["priority"], item["issue"]))
    return {"decision": DECISION, "execution_authorized": False,
            "provider_dispatch": "NONE", "target_branch": TARGET,
            "base_sha": current_base, "examined": len(items),
            "eligible": len(candidates),
            "candidate": candidates[0] if candidates else None}


# Bounded fixed-repository pull list, never a source of execution authority.
PULLS_ENDPOINT = "/pulls?state=open&base=" + TARGET + "&per_page=100&page=1"


def _pull_list(pulls):
    if (type(pulls) is not list or len(pulls) >= 100
            or any(type(p) is not dict or type(p.get("number")) is not int
                   or p["number"] < 1 for p in pulls)
            or len({p["number"] for p in pulls}) != len(pulls)):
        raise PreparationBlocked("WORK_PR_LIST_UNVERIFIED")
    return pulls


def _official_draft(pull, base):
    """Reuse the scoped-PR identity rules, and pin the numeric owner/repo."""
    try:
        if (type(pull["user"]["id"]) is not int
                or pull["user"]["id"] != ISSUE_OWNER_ID
                or pull["user"]["login"] != "jo-reference-owner"
                or any(type(pull[side]["repo"]["id"]) is not int
                       or pull[side]["repo"]["id"] != 990000000006
                       for side in ("head", "base"))):
            return False
        return handoff.scoped_pr_snapshot(
            pull, {"pr": pull["number"], "parent": pull["head"]["sha"]},
            initial=True) == {"pr_base_ref": TARGET, "pr_base_sha": base}
    except (KeyError, TypeError, AttributeError, handoff.Conflict):
        return False


def _head_ref(pull):
    head = pull.get("head")
    return head.get("ref", "") if type(head) is dict else ""


def draft_hint(candidate, pulls, *, bound=()):
    """Offer one unambiguous conventional draft; do not register or approve."""
    pulls = _pull_list(pulls)
    pattern = re.compile(r"pilot/work-task-issue-" + str(candidate["issue"])
                         + r"(?:-[0-9]{8})?\Z", re.ASCII)
    matches = [p for p in pulls if type(_head_ref(p)) is str
               and pattern.fullmatch(_head_ref(p))]
    if not matches:
        return {"decision": "NO_MATCHING_DRAFT"}
    if len(matches) != 1:
        return {"decision": "AMBIGUOUS_DRAFTS"}
    pull = matches[0]
    branch = _head_ref(pull)
    if (not _official_draft(pull, candidate["base_sha"])
            or pull["number"] in bound or branch in bound):
        return {"decision": "DRAFT_NOT_ELIGIBLE"}
    return {"decision": "DRAFT_SUGGESTED", "pr": pull["number"],
            "branch": branch, "head": pull["head"]["sha"]}


def bound_work_refs(conn):
    """Existing owner records only; no new journal or writable connection."""
    result = set()
    for (pr, issue_branch, prepared_branch) in conn.execute(
            """SELECT json_extract(result,'$.pr'),
                      json_extract(result,'$.issue_binding.work_branch'),
                      json_extract(result,'$.work_pilot_preparation.work_branch')
               FROM jobs WHERE kind=? AND origin='jocontrol' AND json_valid(result)""",
            (handoff.KIND,)):
        result.update(v for v in (pr, issue_branch, prepared_branch)
                      if type(v) in (str, int))
    return result


def event_observation(prepared, current_pull, pulls, matching_refs):
    """GitHub-visible evidence only, not a Work run/permission oracle."""
    pulls = _pull_list(pulls)
    try:
        parent = prepared["expected_head_sha"]
        base = prepared["base_sha"]
        if (not _official_draft(current_pull, base)
                or current_pull["number"] != prepared["work_pr"]
                or _head_ref(current_pull) != prepared["work_branch"]):
            raise PreparationBlocked("WORK_PR_BINDING_CHANGED")
        current_head = current_pull["head"]["sha"]
        target_ref = "refs/heads/" + prepared["claim_branch"]
        if type(matching_refs) is not list or len(matching_refs) > 1:
            raise PreparationBlocked("WORK_CLAIM_UNVERIFIED")
        claim = "NOT_OBSERVED"
        if matching_refs:
            ref = matching_refs[0]
            if (type(ref) is not dict or ref.get("ref") != target_ref
                    or type(ref.get("object")) is not dict
                    or ref["object"].get("type") != "commit"
                    or type(ref["object"].get("sha")) is not str
                    or not handoff.SHA.fullmatch(ref["object"]["sha"])):
                raise PreparationBlocked("WORK_CLAIM_UNVERIFIED")
            claim = ("OBSERVED" if ref["object"]["sha"] == parent
                     else "CONFLICT")
        pattern = re.compile(
            r"pilot/work-development-trigger-" + str(prepared["job_id"])
            + r"(?:-r(?:[2-9]|[1-9][0-9]+))?-[0-9]{8}\Z", re.ASCII)
        triggers = []
        for pull in pulls:
            branch = _head_ref(pull)
            if (type(branch) is str and pattern.fullmatch(branch)
                    and pull.get("title") == "JoTasks – Entwicklungspilot"
                    and pull["number"] != prepared["work_pr"]
                    and _official_draft(pull, base)):
                triggers.append({"pr": pull["number"], "branch": branch,
                                 "head": pull["head"]["sha"],
                                 "created_at": pull.get("created_at", "")})
        # The list is observational: old and replacement events may coexist.
        # Neither title nor branch is ever an approval or a run receipt.
        decision = ("CLAIM_CONFLICT" if claim == "CONFLICT" else
                    "HEAD_CHANGED_CHECK_CI" if current_head != parent else
                    "CLAIM_OBSERVED" if claim == "OBSERVED" else
                    "EVENT_RECEIPT_UNCONFIRMED" if triggers else
                    "NO_OPEN_TRIGGER_OBSERVED")
        return {"decision": decision, "claim": claim,
                "work_head": current_head,
                "trigger_candidates": sorted(triggers, key=lambda x: x["pr"]),
                "work_run_status": "UNKNOWN",
                "execution_authorized": False, "provider_dispatch": "NONE",
                "retry_authorized": False}
    except (KeyError, TypeError, AttributeError):
        raise PreparationBlocked("WORK_EVENT_SNAPSHOT_UNVERIFIED") from None


# One bounded observation on the existing handoff row, never an authorization.
OBSERVATION_FIELD = "work_event_observation"
OBSERVATION_SCHEMA = "jocontrol-work-event-observation-v1"
OBSERVATION_LABELS = {
    "CLAIM_CONFLICT": "Reservierung widerspricht der Vorbereitung. Nicht erneut starten.",
    "HEAD_CHANGED_CHECK_CI": "Arbeits-Head geändert; zugehöriger CI-Nachweis noch nicht bestätigt.",
    "CLAIM_OBSERVED": "Reservierung beobachtet; Work-Laufstatus unbekannt.",
    "EVENT_RECEIPT_UNCONFIRMED": "Ereignis-PR beobachtet; Empfang durch Work unbestätigt.",
    "NO_OPEN_TRIGGER_OBSERVED": "Kein offener passender Ereignis-PR beobachtet.",
    "OBSERVATION_UNAVAILABLE": "Ereignis-/Reservierungsprüfung nicht verifizierbar.",
}


def read_event_observation(prepared, gh):
    """Fixed bounded GETs shared by manual and automatic observation."""
    read = lambda endpoint: handoff._read(gh, endpoint)
    endpoint = f'/pulls/{prepared["work_pr"]}'
    first = read(endpoint)
    pulls = read(PULLS_ENDPOINT)
    refs = read("/git/matching-refs/heads/" + prepared["claim_branch"])
    second = read(endpoint)
    if first != second:
        raise PreparationBlocked("WORK_EVENT_SNAPSHOT_CHANGED")
    return event_observation(prepared, second, pulls, refs)


def _preparation_digest(prepared):
    return hashlib.sha256(json.dumps(prepared, ensure_ascii=True,
        sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


def _checked_time(value):
    from datetime import datetime
    if type(value) is not str or len(value) != 25:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.utcoffset() is None or dt.utcoffset().total_seconds() != 0:
            return None
        return value if dt.isoformat(timespec="seconds") == value else None
    except ValueError:
        return None


def observation_summary(prepared, observation, at):
    """Keep only fixed codes and bounded numeric evidence; no API prose."""
    if observation is None:
        decision, claim, head, triggers = "OBSERVATION_UNAVAILABLE", "UNKNOWN", None, []
    else:
        decision, claim, head = (observation[k] for k in ("decision","claim","work_head"))
        triggers = sorted(item["pr"] for item in observation["trigger_candidates"])
    return {"schema": OBSERVATION_SCHEMA,
            "preparation_sha256": _preparation_digest(prepared),
            "checked": at, "decision": decision, "claim": claim,
            "work_head": head, "trigger_prs": triggers}


def verified_observation(job, request_id):
    """Return a strictly bound historical snapshot for display only."""
    prepared = export_preparation(job, request_id)
    if prepared is None:
        return None
    value = job["record"].get(OBSERVATION_FIELD)
    if (type(value) is not dict or set(value) - {"abort_report"} != {
            "schema","preparation_sha256","checked","decision","claim","work_head","trigger_prs"}
            or value["schema"] != OBSERVATION_SCHEMA
            or value["preparation_sha256"] != _preparation_digest(prepared)
            or not _checked_time(value["checked"])
            or type(value["decision"]) is not str
            or type(value["claim"]) is not str):
        return None
    decision, claim, head, triggers = (value[k] for k in
        ("decision","claim","work_head","trigger_prs"))
    if (type(triggers) is not list or len(triggers) >= 100
            or any(type(n) is not int or n < 1 or n == prepared["work_pr"] for n in triggers)
            or triggers != sorted(set(triggers))):
        return None
    if decision == "OBSERVATION_UNAVAILABLE":
        return value if claim == "UNKNOWN" and head is None and not triggers and "abort_report" not in value else None
    if (claim not in ("CONFLICT","OBSERVED","NOT_OBSERVED")
            or type(head) is not str or not handoff.SHA.fullmatch(head)):
        return None
    expected = ("CLAIM_CONFLICT" if claim == "CONFLICT" else
                "HEAD_CHANGED_CHECK_CI" if head != prepared["expected_head_sha"] else
                "CLAIM_OBSERVED" if claim == "OBSERVED" else
                "EVENT_RECEIPT_UNCONFIRMED" if triggers else
                "NO_OPEN_TRIGGER_OBSERVED")
    if decision != expected:
        return None
    if "abort_report" in value and verified_abort_report(prepared,value,value["abort_report"]) is None:
        return None
    return value


def monitor_observe(conn_factory, selected, request_id, gh, at):
    """Store one advisory snapshot with the original row CAS, no job transition."""
    prepared = export_preparation(selected, request_id)
    if prepared is None or not _checked_time(at):
        return False
    try:
        observation = read_event_observation(prepared, gh)
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        observation = None
    record = dict(selected["record"])
    record[OBSERVATION_FIELD] = observation_summary(prepared, observation, at)
    report = read_abort_report(prepared, observation, gh, at)
    if report is not None:
        record[OBSERVATION_FIELD]["abort_report"] = report
    if verified_observation(selected | {"record":record}, request_id) is None:
        return False
    encoded = json.dumps(record, sort_keys=True, ensure_ascii=True, separators=(",",":"))
    if len(encoded.encode("utf-8")) > approval.MAX_RESULT_BYTES:
        return False
    with conn_factory() as conn:
        updated = conn.execute(
            """UPDATE jobs SET result=? WHERE id=? AND kind=? AND origin='jocontrol'
               AND source_ref=? AND status='paused' AND attempts=0 AND result=?""",
            (encoded, selected["id"], handoff.KIND, handoff.PREFIX + request_id,
             selected["result"]))
        return updated.rowcount == 1


# Advisory result channel: a fixed owner-authored GitHub comment is a report,
# not a native platform attestation, execution grant, or CI receipt.
ABORT_MARKER = "JOTASK-WORK-ABORT/1\n"
ABORT_SCHEMA = "jocontrol-work-abort-report-v1"
ABORT_CODES = {
    "SOURCE_TRANSPORT_UNAVAILABLE": "Vollständiger Quelltransport nicht verfügbar.",
    "SOURCE_VERIFICATION_FAILED": "Quellstand oder Prüfsummen nicht bestätigt.",
    "ISOLATION_UNVERIFIED": "Offline-Isolation nicht bestätigt.",
    "BASELINE_TEST_FAILED": "Unveränderte Basistests fehlgeschlagen.",
    "TEST_SETUP_FAILED": "Testumgebung konnte nicht eingerichtet werden.",
    "REGRESSION_TEST_FAILED": "Regressionstest fehlgeschlagen.",
    "DELIVERY_UNVERIFIED": "Codeauslieferung nicht bestätigt.",
}
BEFORE_CLAIM = frozenset(("SOURCE_TRANSPORT_UNAVAILABLE",
    "SOURCE_VERIFICATION_FAILED","ISOLATION_UNVERIFIED","BASELINE_TEST_FAILED"))
RUN_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\Z")
ABORT_SOURCES = frozenset(("WORK_SELF_REPORT","NATIVE_RUN_READBACK"))


def _github_time(value):
    if type(value) is str and value.endswith("Z"):
        return _checked_time(value[:-1] + "+00:00")
    return None


def _abort_payload(prepared, report, observation):
    """Fixed typed report, tied to the exact preparation and event candidate."""
    if (type(report) is not dict or set(report) != {
            "schema","source","request_id","scope_sha256","work_pr",
            "expected_head_sha","trigger_pr","trigger_head","run_id","code"}
            or report["schema"] != ABORT_SCHEMA
            or type(report["source"]) is not str or report["source"] not in ABORT_SOURCES
            or any(type(report[k]) is not type(prepared[k]) or report[k] != prepared[k]
                   for k in ("request_id","scope_sha256","work_pr","expected_head_sha"))
            or type(report["trigger_pr"]) is not int or report["trigger_pr"] < 1
            or report["trigger_pr"] == prepared["work_pr"]
            or type(report["trigger_head"]) is not str
            or not handoff.SHA.fullmatch(report["trigger_head"])
            or type(report["run_id"]) is not str or not RUN_ID.fullmatch(report["run_id"])
            or type(report["code"]) is not str or report["code"] not in ABORT_CODES):
        return False
    # Reports are only relevant while the original work head remains unchanged.
    # An actual delivered commit is handled by the stronger source/CI path.
    if observation["work_head"] != prepared["expected_head_sha"]:
        return False
    return ((report["code"] in BEFORE_CLAIM and observation["claim"] == "NOT_OBSERVED")
            or (report["code"] not in BEFORE_CLAIM and observation["claim"] == "OBSERVED"))


def parse_abort_report(prepared, observation, comments, at):
    """Reject ambiguous, edited, foreign or mismatched reports, not the job."""
    candidates = observation["trigger_candidates"]
    if len(candidates) != 1 or type(comments) is not list or len(comments) >= 51:
        return None
    candidate = candidates[0]
    try:
        # A marker from another author or a second marker is not a trusted choice.
        marked = [c for c in comments if type(c) is dict
                  and type(c.get("body")) is str and c["body"].startswith(ABORT_MARKER)]
        if len(marked) != 1:
            return None
        c = marked[0]
        if (len(c["body"].encode("utf-8")) > 2048
                or type(c["id"]) is not int or c["id"] < 1
                or c["issue_url"] != ISSUE_REPO_URL + "/issues/" + str(candidate["pr"])
                or type(c["user"]["id"]) is not int or c["user"]["id"] != ISSUE_OWNER_ID
                or c["user"]["login"] != "jo-reference-owner" or c["author_association"] != "OWNER"
                or c["created_at"] != c["updated_at"]):
            return None
        posted = _github_time(c["created_at"])
        opened = _github_time(candidate["created_at"])
        if not posted or not opened or not _checked_time(at) or not opened <= posted <= at:
            return None
        # Reject duplicate JSON keys rather than silently accepting the last one.
        def unique(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError("duplicate key")
            return obj
        report = json.loads(c["body"][len(ABORT_MARKER):], object_pairs_hook=unique)
        if (not _abort_payload(prepared,report,observation)
                or report["trigger_pr"] != candidate["pr"]
                or report["trigger_head"] != candidate["head"]):
            return None
        return {"payload":report,"comment_id":c["id"],"posted":posted}
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return None


def read_abort_report(prepared, observation, gh, at):
    if (observation is None or observation["decision"] not in
            ("CLAIM_OBSERVED","EVENT_RECEIPT_UNCONFIRMED")
            or len(observation["trigger_candidates"]) != 1):
        return None
    pr = observation["trigger_candidates"][0]["pr"]
    try:
        comments = handoff._read(gh, f"/issues/{pr}/comments?per_page=51&page=1")
        return parse_abort_report(prepared,observation,comments,at)
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return None


def verified_abort_report(prepared, observation, report):
    if (type(report) is not dict or set(report) != {"payload","comment_id","posted"}
            or type(report["comment_id"]) is not int or report["comment_id"] < 1
            or not _checked_time(report["posted"])
            or not report["posted"] <= observation["checked"]
            or not _abort_payload(prepared,report["payload"],observation)
            or observation["trigger_prs"] != [report["payload"]["trigger_pr"]]):
        return None
    return report



def registration_fields(fields):
    if (type(fields) is not dict
            or set(fields) != {"issue", "selection_sha256", "pr", "scope_ack"}
            or fields["scope_ack"] != "on"
            or type(fields["issue"]) is not str
            or not re.fullmatch(r"[1-9][0-9]{0,6}", fields["issue"], re.ASCII)
            or type(fields["pr"]) is not str or not handoff.NUMBER.fullmatch(fields["pr"])
            or type(fields["selection_sha256"]) is not str
            or not re.fullmatch(r"[a-f0-9]{64}", fields["selection_sha256"], re.ASCII)):
        raise PreparationBlocked("ISSUE_REGISTRATION_FIELDS_INVALID")
    return int(fields["issue"]), int(fields["pr"]), fields["selection_sha256"]


def registration_record(fields, issue, pull, *, current_base, checked_base, completed=()):
    """Ordinary registration still requires already completed dependencies."""
    form, record = describe_registration(fields, issue, pull,
        current_base=current_base, checked_base=checked_base)
    if not set(record["issue_binding"].get("depends_on", ())) <= set(completed):
        raise PreparationBlocked("ISSUE_DEPENDENCIES_NOT_COMPLETED")
    return form, record


def describe_registration(fields, issue, pull, *, current_base, checked_base):
    """Describe an inert reservation; never attest dependency completion."""

    number, pr, selection = registration_fields(fields)
    if (type(current_base) is not str or not handoff.SHA.fullmatch(current_base)
            or checked_base != current_base or type(issue) is not dict):
        raise PreparationBlocked("ISSUE_SNAPSHOT_UNVERIFIED")
    candidate = _issue_candidate(issue, current_base)
    if (candidate is None or candidate["issue"] != number
            or candidate["selection_sha256"] != selection):
        raise PreparationBlocked("ISSUE_SELECTION_CHANGED")
    try:
        if (type(pull) is not dict or pull.get("number") != pr
                or type(pull.get("user")) is not dict
                or pull["user"].get("id") != ISSUE_OWNER_ID
                or pull["user"].get("login") != "jo-reference-owner"
                or any(type(pull[side]["repo"].get("id")) is not int
                       or pull[side]["repo"]["id"] != 990000000006
                       for side in ("head", "base"))):
            raise PreparationBlocked("ISSUE_WORK_PR_INVALID")
        parent, branch = pull["head"]["sha"], pull["head"]["ref"]
        if type(branch) is not str or not WORK_BRANCH.fullmatch(branch):
            raise PreparationBlocked("ISSUE_WORK_PR_INVALID")
        bound = handoff.scoped_pr_snapshot(
            pull, {"pr": pr, "parent": parent}, initial=True)
        if bound != {"pr_base_ref": TARGET, "pr_base_sha": current_base}:
            raise PreparationBlocked("ISSUE_WORK_PR_INVALID")
    except (KeyError, TypeError, AttributeError, handoff.Conflict):
        raise PreparationBlocked("ISSUE_WORK_PR_INVALID") from None
    request_id = issue_request_id(number)
    binding = {"schema": "jocontrol-work-issue-binding-v1",
               "issue": number, "selection_sha256": selection,
               "proposal_sha256": candidate["proposal_sha256"],
               "work_branch": branch, "priority": candidate["priority"]}
    if candidate.get("depends_on"):
        binding["depends_on"] = candidate["depends_on"]
    from jocontrol_software_scope import from_form
    form = {"request_id": request_id, "title": candidate["title"],
            "pr": str(pr), "parent": parent, "intent": "test_only",
            "paths": candidate["test_file"], "scope_ack": "on", "monitor": "on"}
    scope = from_form({key: form[key] for key in ("intent", "paths", "scope_ack")},
                      pr=pr, parent=parent)
    record = {"pr": pr, "parent": parent, "scope": scope, "monitor": True,
              **bound, "issue_binding": binding}
    return form, record


def register_issue(conn, fields, issue, pull, *, current_base, checked_base, at):
    """Use the existing owner transaction and handoff start; no new grant."""
    if not isinstance(conn, sqlite3.Connection) or conn.in_transaction:
        raise PreparationBlocked("OWNER_TRANSACTION_REQUIRED")
    conn.execute("BEGIN IMMEDIATE")
    # Recheck dependencies in the existing owner write transaction. A
    # read-only preview is not a lasting eligibility or execution grant.
    completed = completed_issue_numbers(conn, [issue], current_base=current_base)
    form, expected = registration_record(fields, issue, pull,
        current_base=current_base, checked_base=checked_base, completed=completed)
    return reserve_in_transaction(conn, form, expected, pull, at)


def reserve_in_transaction(conn, form, expected, pull, at):
    """Existing sole-owner reservation inside an already opened transaction."""
    if not isinstance(conn, sqlite3.Connection) or not conn.in_transaction:
        raise PreparationBlocked("OWNER_TRANSACTION_REQUIRED")
    request_id = form["request_id"]
    existing = handoff.load(conn, request_id)
    if existing is not None:
        if (existing["title"] != form["title"].strip()
                or any(existing["record"].get(k) != v for k, v in expected.items())):
            raise PreparationBlocked("ISSUE_ALREADY_REGISTERED_DIFFERENT_BINDING")
        return request_id
    # PR/branch cannot be reassigned to another existing handoff, even done.
    duplicate = conn.execute(
        """SELECT count(*) FROM jobs WHERE kind=? AND origin='jocontrol'
           AND CASE WHEN json_valid(result) THEN
               (json_extract(result, '$.pr')=?
                OR json_extract(result, '$.issue_binding.work_branch')=?
                OR json_extract(result, '$.work_pilot_preparation.work_branch')=?)
           ELSE 0 END""",
        (handoff.KIND, expected["pr"], expected["issue_binding"]["work_branch"],
         expected["issue_binding"]["work_branch"])).fetchone()[0]
    if duplicate:
        raise PreparationBlocked("ISSUE_WORK_PR_ALREADY_BOUND")
    handoff.start(conn, form, at, initial_pull=pull)
    row = handoff.load(conn, request_id)
    if (row is None or row["status"] != "paused"
            or row["record"] != {k: v for k, v in expected.items() if k != "issue_binding"}):
        raise PreparationBlocked("ISSUE_OWNER_RECORD_CHANGED")
    updated = conn.execute(
        """UPDATE jobs SET result=?,priority=? WHERE id=? AND kind=?
           AND origin='jocontrol' AND status='paused' AND attempts=0 AND source_ref=?""",
        (json.dumps(expected), expected["issue_binding"]["priority"], row["id"],
         handoff.KIND, handoff.PREFIX + request_id))
    if updated.rowcount != 1:
        raise PreparationBlocked("ISSUE_OWNER_RECORD_CHANGED")
    return request_id


def _scope_audit_matches(record, request_id):
    audit = record.get("approval")
    return (type(audit) is dict and audit.get("schema") == approval.AUDIT_SCHEMA
            and audit.get("decision") == approval.AUDIT_DECISION
            and audit.get("proposal_sha256") == record["scope"]["proposal_sha256"]
            and audit.get("request_id_digest") == hashlib.sha256(request_id.encode("ascii")).hexdigest()
            and type(audit.get("approval_id_fingerprint")) is str
            and re.fullmatch(r"[a-f0-9]{64}", audit["approval_id_fingerprint"]) is not None
            and type(audit.get("checked_at")) is int and audit["checked_at"] > 0
            and all(audit.get(key) == "NONE" for key in
                    ("code_execution", "provider_dispatch", "hardware_action", "production_deployment")))


def _metadata(job_id, request_id, record, branch):
    scope = record["scope"]
    return {
        "schema": SCHEMA, "decision": DECISION,
        "execution_authorized": False, "provider_dispatch": "NONE",
        "repository": handoff.REPO, "job_id": job_id, "request_id": request_id,
        "work_pr": record["pr"], "work_branch": branch, "target_branch": TARGET,
        "base_sha": record["pr_base_sha"], "expected_head_sha": record["parent"],
        "scope_sha256": scope["proposal_sha256"], "allowed_test_file": scope["paths"][0],
        "test_profile": scope["test_profile"],
        "claim_branch": "pilot/work-claim-" + request_id,
    }


def export_preparation(job, request_id):
    """Project only a matching non-authorizing owner record, never a grant.

    This is a stored snapshot, not a fresh remote check or a revocation
    oracle. The operator must independently authorize it in Work.
    """
    try:
        if (type(job) is not dict or job.get("status") != "paused"
                or type(job.get("id")) is not int or job["id"] < 1
                or type(request_id) is not str or not approval.REQUEST_ID.fullmatch(request_id)):
            return None
        record = job["record"]
        if (type(record) is not dict or "proof" in record or "source_receipt" in record):
            return None
        # Native children deliberately disable the legacy monitor, including
        # on rollback to an older owner. They retain the same scope audit.
        if "native_batch_id" in record:
            if (type(record["native_batch_id"]) is not int or record["native_batch_id"] < 1
                    or record.get("monitor") is not False):
                return None
        elif record.get("monitor") is not True:
            return None
        scope, prepared = record["scope"], record[FIELD]
        revalidate(scope, pr=record["pr"], parent=record["parent"])
        branch = prepared["work_branch"]
        if (type(prepared) is not dict or type(record["pr"]) is not int or record["pr"] < 1
                or type(branch) is not str or not WORK_BRANCH.fullmatch(branch)
                or record["pr_base_ref"] != TARGET
                or ("issue_binding" in record and
                    (type(record["issue_binding"]) is not dict or
                     record["issue_binding"].get("work_branch") != branch))
                or type(record["pr_base_sha"]) is not str
                or not handoff.SHA.fullmatch(record["pr_base_sha"])
                or record["pr_base_sha"] == record["parent"]
                or scope["intent"] != "test_only" or len(scope["paths"]) != 1
                or not _scope_audit_matches(record, request_id)):
            return None
        expected = _metadata(job["id"], request_id, record, branch)
        if (set(prepared) != set(expected)
                or any(type(prepared[k]) is not type(v) or prepared[k] != v
                       for k, v in expected.items())):
            return None
        return expected
    except (KeyError, TypeError, AttributeError, ScopeRejected):
        return None


def prepare_once(conn, *, request_id, current_pull):
    """Reserve non-authorizing metadata in a fresh existing-owner transaction.

    The caller owns commit/rollback. Neither a GitHub payload nor any model
    can supply trusted local approval. No existing authorization gate changes.
    """
    if not isinstance(conn, sqlite3.Connection) or conn.in_transaction:
        raise PreparationBlocked("OWNER_TRANSACTION_REQUIRED")
    conn.execute("BEGIN IMMEDIATE")
    return prepare_in_transaction(conn, request_id=request_id, current_pull=current_pull)


def prepare_in_transaction(conn, *, request_id, current_pull):
    if not isinstance(conn, sqlite3.Connection) or not conn.in_transaction:
        raise PreparationBlocked("OWNER_TRANSACTION_REQUIRED")
    if type(request_id) is not str or not approval.REQUEST_ID.fullmatch(request_id):
        raise PreparationBlocked("REQUEST_ID_INVALID")
    row = conn.execute(
        "SELECT id,kind,origin,source_ref,status,attempts,result FROM jobs WHERE source_ref=?",
        (handoff.PREFIX + request_id,)).fetchone()
    if (row is None or row["kind"] != handoff.KIND
            or row["origin"] != "jocontrol" or row["status"] != "paused"
            or row["attempts"] != 0 or type(row["result"]) is not str
            or not 1 <= len(row["result"].encode("utf-8")) <= approval.MAX_RESULT_BYTES):
        raise PreparationBlocked("HANDOFF_NOT_ELIGIBLE")
    try:
        record = json.loads(row["result"])
        if (type(record) is not dict or FIELD in record or "proof" in record
                or "source_receipt" in record or record.get("monitor") is not True):
            raise PreparationBlocked("HANDOFF_NOT_ELIGIBLE")
        scope = record["scope"]
        pr, parent = record["pr"], record["parent"]
        if (type(pr) is not int or pr < 1 or type(parent) is not str
                or not handoff.SHA.fullmatch(parent)):
            raise PreparationBlocked("HANDOFF_BINDING_INVALID")
        revalidate(scope, pr=pr, parent=parent)
        if scope["intent"] != "test_only" or len(scope["paths"]) != 1:
            raise PreparationBlocked("PILOT_REQUIRES_ONE_TEST_FILE")
        if not _scope_audit_matches(record, request_id):
            raise PreparationBlocked("LOCAL_SCOPE_AUDIT_REQUIRED")
        head = handoff.scoped_pr_snapshot(current_pull, record)
        branch = current_pull["head"]["ref"]
        if (head != parent or type(branch) is not str or not WORK_BRANCH.fullmatch(branch)
                or record["pr_base_ref"] != TARGET
                or ("issue_binding" in record and
                    (type(record["issue_binding"]) is not dict or
                     record["issue_binding"].get("work_branch") != branch))):
            raise PreparationBlocked("PILOT_BRANCH_OR_PARENT_MISMATCH")
    except (KeyError, TypeError, AttributeError, ScopeRejected, handoff.Conflict,
            json.JSONDecodeError):
        raise PreparationBlocked("HANDOFF_PROOF_INVALID") from None

    # No reassignment of a pilot work PR or branch, including after completion.
    duplicate = conn.execute(
        """SELECT count(*) FROM jobs WHERE kind=? AND origin='jocontrol'
           AND CASE WHEN json_valid(result) THEN
               (json_extract(result, '$.work_pilot_preparation.work_branch')=?
                OR json_extract(result, '$.work_pilot_preparation.work_pr')=?
                OR (id<>? AND json_type(result, '$.issue_binding')='object'
                    AND (json_extract(result, '$.issue_binding.work_branch')=?
                         OR json_extract(result, '$.pr')=?)))
           ELSE 0 END""", (handoff.KIND, branch, pr, row["id"], branch, pr)).fetchone()[0]
    if duplicate:
        raise PreparationBlocked("PILOT_ALREADY_RESERVED")
    prepared = _metadata(row["id"], request_id, record, branch)
    out = json.dumps(record | {FIELD: prepared}, sort_keys=True,
                     ensure_ascii=True, separators=(",", ":"))
    if len(out.encode("utf-8")) > approval.MAX_RESULT_BYTES:
        raise PreparationBlocked("PREPARATION_TOO_LARGE")
    updated = conn.execute(
        """UPDATE jobs SET result=? WHERE id=? AND source_ref=? AND kind=?
           AND origin='jocontrol' AND status='paused' AND attempts=0 AND result=?""",
        (out, row["id"], row["source_ref"], handoff.KIND, row["result"]))
    if updated.rowcount != 1:
        raise PreparationBlocked("OWNER_CAS_CONFLICT")
    return prepared
