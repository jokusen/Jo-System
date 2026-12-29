"""Non-authorizing exact project delivery/CI evidence review.

All snapshots must be independently acquired by the trusted owner. This
module neither obtains execution authority nor mutates any owner record.
"""
from . import project_work_binding as b
from JoControl import software_change_contract as contract
from .work_source_preflight import git_hash, tree_hash, valid_path, CapsuleScope, validate_project_tree
from .project_scope_review import validate_pins, sha, integer


def require(ok, code):
    b.require(ok, code)


def _tree(snapshot, expected):
    require(type(snapshot) is dict and snapshot["sha"] == expected
            and snapshot["truncated"] is False
            and type(snapshot["tree"]) is list and 0 < len(snapshot["tree"]) <= 1500,
            "PROJECT_DELIVERY_TREE_UNVERIFIED")
    entries, seen, directories = {}, set(), {}
    for item in snapshot["tree"]:
        path = item["path"]
        require(valid_path(path) and path not in seen,
                "PROJECT_DELIVERY_TREE_UNVERIFIED")
        seen.add(path)
        require(b.hex40(item["sha"]), "PROJECT_DELIVERY_TREE_UNVERIFIED")
        if item["type"] == "tree":
            require(item["mode"] == "040000", "PROJECT_DELIVERY_TREE_UNVERIFIED")
            directories[path] = item["sha"]
            continue
        require(item["type"] == "blob" and item["mode"] in ("100644", "100755")
                and type(item["size"]) is int and 0 <= item["size"] <= 16*1024*1024,
                "PROJECT_DELIVERY_TREE_UNVERIFIED")
        entries[path] = dict(path=path, mode=item["mode"], size=item["size"], blob=item["sha"])
    require(sum(x["size"] for x in entries.values()) <= 16*1024*1024,
            "PROJECT_DELIVERY_TREE_UNVERIFIED")
    expected_dirs = {"/".join(path.split("/")[:i]) for path in entries
                     for i in range(1,len(path.split("/")))}
    require(set(directories) == expected_dirs,
            "PROJECT_DELIVERY_TREE_UNVERIFIED")
    for path, digest in directories.items():
        prefix = path + "/"
        nested = [x | {"path":p[len(prefix):]} for p,x in entries.items() if p.startswith(prefix)]
        require(tree_hash(nested) == digest, "PROJECT_DELIVERY_TREE_UNVERIFIED")
    require(tree_hash(list(entries.values())) == expected, "PROJECT_DELIVERY_TREE_UNVERIFIED")
    return entries


def _pull(binding, pull):
    require(type(pull) is dict and type(pull["number"]) is int
            and pull["number"] == binding["work_pr"]
            and pull["state"] == "open" and pull["draft"] is True
            and b.repo_identity(pull["head"]["repo"], binding)
            and b.repo_identity(pull["base"]["repo"], binding)
            and pull["base"]["ref"] == binding["target_branch"]
            and pull["base"]["sha"] == binding["base_sha"]
            and pull["head"]["ref"] == binding["work_branch"]
            and b.hex40(pull["head"]["sha"]), "PROJECT_DELIVERY_PR_CHANGED")
    return pull["head"]["sha"]


def _runs(binding, original, head, page):
    require(type(page) is dict and type(page["total_count"]) is int
            and 0 <= page["total_count"] <= 50
            and type(page["workflow_runs"]) is list
            and len(page["workflow_runs"]) == page["total_count"],
            "PROJECT_CI_LIST_INCOMPLETE")
    observations = {}
    for run in page["workflow_runs"]:
        # For this single-workflow reviewed profile ambiguity is blocked;
        # never silently discard an unresolved run or use an older green run.
        identity = b.review_ci_identity(binding, original=original,
                                       delivered_head=head, run=run)
        status, conclusion = run["status"], run["conclusion"]
        require(type(status) is str and status in ("queued","in_progress","completed",
                    "waiting","requested","pending")
                and (type(conclusion) is str and bool(conclusion) if status == "completed"
                     else conclusion is None)
                and identity["run"] not in observations, "PROJECT_CI_LIST_AMBIGUOUS")
        observations[identity["run"]] = (identity["attempt"],status,conclusion)
    return observations


