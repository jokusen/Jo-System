# SPDX-License-Identifier: EUPL-1.2
"""Read-only original Work pilot preview and event/abort diagnostics.

Portable historical V1 observation; not a new owner or execution path.
Use independently authenticated complete snapshots and trusted caller pins.
"""

from dataclasses import dataclass
import hashlib
from dataclasses import asdict
import json
import re
from .jocontrol_handoff import SHA, REPO, REF
from JoControl.software_change_contract import validate_proposal, ContractRejected, SCHEMA as B0_SCHEMA, TEST_PROFILE

DECISION = "PREPARED_NOT_AUTHORIZED"
ISSUE_MARKER = "JOTASK-PROPOSAL/1\n"
ISSUE_LABEL = "jotask-proposal"
ISSUE_LIMIT = 30

@dataclass(frozen=True)
class WorkPins:
    repository: str
    repository_id: int
    owner_login: str
    owner_id: int
    target_branch: str

    def __post_init__(self):
        if (type(self.repository) is not str or not REPO.fullmatch(self.repository)
                or any(p in ('.','..') for p in self.repository.split('/'))
                or type(self.repository_id) is not int or self.repository_id < 1
                or type(self.owner_id) is not int or self.owner_id < 1
                or type(self.owner_login) is not str
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", self.owner_login)
                or self.repository.split('/')[0].casefold() != self.owner_login.casefold()
                or type(self.target_branch) is not str or not REF.fullmatch(self.target_branch)
                or '..' in self.target_branch or '//' in self.target_branch
                or self.target_branch.endswith(('/', '.'))):
            raise PreparationBlocked("WORK_PINS_INVALID")

    @property
    def issue_repo_url(self):
        return "https://api.github.com/repos/" + self.repository


def _pins(pins):
    if type(pins) is not WorkPins:
        raise PreparationBlocked("WORK_PINS_INVALID")


def _complete(complete):
    if complete is not True:
        raise PreparationBlocked("WORK_SNAPSHOT_INCOMPLETE")


class PreparationBlocked(ValueError):
    """Stable non-sensitive refusal; no raw request contents."""


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_KEY")
        result[key] = value
    return result


