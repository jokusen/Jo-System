"""Existing repository-aware draft and CI identity review, not owner admission.

Use freshly authenticated independent GET snapshots and explicit trusted
reviewed project pins. No storage mutation, provider, GitHub call or grant.
"""
import json
from JoControl.software_change_contract import ContractRejected
from .project_scope_review import review_project_test_scope,require,canonical,sha,hex40,integer

SCHEMA="jocontrol-project-work-binding-v2"
PROPOSAL_MARKER="JOTASK-PROPOSAL/2\n"


def request_identity(repository_id,issue_number):
    """Original V2 stable namespaced identity; not proof of registration."""
    require(integer(repository_id),"REPOSITORY_NOT_ALLOWED")
    require(integer(issue_number,1,9999999),"ISSUE_NUMBER_INVALID")
    request=sha(["jocontrol-work-issue-v2",repository_id,issue_number])[:32]
    return {"request_id":request,"source_ref":"manual-work-v2:"+str(repository_id)+":"+request}


def repo_identity(value,pins):
    return (type(value) is dict and type(value.get("id")) is int
            and value["id"]==pins["repository_id"] and value.get("full_name")==pins["repository"])


def owned(value,pins):
    return (type(value) is dict and type(value.get("id")) is int
            and value["id"]==pins["owner_id"] and value.get("login")==pins["owner_login"])


def review_binding(proposal,*,pins,project_evidence,issue,pull,work_commit,work_files_complete):
    """Derive original deterministic draft binding; no admission or grant."""
    require(work_files_complete is True,"PROJECT_WORK_COMMIT_UNVERIFIED")
    try:
        reviewed=review_project_test_scope(proposal,pins=pins,**project_evidence)
        pins=reviewed["pins"]
        require(type(issue) is dict and integer(issue.get("number"),1,9999999)
                and issue["state"]=="open" and "pull_request" not in issue and owned(issue["user"],pins)
                and issue["repository_url"]=="https://api.github.com/repos/"+pins["repository"]
                and type(issue["body"]) is str and len(issue["body"])<=8192
                and issue["body"].encode("ascii")==PROPOSAL_MARKER.encode("ascii")+canonical(proposal),
                "PROJECT_ISSUE_UNVERIFIED")
        identity=request_identity(pins["repository_id"],issue["number"])
        branch="pilot/project-work-issue-"+str(issue["number"])
        marker="docs/work-pilot/issue-"+str(issue["number"])+".md"
        require(type(pull) is dict and integer(pull.get("number"),1,9999999)
                and pull["number"]!=issue["number"] and owned(pull["user"],pins)
                and pull["state"]=="open" and pull["draft"] is True
                and repo_identity(pull["head"]["repo"],pins) and repo_identity(pull["base"]["repo"],pins)
                and pull["head"]["ref"]==branch and pull["base"]["ref"]==pins["branch"]
                and pull["base"]["sha"]==pins["base_sha"] and hex40(pull["head"]["sha"])
                and pull["head"]["sha"]!=pins["base_sha"],"PROJECT_WORK_PR_UNVERIFIED")
        head=pull["head"]["sha"]
        require(type(work_commit) is dict and work_commit["sha"]==head
                and type(work_commit["parents"]) is list
                and [x["sha"] for x in work_commit["parents"]]==[pins["base_sha"]]
                and hex40(work_commit["commit"]["tree"]["sha"])
                and work_commit["commit"]["tree"]["sha"]!=pins["tree_sha"]
                and type(work_commit["files"]) is list and len(work_commit["files"])==1,
                "PROJECT_WORK_COMMIT_UNVERIFIED")
        f=work_commit["files"][0]
        require(type(f) is dict and f["filename"]==marker and f["status"]=="added"
                and type(f["deletions"]) is int and f["deletions"]==0 and integer(f["additions"],1,100)
                and "previous_filename" not in f and type(f["patch"]) is str
                and 0<len(f["patch"])<=4096,"PROJECT_WORK_MARKER_UNVERIFIED")
        binding={"schema":SCHEMA,**identity,"repository":pins["repository"],
                 "repository_id":pins["repository_id"],"issue":issue["number"],"work_pr":pull["number"],
                 "target_branch":pins["branch"],"base_sha":pins["base_sha"],"work_branch":branch,
                 "expected_head_sha":head,"expected_tree_sha":work_commit["commit"]["tree"]["sha"],
                 "allowed_test_file":pins["test_file"],"test_profile":pins["profile"],
                 "review_scope_sha256":reviewed["scope_sha256"],
                 "capsule_expectation":{"repository":pins["repository"],"repository_id":pins["repository_id"],
                   "head":head,"tree":work_commit["commit"]["tree"]["sha"],"test_file":pins["test_file"],
                   "expected_tests":reviewed["baseline_test_count"],"status":"NOT_BUILT_OR_VERIFIED"},
                 "ci_expectation":{"repository_id":pins["repository_id"],"work_pr":pull["number"],
                   "workflow_id":pins["workflow_id"],"path":pins["workflow"],"event":"pull_request",
                   "jobs":sorted(pins["jobs"]),"status":"NO_DELIVERY_OBSERVED"}}
    except (KeyError,TypeError,AttributeError,IndexError,UnicodeError):
        raise ContractRejected("PROJECT_BINDING_EVIDENCE_INVALID") from None
    return binding|{"scope_sha256":sha(binding),"decision":"PROJECT_BINDING_REVIEWED_NO_AUTHORITY",
                    "owner_registration":"NOT_SUPPORTED_FOR_PROJECT","execution_authorized":False,
                    "retry_authorized":False,"provider_dispatch":"NONE"}