def _green_jobs(pins, head, run, page):
    expected = pins['jobs']
    require(type(page) is dict and type(page["total_count"]) is int
            and page["total_count"] == len(expected) and type(page["jobs"]) is list
            and len(page["jobs"]) == len(expected), "PROJECT_CI_JOBS_INCOMPLETE")
    names, ids = set(), set()
    for job in page["jobs"]:
        name = job["name"]
        require(name in expected and name not in names
                and type(job["id"]) is int and job["id"] > 0 and job["id"] not in ids
                and type(job["run_id"]) is int and job["run_id"] == run["id"]
                and type(job["run_attempt"]) is int and job["run_attempt"] == run["run_attempt"]
                and job["head_sha"] == head and job["runner_group_name"] == expected[name]["runner_group"]
                and job["labels"] == expected[name]["labels"]
                and job["status"] == "completed" and job["conclusion"] == "success",
                "PROJECT_CI_JOBS_UNVERIFIED")
        steps = job["steps"]
        require(type(steps) is list and 1 <= len(steps) <= 256
                and all(type(s) is dict and s.get("status") == "completed"
                        and s.get("conclusion") == "success"
                        and type(s.get("name")) is str for s in steps),
                "PROJECT_CI_STEPS_UNVERIFIED")
        step_names = [s["name"] for s in steps]
        require(all(step_names.count(s)==1 for s in expected[name]["steps"]),
                "PROJECT_CI_STEPS_UNVERIFIED")
        names.add(name); ids.add(job["id"])
    require(names == set(expected), "PROJECT_CI_JOBS_UNVERIFIED")