def _issue_candidate(issue, base, pins):
    """Treat issue fields only as untrusted proposal data, never authority."""
    user = issue.get("user")
    labels = issue.get("labels")
    body = issue.get("body")
    number = issue.get("number")
    title = issue.get("title")
    if (type(number) is not int or not 1 <= number <= 9999999
            or type(title) is not str or not 1 <= len(title) <= 120
            or not title.isprintable() or not title.strip()
            or issue.get("state") != "open" or "pull_request" in issue
            or issue.get("repository_url") != pins.issue_repo_url
            or type(user) is not dict or type(user.get("id")) is not int
            or user["id"] != pins.owner_id or user.get("login") != pins.owner_login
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
                    "repository": pins.repository, "base_sha": data["base_sha"],
                    "intent": "test_only", "paths": [data["test_file"]],
                    "test_profile": TEST_PROFILE}
        plan = validate_proposal(proposal, expected_base_sha=base, expected_repository=pins.repository)
    except (ValueError, TypeError, RecursionError, ContractRejected):
        return None
    candidate = {"issue": number, "title": title, "priority": data["priority"],
                 "repository": pins.repository, "repository_id": pins.repository_id,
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


def issue_request_id(number, *, pins):
    _pins(pins)
    if type(number) is not int or not 1 <= number <= 9999999:
        raise PreparationBlocked("ISSUE_NUMBER_INVALID")
    # Independent of mutable scope/title/base: one durable admission per issue.
    return hashlib.sha256(("jocontrol-work-issue-v1:" + pins.repository +
                           ":" + str(number)).encode("ascii")).hexdigest()[:32]


def issue_preview(items, *, current_base, checked_base, pins, complete, registered=(), completed=()):
    """Select one deterministic proposal; no persistence or execution rights.

    Both base observations and the complete bounded issue list must come
    from the existing owner reader. This is not a PR-bound B1c scope digest.
    """
    _pins(pins)
    _complete(complete)
    if (type(current_base) is not str or not SHA.fullmatch(current_base)
            or type(checked_base) is not str or checked_base != current_base):
        raise PreparationBlocked("ISSUE_SNAPSHOT_UNVERIFIED")
    numbers = issue_numbers(items)
    if (type(registered) not in (set, tuple, frozenset)
            or any(type(n) is not int or n not in numbers for n in registered)):
        raise PreparationBlocked("ISSUE_REGISTRATION_SNAPSHOT_UNVERIFIED")
    if (type(completed) not in (set, tuple, frozenset)
            or any(type(n) is not int or not 1 <= n <= 9999999 for n in completed)):
        raise PreparationBlocked("ISSUE_DEPENDENCY_SNAPSHOT_UNVERIFIED")
    candidates = [candidate for item in items if item["number"] not in registered
                  if (candidate := _issue_candidate(item, current_base, pins)) is not None
                  if set(candidate.get("depends_on", ())) <= set(completed)]
    candidates.sort(key=lambda item: (-item["priority"], item["issue"]))
    return {"decision": DECISION, "execution_authorized": False,
            "provider_dispatch": "NONE", "target_branch": pins.target_branch,
            "base_sha": current_base, "examined": len(items),
            "eligible": len(candidates),
            "candidate": candidates[0] if candidates else None}


def _pull_list(pulls):
    if (type(pulls) is not list or len(pulls) >= 100
            or any(type(p) is not dict or type(p.get("number")) is not int
                   or p["number"] < 1 for p in pulls)
            or len({p["number"] for p in pulls}) != len(pulls)):
        raise PreparationBlocked("WORK_PR_LIST_UNVERIFIED")
    return pulls



def _official_draft(pull, base, pins):
    """Match independently supplied repository and actor identity."""
    try:
        return (type(pull) is dict and type(pull["number"]) is int and pull["number"] > 0
                and pull["state"] == "open" and pull["draft"] is True
                and type(pull["user"]["id"]) is int
                and pull["user"]["id"] == pins.owner_id
                and pull["user"]["login"] == pins.owner_login
                and all(type(pull[side]["repo"]["id"]) is int
                        and pull[side]["repo"]["id"] == pins.repository_id
                        and pull[side]["repo"]["full_name"] == pins.repository
                        for side in ("head", "base"))
                and pull["base"]["ref"] == pins.target_branch
                and type(base) is str and SHA.fullmatch(base) is not None
                and pull["base"]["sha"] == base
                and type(pull["head"]["sha"]) is str
                and SHA.fullmatch(pull["head"]["sha"]) is not None
                and pull["head"]["sha"] != base
                and type(pull["head"]["ref"]) is str
                and REF.fullmatch(pull["head"]["ref"]) is not None)
    except (KeyError, TypeError, AttributeError):
        return False

def _head_ref(pull):
    head = pull.get("head")
    return head.get("ref", "") if type(head) is dict else ""


def draft_hint(candidate, pulls, *, pins, complete, bound=()):
    """Offer one unambiguous conventional draft; do not register or approve."""
    _pins(pins)
    _complete(complete)
    if (type(candidate) is not dict or type(candidate.get("issue")) is not int
            or not 1 <= candidate["issue"] <= 9999999
            or candidate.get("repository") != pins.repository
            or type(candidate.get("repository_id")) is not int
            or candidate["repository_id"] != pins.repository_id
            or type(candidate.get("base_sha")) is not str or not SHA.fullmatch(candidate["base_sha"])
            or type(bound) not in (set, tuple, frozenset)
            or any(type(x) not in (str,int) for x in bound)):
        raise PreparationBlocked("WORK_DRAFT_INPUT_INVALID")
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
    if (not _official_draft(pull, candidate["base_sha"], pins)
            or pull["number"] in bound or branch in bound):
        return {"decision": "DRAFT_NOT_ELIGIBLE"}
    return {"decision": "DRAFT_SUGGESTED", "pr": pull["number"],
            "branch": branch, "head": pull["head"]["sha"]}



def _prepared(prepared):
    if (type(prepared) is not dict
            or any(type(prepared.get(k)) is not int or not 1 <= prepared[k] <= 999999999
                   for k in ("job_id","work_pr"))
            or any(type(prepared.get(k)) is not str or not SHA.fullmatch(prepared[k])
                   for k in ("base_sha","expected_head_sha"))
            or prepared["base_sha"] == prepared["expected_head_sha"]
            or type(prepared.get("work_branch")) is not str
            or not re.fullmatch(r"pilot/work-task-[a-z0-9][a-z0-9-]{0,62}", prepared["work_branch"], re.ASCII)
            or type(prepared.get("claim_branch")) is not str
            or not re.fullmatch(r"pilot/work-claim-[a-f0-9]{32}", prepared["claim_branch"])):
        raise PreparationBlocked("WORK_PREPARATION_INVALID")


def event_observation(prepared, current_pull, pulls, matching_refs, *, pins, complete):
    """GitHub-visible evidence only, not a Work run/permission oracle."""
    _pins(pins)
    _complete(complete)
    _prepared(prepared)
    pulls = _pull_list(pulls)
    try:
        parent = prepared["expected_head_sha"]
        base = prepared["base_sha"]
        if (not _official_draft(current_pull, base, pins)
                or current_pull["number"] != prepared["work_pr"]
                or _head_ref(current_pull) != prepared["work_branch"]):
            raise PreparationBlocked("WORK_PR_BINDING_CHANGED")
        current_head = current_pull["head"]["sha"]
        for listed in pulls:
            if listed["number"] == prepared["work_pr"] and (
                    not _official_draft(listed, base, pins)
                    or _head_ref(listed) != prepared["work_branch"]
                    or listed["head"]["sha"] != current_head):
                raise PreparationBlocked("WORK_PR_LIST_CONFLICT")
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
                    or not SHA.fullmatch(ref["object"]["sha"])):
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
                    and _official_draft(pull, base, pins)):
                triggers.append({"pr": pull["number"], "branch": branch,
                                 "head": pull["head"]["sha"],
                                 "created_at": pull["created_at"] if _github_time(pull.get("created_at")) else ""})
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
                "preparation_sha256": _preparation_digest(prepared),
                "pins_sha256": _preparation_digest(asdict(pins)),
                "execution_authorized": False, "provider_dispatch": "NONE",
                "retry_authorized": False}
    except (KeyError, TypeError, AttributeError):
        raise PreparationBlocked("WORK_EVENT_SNAPSHOT_UNVERIFIED") from None


