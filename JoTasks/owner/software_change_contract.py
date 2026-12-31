"""JoControl PR-B0: pure software-change *proposal* validation.

This module MUST NOT be exposed as a runnable JoTasks/GitHub job kind.
No subprocess, filesystem, network, Git operations, approval issuance,
patch application, or side effect is permitted in this stage.
"""
import hashlib
import json
import re

SCHEMA = "jocontrol-software-change-proposal-v1"
POLICY_REVISION = "b0-doc-or-test-proposal-v1"
REPOSITORY = "jo-reference-owner/JoTasks"
TEST_PROFILE = "jotasks-stdlib-simulated"
ALLOWED_INTENTS = {"documentation_only": "docs", "test_only": "tests"}
REQUIRED_FIELDS = frozenset({
    "version", "issue_id", "repository", "base_sha",
    "intent", "paths", "test_profile",
})
MAX_PATHS = 3
MAX_JSON_BYTES = 2048
SHA40 = re.compile(r"[0-9a-f]{40}\Z", re.ASCII)
PATH = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-/]*\Z", re.ASCII)


class ContractRejected(ValueError):
    """Deliberately generic reason codes; no untrusted content in errors."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _reject(code):
    raise ContractRejected(code)


def _validate_path(path, root):
    if not isinstance(path, str) or not 6 <= len(path) <= 130:
        _reject("PATH_INVALID")
    if not PATH.fullmatch(path):
        _reject("PATH_INVALID")
    pieces = path.split("/")
    if len(pieces) < 2 or pieces[0] != root:
        _reject("PATH_OUT_OF_SCOPE")
    if any(not p or p in {".", ".."} or p.startswith(".") for p in pieces):
        _reject("PATH_INVALID")
    # Only ordinary documentation or test Python modules in this first
    # dry-run stage; changing CI, workflows or runner settings is never valid.
    if root == "docs" and not path.endswith(".md"):
        _reject("PATH_OUT_OF_SCOPE")
    if root == "tests" and (
        not path.endswith(".py") or not pieces[-1].startswith("test_")
    ):
        _reject("PATH_OUT_OF_SCOPE")


def validate_proposal(data, *, expected_base_sha):
    """Return a BLOCKED plan; *never* grant execution or merge authority.

    expected_base_sha must later come from an authenticated, freshly fetched
    GitHub branch head, not from the issue body. The result is not an approval
    token and must not be used to execute any commands.
    """
    if type(data) is not dict or set(data) != REQUIRED_FIELDS:
        _reject("SCHEMA_INVALID")
    if data["version"] != SCHEMA:
        _reject("VERSION_UNSUPPORTED")
    if type(data["issue_id"]) is not int or not 1 <= data["issue_id"] <= 9999999:
        _reject("ISSUE_ID_INVALID")
    if data["repository"] != REPOSITORY:
        _reject("REPOSITORY_NOT_ALLOWED")
    if not isinstance(expected_base_sha, str) or not SHA40.fullmatch(expected_base_sha):
        _reject("TRUSTED_BASE_INVALID")
    if (not isinstance(data["base_sha"], str)
            or not SHA40.fullmatch(data["base_sha"])
            or data["base_sha"] != expected_base_sha):
        _reject("STALE_OR_INVALID_BASE")
    intent = data["intent"]
    if type(intent) is not str or intent not in ALLOWED_INTENTS:
        _reject("INTENT_NOT_ALLOWED")
    if data["test_profile"] != TEST_PROFILE:
        _reject("TEST_PROFILE_NOT_ALLOWED")
    paths = data["paths"]
    if (type(paths) is not list or not 1 <= len(paths) <= MAX_PATHS
            or any(type(x) is not str for x in paths)):
        _reject("PATHS_INVALID")
    if len(set(paths)) != len(paths):
        _reject("DUPLICATE_PATHS")
    for path in paths:
        _validate_path(path, ALLOWED_INTENTS[intent])

    # Canonical length limit protects later SQLite/audit before any persistence.
    try:
        normalized = json.dumps(data, sort_keys=True, ensure_ascii=True,
                                separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        _reject("SCHEMA_INVALID")
    if len(normalized.encode("utf-8")) > MAX_JSON_BYTES:
        _reject("PROPOSAL_TOO_LARGE")
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return {
        "schema": SCHEMA,
        "policy_revision": POLICY_REVISION,
        "proposal_sha256": digest,
        "source_issue_id": data["issue_id"],
        "repository": REPOSITORY,
        "expected_base_sha": expected_base_sha,
        "suggested_branch": "proposal/issue-%d-%s" % (data["issue_id"], digest[:12]),
        "intent": intent,
        "paths": sorted(paths),
        "test_profile": TEST_PROFILE,
        "allowed_next_state": "waiting_for_trusted_operator_approval",
        "decision": "BLOCKED_OPERATOR_APPROVAL_REQUIRED",
        "hardware_action": "NONE",
        "production_deployment": "NONE",
        "code_execution": "NONE",
    }


# First separately reviewed cross-repository test scope. Do not extend the
# legacy B0 validator or the existing owner/Work registration implicitly.
JODATA_REVIEW = {
    "repository": "jo-reference-owner/JoData",
    "repository_id": 990000000010,
    "owner_id": 990000000001,
    "branch": "main",
    "base_sha": "d3e4adc27c2f079fbc9d2b942c2d7a666fbd348d",
    "tree_sha": "488957f624d8caaac07479bd62873a0665dfa2fd",
    "workflow_id": 990000000005,
    "workflow": ".github/workflows/ci.yml",
    "test_file": "tests/test_duplicate_pages.py",
    "profile": "jodata-duplicate-pages-stdlib-review-v1",
}
_JODATA_REVIEW_FILES = {
    ".github/workflows/ci.yml": ("138ae29bf997b925dda925e4a1e052a032efbb36", 1134),
    "AGENTS.md": ("67c2d94b40439b62f9576aae683b9b5db6944c65", 1070),
    "jodata/__init__.py": ("e533822a1037e90d60ec261a8c894b3c48526811", 37),
    "jodata/duplicate_pages.py": ("b1aa68b896a0926e73df23f16993c1182d7769e6", 2444),
    "tests/test_duplicate_pages.py": ("50c7213da46f6924721ae67d94e1c3a5ee4dc9ce", 2718),
}


def review_project_test_scope(proposal, *, repository, branch_before,
                              commit, tree, ci, jobs, branch_after):
    """Pure JoData scope review using independently obtained GitHub GETs.

    These arguments must be fetched by the trusted caller, not from an issue
    body or worker. The reviewed revision is intentionally pinned. On drift
    a new source review is required. Existing owner/approval/CI/Work contracts
    remain JoTasks-only. No registration, grant, source execution or dispatch.
    """
    p = JODATA_REVIEW
    def require(condition, code):
        if not condition:
            _reject(code)
    require(type(proposal) is dict and set(proposal) == {
        "repository", "repository_id", "base_sha", "intent", "paths", "test_profile"},
        "SCHEMA_INVALID")
    require(proposal["repository"] == p["repository"]
            and type(proposal["repository_id"]) is int
            and proposal["repository_id"] == p["repository_id"],
            "REPOSITORY_NOT_ALLOWED")
    require(proposal["base_sha"] == p["base_sha"], "PROJECT_SOURCE_REVIEW_REQUIRED")
    require(proposal["intent"] == "test_only"
            and proposal["paths"] == [p["test_file"]]
            and proposal["test_profile"] == p["profile"], "PROJECT_SCOPE_NOT_ALLOWED")
    _validate_path(p["test_file"], "tests")
    try:
        require(type(repository) is dict and repository["full_name"] == p["repository"]
                and type(repository["id"]) is int and repository["id"] == p["repository_id"]
                and type(repository["owner"]["id"]) is int
                and repository["owner"]["id"] == p["owner_id"]
                and repository["default_branch"] == p["branch"]
                and repository["archived"] is False and repository["disabled"] is False
                and repository["private"] is False, "PROJECT_REPOSITORY_UNVERIFIED")
        for branch in (branch_before, branch_after):
            require(type(branch) is dict and branch["name"] == p["branch"]
                    and branch["commit"]["sha"] == p["base_sha"],
                    "PROJECT_BASE_CHANGED")
        require(type(commit) is dict and commit["sha"] == p["base_sha"]
                and commit["commit"]["tree"]["sha"] == p["tree_sha"],
                "PROJECT_COMMIT_UNVERIFIED")
        require(type(tree) is dict and tree["sha"] == p["tree_sha"]
                and tree["truncated"] is False and type(tree["tree"]) is list
                and len(tree["tree"]) == 155, "PROJECT_TREE_UNVERIFIED")
        entries = {}
        for entry in tree["tree"]:
            require(type(entry) is dict and type(entry["path"]) is str
                    and entry["path"] not in entries, "PROJECT_TREE_UNVERIFIED")
            entries[entry["path"]] = entry
        for path, (sha, size) in _JODATA_REVIEW_FILES.items():
            entry = entries.get(path, {})
            require(entry.get("type") == "blob" and entry.get("mode") == "100644"
                    and entry.get("sha") == sha and type(entry.get("size")) is int
                    and entry["size"] == size, "PROJECT_REVIEWED_FILE_CHANGED")
        require(type(ci) is dict and type(ci["id"]) is int and ci["id"] > 0
                and ci["repository"]["id"] == p["repository_id"]
                and ci["head_repository"]["id"] == p["repository_id"]
                and ci["head_sha"] == p["base_sha"]
                and ci["head_branch"] == p["branch"]
                and ci["workflow_id"] == p["workflow_id"]
                and ci["path"] == p["workflow"] and ci["event"] == "push"
                and ci["status"] == "completed" and ci["conclusion"] == "success"
                and type(ci["run_attempt"]) is int and ci["run_attempt"] > 0,
                "PROJECT_BASELINE_CI_UNVERIFIED")
        require(type(jobs) is list and len(jobs) == 2, "PROJECT_BASELINE_JOBS_UNVERIFIED")
        expected_steps = {
            "portable-core": ["Checkout exact revision", "Standard-library tests"],
            "portable-application": ["Checkout exact revision",
                "Install distribution test dependencies", "Run isolated application tests"],
        }
        require(all(type(job) is dict and type(job.get("name")) is str
                    for job in jobs)
                and {job["name"] for job in jobs} == set(expected_steps),
                "PROJECT_BASELINE_JOBS_UNVERIFIED")
        seen = set()
        for job in jobs:
            name = job["name"]
            require(name in expected_steps and name not in seen
                    and type(job["run_id"]) is int and job["run_id"] == ci["id"]
                    and type(job["run_attempt"]) is int and job["run_attempt"] == ci["run_attempt"]
                    and job["runner_group_name"] == "GitHub Actions"
                    and job["labels"] == ["ubuntu-24.04"]
                    and job["head_sha"] == p["base_sha"]
                    and job["status"] == "completed" and job["conclusion"] == "success",
                    "PROJECT_BASELINE_JOBS_UNVERIFIED")
            steps = job["steps"]
            require(type(steps) is list and len(steps) > 0
                    and all(type(step) is dict and step.get("status") == "completed"
                            and step.get("conclusion") == "success" for step in steps),
                    "PROJECT_BASELINE_STEPS_UNVERIFIED")
            names = [step["name"] for step in steps]
            require(all(names.count(step) == 1 for step in expected_steps[name]),
                    "PROJECT_BASELINE_STEPS_UNVERIFIED")
            seen.add(name)
        require(seen == set(expected_steps), "PROJECT_BASELINE_JOBS_UNVERIFIED")
    except (KeyError, TypeError, AttributeError, IndexError):
        _reject("PROJECT_EVIDENCE_INVALID")

    pins = dict(p)
    pins["reviewed_files"] = {path: {"git_blob": sha, "size": size}
                              for path, (sha, size) in _JODATA_REVIEW_FILES.items()}
    pins["baseline_ci_run"] = ci["id"]
    pins["baseline_ci_attempt"] = ci["run_attempt"]
    raw = json.dumps(pins, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return {
        "schema": "jocontrol-cross-project-scope-review-v1",
        "mode": "review_only",
        "decision": "PROJECT_SCOPE_REVIEWED_NO_AUTHORITY",
        "scope_sha256": hashlib.sha256(raw.encode("ascii")).hexdigest(),
        "pins": pins,
        "baseline_test_count": 6,
        "baseline_status": "HISTORICAL_EXACT_BASE_CI_VERIFIED",
        "native_isolation": "NOT_VERIFIED",
        "owner_registration": "NOT_SUPPORTED_FOR_PROJECT",
        "execution_authorized": False,
        "retry_authorized": False,
        "provider_dispatch": "NONE",
        "hardware_action": "NONE",
        "production_deployment": "NONE",
        "deletion_authority": False,
    }