def review_delivery(binding, *, original, pins, baseline_ci_run, baseline_ci_attempt, pull_before, pull_after, base_before,
                    base_after, commit, tree_before, tree_after, old_test, new_test,
                    runs_before, runs_after, run=None, jobs=None):
    """Observe exact scoped delivery and newest CI, without a completion grant.

    Original is regenerated from trusted immutable initial review evidence,
    not caller-supplied PR instructions. Live reads, approvals, native
    isolation and a CAS owner completion transaction remain separate gates.
    """
    try:
        require(type(binding) is dict and b.canonical(binding)==b.canonical(original)
                and binding["schema"]==b.SCHEMA
                and binding["execution_authorized"] is False
                and binding["retry_authorized"] is False
                and binding["provider_dispatch"] == "NONE"
                and binding["owner_registration"] == "NOT_SUPPORTED_FOR_PROJECT",
                "PROJECT_BINDING_CHANGED")
        p = validate_pins(pins)
        require(integer(baseline_ci_run) and integer(baseline_ci_attempt)
                and binding["review_scope_sha256"] == sha(p | {
                    "baseline_ci_run": baseline_ci_run, "baseline_ci_attempt": baseline_ci_attempt})
                and binding["repository"] == p["repository"]
                and binding["repository_id"] == p["repository_id"]
                and binding["target_branch"] == p["branch"]
                and binding["base_sha"] == p["base_sha"]
                and binding["allowed_test_file"] == p["test_file"]
                and binding["test_profile"] == p["profile"]
                and binding["scope_sha256"] == sha({k:v for k,v in binding.items() if k not in
                    {"scope_sha256","decision","owner_registration","execution_authorized",
                     "retry_authorized","provider_dispatch"}})
                and binding["decision"] == "PROJECT_BINDING_REVIEWED_NO_AUTHORITY",
                "PROJECT_BINDING_CHANGED")
        for branch in (base_before,base_after):
            require(branch["name"]==binding["target_branch"]
                    and branch["commit"]["sha"]==binding["base_sha"],"PROJECT_BASE_CHANGED")
        head = _pull(binding,pull_before)
        require(head == _pull(binding,pull_after)
                and head not in (binding["base_sha"],binding["expected_head_sha"]),
                "PROJECT_DELIVERY_PR_CHANGED")
        message = commit["commit"]["message"]
        require(type(message) is str and len(message)<=32768
                and commit["sha"]==head
                and [x["sha"] for x in commit["parents"]]==[binding["expected_head_sha"]]
                and [x for x in message.splitlines() if x.startswith("JoTasks-Request:")]
                      == ["JoTasks-Request: "+binding["request_id"]]
                and [x for x in message.splitlines() if x.startswith("JoTasks-Scope:")]
                      == ["JoTasks-Scope: "+binding["scope_sha256"]]
                and type(commit["files"]) is list and len(commit["files"])==1,
                "PROJECT_DELIVERY_COMMIT_UNVERIFIED")
        allowed = binding["allowed_test_file"]
        f=commit["files"][0]
        require(f["filename"]==allowed and f["status"]=="modified"
                and type(f["additions"]) is int and f["additions"]>0
                and type(f["deletions"]) is int and f["deletions"]==0
                and "previous_filename" not in f,"PROJECT_DELIVERY_SCOPE_MISMATCH")
        before=_tree(tree_before,binding["expected_tree_sha"])
        try:
            validate_project_tree(CapsuleScope(repository=p["repository"],
                required_paths=tuple(p["reviewed_files"]), repository_id=p["repository_id"],
                issue=binding["issue"], base_head=p["base_sha"], base_tree=p["tree_sha"]),
                binding["expected_head_sha"], binding["expected_tree_sha"], list(before.values()))
        except ValueError:
            raise contract.ContractRejected("PROJECT_DELIVERY_BASE_TREE_CHANGED") from None
        require(all(before[path]["mode"] == "100644" and
                    before[path]["blob"] == spec["git_blob"] and
                    before[path]["size"] == spec["size"]
                    for path,spec in p["reviewed_files"].items()),
                "PROJECT_DELIVERY_BASE_TREE_CHANGED")
        after=_tree(tree_after,commit["commit"]["tree"]["sha"])
        require(set(before)==set(after) and allowed in before
                and {p for p in before if before[p]!=after[p]}=={allowed}
                and before[allowed]["mode"]==after[allowed]["mode"],
                "PROJECT_DELIVERY_SCOPE_MISMATCH")
        for raw, entry in ((old_test,before[allowed]),(new_test,after[allowed])):
            require(type(raw) is bytes and len(raw)==entry["size"]
                    and git_hash("blob",raw)==entry["blob"],
                    "PROJECT_DELIVERY_BYTES_MISMATCH")
        require(f["sha"]==after[allowed]["blob"],"PROJECT_DELIVERY_BYTES_MISMATCH")
        old_lines=old_test.splitlines(keepends=True)
        new_lines=new_test.splitlines(keepends=True)
        cursor=0
        for line in new_lines:
            if cursor < len(old_lines) and line==old_lines[cursor]:
                cursor+=1
        require(cursor==len(old_lines) and len(new_lines)-len(old_lines)==f["additions"],
                "PROJECT_DELIVERY_NOT_ADDITIONS_ONLY")
        first=_runs(binding,original,head,runs_before)
        second=_runs(binding,original,head,runs_after)
        require(first==second,"PROJECT_CI_SNAPSHOT_CHANGED")
        if not first:
            require(run is None and jobs is None,"PROJECT_CI_LIST_INCOMPLETE")
            ci="pending"; run_id=None; attempt=None
        else:
            proof=b.review_ci_identity(binding,original=original,delivered_head=head,run=run)
            run_id, attempt=proof["run"],proof["attempt"]
            require(run_id==max(first)
                    and first[run_id]==(attempt,run["status"],run["conclusion"]),
                    "PROJECT_CI_NOT_LATEST")
            ci="pending" if run["status"]!="completed" else (
                "passed" if run["conclusion"]=="success" else "failed")
            if ci=="passed":
                _green_jobs(p,head,run,jobs)
        return {"schema":"jocontrol-project-delivery-review-v1",
                "decision":"PROJECT_DELIVERY_EVIDENCE_ONLY",
                "repository_id":binding["repository_id"],"request_id":binding["request_id"],
                "scope_sha256":binding["scope_sha256"],"work_pr":binding["work_pr"],
                "parent":binding["expected_head_sha"],"head":head,
                "tree":tree_after["sha"],"test_file":allowed,
                "run":run_id,"attempt":attempt,"ci":ci,
                "completion_authorized":False,"execution_authorized":False,
                "native_isolation":"NOT_VERIFIED","provider_dispatch":"NONE"}
    except contract.ContractRejected:
        raise
    except (KeyError,TypeError,AttributeError,IndexError,ValueError,RecursionError,OverflowError):
        raise contract.ContractRejected("PROJECT_DELIVERY_EVIDENCE_INVALID") from None
