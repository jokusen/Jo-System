"""Existing manual Work handoff source and workflow observation (portable).

Read-only observation through the caller's trusted complete GitHub snapshots.
No provider, GitHub writes, queue state transition or completion authority.
"""
from dataclasses import dataclass
import json
import re

from .jocontrol_software_scope import ScopeRejected, revalidate, require_commit_scope

SHA = re.compile(r"[a-f0-9]{40}")
NUMBER = re.compile(r"[1-9][0-9]{0,15}")
REQUEST = re.compile(r"[a-f0-9]{32}")
REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,254}", re.ASCII)
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", re.ASCII)
WORKFLOW = re.compile(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml", re.ASCII)


class Conflict(ValueError):
    """Incomplete, inconsistent or out-of-scope observation."""


def _positive(value):
    return type(value) is int and value > 0


def _matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


@dataclass(frozen=True)
class ReviewPins:
    repository: str
    repository_id: int
    workflow_id: int
    path: str

    def __post_init__(self):
        if (not _matches(REPO, self.repository) or
                any(part in (".", "..") for part in self.repository.split("/")) or
                not _positive(self.repository_id) or not _positive(self.workflow_id) or
                not _matches(WORKFLOW, self.path)):
            raise Conflict("REVIEW_PINS_INVALID")


@dataclass(frozen=True)
class ReadSnapshot:
    data: dict
    complete: bool


def _read(read, pins, endpoint):
    result = read(pins.repository, endpoint)
    if type(result) is not ReadSnapshot or result.complete is not True:
        raise Conflict("READ_INCOMPLETE")
    try:
        raw = json.dumps(result.data, allow_nan=False)
        if len(raw.encode("utf-8")) > 4_000_000:
            raise Conflict("READ_TOO_LARGE")
        data = json.loads(raw)
    except (ValueError, TypeError, RecursionError, UnicodeError) as exc:
        raise Conflict("READ_INVALID") from None
    if type(data) is not dict:
        raise Conflict("READ_INVALID")
    return data


def _record(record, pins):
    if (type(pins) is not ReviewPins or type(record) is not dict or
            not _positive(record.get("pr")) or not _matches(NUMBER, str(record["pr"])) or
            not _matches(REQUEST, record.get("request_id")) or
            not _matches(SHA, record.get("parent")) or
            not _matches(SHA, record.get("pr_base_sha")) or
            record["parent"] == record["pr_base_sha"] or
            not _matches(REF, record.get("pr_base_ref")) or
            not _matches(REF, record.get("work_branch"))):
        raise Conflict("HANDOFF_RECORD_INVALID")
    try:
        revalidate(record.get("scope"), pr=record["pr"], parent=record["parent"],
                   repository=pins.repository)
    except ScopeRejected:
        raise Conflict("HANDOFF_SCOPE_INVALID") from None


def _repo_matches(repo, pins, *, nested=False):
    if type(repo) is not dict or not _positive(repo.get("id")):
        raise Conflict("REPO_IDENTITY_INCOMPLETE")
    # The nested PR association API uses repository IDs, not always full_name.
    if nested and "full_name" not in repo:
        return repo["id"] == pins.repository_id
    name = repo.get("full_name")
    if not _matches(REPO, name):
        raise Conflict("REPO_IDENTITY_INCOMPLETE")
    if (repo["id"] == pins.repository_id) != (name == pins.repository):
        raise Conflict("REPO_IDENTITY_INCONSISTENT")
    return repo["id"] == pins.repository_id


def scoped_pr_snapshot(pull, record, *, pins):
    """Check bound draft PR, work parent and independent target base."""
    _record(record, pins)
    try:
        head, base = pull["head"], pull["base"]
        if (type(pull["number"]) is not int or pull["number"] != record["pr"] or
                pull["state"] != "open" or pull["draft"] is not True or
                not _repo_matches(head["repo"], pins) or
                not _repo_matches(base["repo"], pins) or
                not _matches(SHA, head["sha"]) or head["ref"] != record["work_branch"] or
                base["sha"] != record["pr_base_sha"] or base["ref"] != record["pr_base_ref"]):
            raise Conflict("DRAFT_PR_BINDING_CHANGED")
        return head["sha"]
    except (KeyError, TypeError, AttributeError):
        raise Conflict("DRAFT_PR_INCOMPLETE") from None


def _verify_source(record, pull, head, read, pins):
    if scoped_pr_snapshot(pull, record, pins=pins) != head or head == record["parent"]:
        raise Conflict("DELIVERY_HEAD_INVALID")
    commit = _read(read, pins, "/commits/" + head)
    try:
        marker = "JoTasks-Request: " + record["request_id"]
        message = commit["commit"]["message"]
        if type(message) is not str or [line for line in message.splitlines()
                if line.startswith("JoTasks-Request:")] != [marker]:
            raise Conflict("REQUEST_TRAILER_INVALID")
        require_commit_scope(commit, record["scope"], pr=record["pr"],
                             parent=record["parent"], head=head,
                             repository=pins.repository, files_complete=True)
    except (KeyError, TypeError, ScopeRejected, AttributeError):
        raise Conflict("COMMIT_SCOPE_UNVERIFIED") from None


def _run_matches(run, record, head, pins):
    """Exclude positively identified foreign runs; block ambiguous matches."""
    if (type(run) is not dict or not _positive(run.get("id")) or
            not _positive(run.get("workflow_id")) or
            type(run.get("event")) is not str or not run["event"] or
            type(run.get("path")) is not str or not run["path"] or
            not _matches(SHA, run.get("head_sha"))):
        raise Conflict("CI_IDENTITY_INCOMPLETE")
    if (run["event"] != "pull_request" or run["workflow_id"] != pins.workflow_id or
            run["path"] != pins.path or run["head_sha"] != head):
        return False
    if not _repo_matches(run.get("repository"), pins) or not _repo_matches(run.get("head_repository"), pins):
        return False
    if not _matches(REF, run.get("head_branch")):
        raise Conflict("CI_HEAD_BRANCH_INCOMPLETE")
    if run["head_branch"] != record["work_branch"]:
        return False
    associations = run.get("pull_requests")
    if type(associations) is not list:
        raise Conflict("CI_ASSOCIATIONS_INCOMPLETE")
    if not associations:
        return None
    matched = False
    for item in associations:
        try:
            if not _positive(item["number"]) or not _matches(SHA, item["head"]["sha"]):
                raise Conflict("CI_ASSOCIATION_INVALID")
            if item["number"] != record["pr"] or item["head"]["sha"] != head:
                continue
            h, b = item["head"], item["base"]
            if (not _repo_matches(h["repo"], pins, nested=True) or
                    not _repo_matches(b["repo"], pins, nested=True) or
                    h["ref"] != record["work_branch"] or
                    b["ref"] != record["pr_base_ref"] or b["sha"] != record["pr_base_sha"]):
                raise Conflict("CI_ASSOCIATION_BINDING_CHANGED")
            matched = True
        except (KeyError, TypeError, AttributeError):
            raise Conflict("CI_ASSOCIATION_INCOMPLETE") from None
    return matched


def _ci_observation(run):
    attempt, status, conclusion = run.get("run_attempt"), run.get("status"), run.get("conclusion")
    if (not _positive(attempt) or type(status) is not str or not status or
            "conclusion" not in run or (conclusion is not None and type(conclusion) is not str) or
            (status == "completed" and not conclusion)):
        raise Conflict("CI_STATE_INCOMPLETE")
    return attempt, status, conclusion


def _matching_runs(read, record, head, pins):
    page = _read(read, pins, f"/actions/runs?head_sha={head}&event=pull_request&per_page=50")
    runs, total = page.get("workflow_runs"), page.get("total_count")
    if type(runs) is not list or type(total) is not int or not 0 <= total <= 50 or len(runs) != total:
        raise Conflict("CI_LIST_INCOMPLETE")
    matching, unresolved, seen = {}, set(), set()
    for run in runs:
        matched = _run_matches(run, record, head, pins)
        run_id = run["id"]
        if run_id in seen:
            raise Conflict("CI_DUPLICATE_ID")
        seen.add(run_id)
        if matched is None:
            unresolved.add(run_id)
        elif matched:
            matching[run_id] = _ci_observation(run)
    if unresolved and (not matching or max(unresolved) >= max(matching)):
        raise Conflict("LATEST_CI_ASSOCIATION_UNRESOLVED")
    return matching


def _proof(head, run_id, attempt, ci, at, conclusion=None):
    if type(at) is not str or not at or len(at) > 80:
        raise Conflict("CHECK_TIME_INVALID")
    result = {"head": head, "run": run_id, "attempt": attempt, "ci": ci, "checked": at,
              "completion_authorized": False, "execution_authorized": False, "provider_dispatch": "NONE"}
    if ci == "failed":
        codes = {"cancelled": "CI_CANCELLED", "timed_out": "CI_TIMED_OUT",
                 "action_required": "CI_ACTION_REQUIRED", "startup_failure": "CI_STARTUP_FAILURE",
                 "neutral": "CI_NO_SUCCESS", "skipped": "CI_NO_SUCCESS", "stale": "CI_NO_SUCCESS"}
        result["diagnostic_code"] = codes.get(conclusion, "CI_CAUSE_UNKNOWN")
    return result


def evidence(fields, record, read, at, *, pins):
    _record(record, pins)
    if (type(fields) is not dict or set(fields) != {"head", "run"} or
            not _matches(SHA, fields["head"]) or not _matches(NUMBER, fields["run"])):
        raise Conflict("EVIDENCE_FIELDS_INVALID")
    head, run_id = fields["head"], int(fields["run"])
    endpoint = f"/pulls/{record['pr']}"
    pull = _read(read, pins, endpoint)
    _verify_source(record, pull, head, read, pins)
    run = _read(read, pins, f"/actions/runs/{run_id}")
    if not _run_matches(run, record, head, pins) or run["id"] != run_id:
        raise Conflict("CI_RUN_NOT_BOUND")
    matching = _matching_runs(read, record, head, pins)
    if not matching or max(matching) != run_id:
        raise Conflict("CI_NOT_LATEST")
    attempt, status, conclusion = _ci_observation(run)
    if matching[run_id] != (attempt, status, conclusion):
        raise Conflict("CI_RUN_CHANGED")
    if scoped_pr_snapshot(_read(read, pins, endpoint), record, pins=pins) != head:
        raise Conflict("DRAFT_PR_CHANGED")
    ci = "pending" if status != "completed" else "passed" if conclusion == "success" else "failed"
    return _proof(head, run_id, attempt, ci, at, conclusion)


def auto_evidence(record, read, at, *, pins):
    """Observe the newest exact scoped commit; missing CI is not success."""
    _record(record, pins)
    endpoint = f"/pulls/{record['pr']}"
    pull = _read(read, pins, endpoint)
    head = scoped_pr_snapshot(pull, record, pins=pins)
    if head == record["parent"]:
        raise Conflict("NO_DELIVERY_COMMIT")
    matching = _matching_runs(read, record, head, pins)
    if not matching:
        _verify_source(record, pull, head, read, pins)
        if scoped_pr_snapshot(_read(read, pins, endpoint), record, pins=pins) != head:
            raise Conflict("DRAFT_PR_CHANGED")
        return _proof(head, None, None, "pending", at)
    return evidence({"head": head, "run": str(max(matching))}, record, read, at, pins=pins)