def _preparation_digest(prepared):
    return hashlib.sha256(json.dumps(prepared, ensure_ascii=True,
        sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")).hexdigest()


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


OBSERVATION_SCHEMA = "jocontrol-work-event-observation-v1"
def observation_summary(prepared, observation, at, *, pins):
    """Keep only fixed codes and bounded numeric evidence; no API prose."""
    _pins(pins)
    _prepared(prepared)
    if not _checked_time(at):
        raise PreparationBlocked("WORK_OBSERVATION_TIME_INVALID")
    digest = _preparation_digest(prepared)
    pins_digest = _preparation_digest(asdict(pins))
    if observation is None:
        decision, claim, head, triggers = "OBSERVATION_UNAVAILABLE", "UNKNOWN", None, []
    else:
        try:
            if (type(observation) is not dict
                    or observation["preparation_sha256"] != digest
                    or observation["pins_sha256"] != pins_digest
                    or observation["work_run_status"] != "UNKNOWN"
                    or observation["execution_authorized"] is not False
                    or observation["retry_authorized"] is not False
                    or observation["provider_dispatch"] != "NONE"):
                raise PreparationBlocked("WORK_OBSERVATION_INVALID")
            decision, claim, head = (observation[k] for k in ("decision","claim","work_head"))
            candidates = observation["trigger_candidates"]
            if (type(candidates) is not list or len(candidates) >= 100
                    or any(type(c) is not dict or type(c.get("pr")) is not int
                           or c["pr"] < 1 or c["pr"] == prepared["work_pr"] for c in candidates)
                    or claim not in ("CONFLICT","OBSERVED","NOT_OBSERVED")
                    or type(head) is not str or not SHA.fullmatch(head)):
                raise PreparationBlocked("WORK_OBSERVATION_INVALID")
            triggers = sorted(item["pr"] for item in candidates)
            if len(set(triggers)) != len(triggers):
                raise PreparationBlocked("WORK_OBSERVATION_INVALID")
            expected = ("CLAIM_CONFLICT" if claim == "CONFLICT" else
                        "HEAD_CHANGED_CHECK_CI" if head != prepared["expected_head_sha"] else
                        "CLAIM_OBSERVED" if claim == "OBSERVED" else
                        "EVENT_RECEIPT_UNCONFIRMED" if triggers else
                        "NO_OPEN_TRIGGER_OBSERVED")
            if decision != expected:
                raise PreparationBlocked("WORK_OBSERVATION_INVALID")
        except (KeyError, TypeError, AttributeError):
            raise PreparationBlocked("WORK_OBSERVATION_INVALID") from None
    return {"schema": OBSERVATION_SCHEMA,
            "preparation_sha256": digest, "pins_sha256": pins_digest,
            "checked": at, "decision": decision, "claim": claim,
            "work_head": head, "trigger_prs": triggers,
            "execution_authorized": False, "retry_authorized": False,
            "provider_dispatch": "NONE"}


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
            or not SHA.fullmatch(report["trigger_head"])
            or type(report["run_id"]) is not str or not RUN_ID.fullmatch(report["run_id"])
            or type(report["code"]) is not str or report["code"] not in ABORT_CODES):
        return False
    # Reports are only relevant while the original work head remains unchanged.
    # An actual delivered commit is handled by the stronger source/CI path.
    if observation["work_head"] != prepared["expected_head_sha"]:
        return False
    return ((report["code"] in BEFORE_CLAIM and observation["claim"] == "NOT_OBSERVED")
            or (report["code"] not in BEFORE_CLAIM and observation["claim"] == "OBSERVED"))


def parse_abort_report(prepared, observation, comments, at, *, pins, complete):
    """Reject ambiguous, edited, foreign or mismatched reports, not the job."""
    _pins(pins)
    _complete(complete)
    _prepared(prepared)
    try:
        if (type(prepared.get("request_id")) is not str
                or not re.fullmatch(r"[a-f0-9]{32}", prepared["request_id"])
                or type(prepared.get("scope_sha256")) is not str
                or not re.fullmatch(r"[a-f0-9]{64}", prepared["scope_sha256"])):
            return None
        observation_summary(prepared, observation, at, pins=pins)
        if (type(observation) is not dict
                or observation.get("decision") not in ("CLAIM_OBSERVED","EVENT_RECEIPT_UNCONFIRMED")):
            return None
        candidates = observation["trigger_candidates"]
        if type(candidates) is not list or len(candidates) != 1 or type(comments) is not list or len(comments) >= 51:
            return None
        candidate = candidates[0]
        if (type(candidate) is not dict or type(candidate.get("pr")) is not int
                or type(candidate.get("head")) is not str or not SHA.fullmatch(candidate["head"])):
            return None
        # A marker from another author or a second marker is not a trusted choice.
        marked = [c for c in comments if type(c) is dict
                  and type(c.get("body")) is str and c["body"].startswith(ABORT_MARKER)]
        if len(marked) != 1:
            return None
        c = marked[0]
        if (len(c["body"].encode("utf-8")) > 2048
                or type(c["id"]) is not int or c["id"] < 1
                or c["issue_url"] != pins.issue_repo_url + "/issues/" + str(candidate["pr"])
                or type(c["user"]["id"]) is not int or c["user"]["id"] != pins.owner_id
                or c["user"]["login"] != pins.owner_login or c["author_association"] != "OWNER"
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