def review_ci_identity(binding,*,original,delivered_head,run):
    """Future exact CI identity only; no completion or success proof."""
    try:
        require(type(binding) is dict and type(original) is dict and canonical(binding)==canonical(original)
                and binding.get("schema")==SCHEMA and binding.get("decision")=="PROJECT_BINDING_REVIEWED_NO_AUTHORITY"
                and binding.get("execution_authorized") is False and binding.get("retry_authorized") is False
                and binding.get("provider_dispatch")=="NONE"
                and binding.get("owner_registration")=="NOT_SUPPORTED_FOR_PROJECT","PROJECT_BINDING_CHANGED")
        raw={k:v for k,v in binding.items() if k not in
             {"scope_sha256","decision","owner_registration","execution_authorized","retry_authorized","provider_dispatch"}}
        require(binding.get("scope_sha256")==sha(raw),"PROJECT_BINDING_CHANGED")
        require(hex40(delivered_head) and delivered_head not in
                (binding["base_sha"],binding["expected_head_sha"]),"PROJECT_DELIVERY_HEAD_INVALID")
        ci=binding["ci_expectation"]
        require(type(run) is dict and integer(run["id"]) and integer(run["run_attempt"])
                and repo_identity(run["repository"],binding) and repo_identity(run["head_repository"],binding)
                and type(run["workflow_id"]) is int and run["workflow_id"]==ci["workflow_id"]
                and run["path"]==ci["path"] and run["event"]==ci["event"]
                and run["head_sha"]==delivered_head and run["head_branch"]==binding["work_branch"],
                "PROJECT_CI_IDENTITY_MISMATCH")
        matches=run["pull_requests"]
        require(type(matches) is list and len(matches)==1 and type(matches[0]["number"]) is int
                and matches[0]["number"]==binding["work_pr"] and matches[0]["head"]["sha"]==delivered_head
                and matches[0]["head"]["ref"]==binding["work_branch"]
                and matches[0]["base"]["sha"]==binding["base_sha"]
                and matches[0]["base"]["ref"]==binding["target_branch"]
                and type(matches[0]["head"]["repo"]["id"]) is int
                and type(matches[0]["base"]["repo"]["id"]) is int
                and matches[0]["head"]["repo"]["id"]==binding["repository_id"]
                and matches[0]["base"]["repo"]["id"]==binding["repository_id"],"PROJECT_CI_PR_MISMATCH")
    except ContractRejected:
        raise
    except (KeyError,TypeError,AttributeError,IndexError,ValueError,UnicodeError,OverflowError,RecursionError):
        raise ContractRejected("PROJECT_CI_EVIDENCE_INVALID") from None
    return {"decision":"PROJECT_CI_IDENTITY_ONLY","run":run["id"],"attempt":run["run_attempt"],
            "head":delivered_head,"scope_sha256":binding["scope_sha256"],
            "completion_authorized":False,"execution_authorized":False,"provider_dispatch":"NONE"}


MAX_OWNER_REVIEW_BYTES = 65536

def initial_evidence(proposal, *, pins, project_evidence, issue, pull, work_commit, work_files_complete):
    """Project only the public fields used by the independent initial review.

    The caller has already checked the authenticated snapshots. Do not retain
    arbitrary API metadata, issue comments, headers or author contact data.
    Historical snapshots are NOT fresh delivery evidence or a signed grant.
    """
    reviewed = review_binding(proposal, pins=pins, project_evidence=project_evidence, issue=issue,
                              pull=pull, work_commit=work_commit, work_files_complete=work_files_complete)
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
                    "disabled", "private") | {"owner": pick(e["repository"]["owner"], "id", "login")}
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
            "work_commit": wc, "work_files_complete": True,
        }
        # JSON round trip detaches mutable references from the caller.
        raw = canonical(result)
        require(len(raw) <= MAX_OWNER_REVIEW_BYTES - 8192, "PROJECT_INITIAL_EVIDENCE_TOO_LARGE")
        projected = json.loads(raw)
        require(canonical(review_binding(pins=pins, **projected)) == canonical(reviewed),
                "PROJECT_INITIAL_EVIDENCE_CHANGED")
        return projected
    except (KeyError, TypeError, AttributeError, IndexError, UnicodeError, OverflowError):
        raise ContractRejected("PROJECT_INITIAL_EVIDENCE_INVALID") from None


