"""Existing cross-project fixed-test scope review, with explicit trusted pins.

No GitHub client, owner write, provider, source execution or approval. The
caller independently reads authentic repository, branch, commit and CI data
and supplies the separately reviewed baseline configuration.
"""
from __future__ import annotations

import hashlib
import json
import re
from JoControl.software_change_contract import ContractRejected,_validate_path
from .work_source_preflight import tree_hash,valid_path,HEX40,HEX64,_REPO

_FIELDS={"repository","repository_id","owner_id","owner_login","branch","base_sha","tree_sha",
         "workflow_id","workflow","test_file","profile","tree_entries","baseline_test_count",
         "reviewed_files","jobs"}


def require(ok,code):
    if not ok:
        raise ContractRejected(code)


def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode("ascii")


def sha(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def integer(value,minimum=1,maximum=10**18):
    return type(value) is int and minimum<=value<=maximum


def hex40(value):
    return type(value) is str and HEX40.fullmatch(value) is not None


def label(value,maximum=128):
    return type(value) is str and 0<len(value)<=maximum and value.isprintable()


def validate_pins(pins):
    require(type(pins) is dict and pins.keys()==_FIELDS,"PROJECT_PINS_FORMAT")
    repo=pins["repository"]
    require(type(repo) is str and _REPO.fullmatch(repo) and repo.split("/")[1] not in (".","..")
            and integer(pins["repository_id"]) and integer(pins["owner_id"])
            and type(pins["owner_login"]) is str
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}",pins["owner_login"])
            and label(pins["branch"],200) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}",pins["branch"])
            and ".." not in pins["branch"] and "//" not in pins["branch"]
            and hex40(pins["base_sha"]) and hex40(pins["tree_sha"])
            and integer(pins["workflow_id"])
            and valid_path(pins["workflow"]) and pins["workflow"].startswith(".github/workflows/")
            and pins["workflow"].endswith((".yml",".yaml"))
            and label(pins["profile"]) and integer(pins["tree_entries"],1,3000)
            and integer(pins["baseline_test_count"],1,100_000),"PROJECT_PINS_FORMAT")
    _validate_path(pins["test_file"],"tests")
    files=pins["reviewed_files"]
    require(type(files) is dict and 1<=len(files)<=1498
            and {pins["workflow"],pins["test_file"]}<=files.keys(),"PROJECT_PINNED_FILES")
    for path,spec in files.items():
        require(valid_path(path) and type(spec) is dict and set(spec)=={"git_blob","size"}
                and hex40(spec["git_blob"]) and integer(spec["size"],0,16*1024*1024),
                "PROJECT_PINNED_FILES")
    jobs=pins["jobs"]
    require(type(jobs) is dict and 1<=len(jobs)<=16,"PROJECT_PINNED_JOBS")
    for name,spec in jobs.items():
        require(label(name) and type(spec) is dict and set(spec)=={"runner_group","labels","steps"}
                and label(spec["runner_group"]),"PROJECT_PINNED_JOBS")
        for key in ("labels","steps"):
            values=spec[key]
            require(type(values) is list and 1<=len(values)<=128 and all(label(v) for v in values)
                    and len(values)==len(set(values)),"PROJECT_PINNED_JOBS")
    return json.loads(canonical(pins))


def _verified_tree(tree,p):
    require(type(tree) is dict and tree.get("sha")==p["tree_sha"] and tree.get("truncated") is False
            and type(tree.get("tree")) is list and len(tree["tree"])==p["tree_entries"],
            "PROJECT_TREE_UNVERIFIED")
    entries={}
    for entry in tree["tree"]:
        require(type(entry) is dict and valid_path(entry.get("path")) and entry["path"] not in entries
                and hex40(entry.get("sha")),"PROJECT_TREE_UNVERIFIED")
        entries[entry["path"]]=entry
    for path,spec in p["reviewed_files"].items():
        entry=entries.get(path,{})
        require(entry.get("type")=="blob" and entry.get("mode")=="100644"
                and entry.get("sha")==spec["git_blob"] and type(entry.get("size")) is int
                and entry["size"]==spec["size"],"PROJECT_REVIEWED_FILE_CHANGED")
    blobs=[]
    directory_entries={}
    for path,entry in entries.items():
        if entry.get("type")=="blob":
            require(entry.get("mode") in ("100644","100755") and integer(entry.get("size"),0,16*1024*1024),
                    "PROJECT_TREE_UNVERIFIED")
            blobs.append({"path":path,"mode":entry["mode"],"blob":entry["sha"]})
        elif entry.get("type")=="tree":
            require(entry.get("mode")=="040000","PROJECT_TREE_UNVERIFIED")
            directory_entries[path]=entry["sha"]
        else:
            require(False,"PROJECT_TREE_UNVERIFIED")
    directories={prefix for b in blobs for prefix in
                 ("/".join(b["path"].split("/")[:i]) for i in range(1,len(b["path"].split("/"))))}
    require(set(directory_entries)==directories,"PROJECT_TREE_UNVERIFIED")
    try:
        require(tree_hash(blobs)==p["tree_sha"],"PROJECT_TREE_UNVERIFIED")
        for path,expected in directory_entries.items():
            items=[dict(b,path=b["path"][len(path)+1:]) for b in blobs if b["path"].startswith(path+"/")]
            require(tree_hash(items)==expected,"PROJECT_TREE_UNVERIFIED")
    except ValueError as exc:
        raise ContractRejected("PROJECT_TREE_UNVERIFIED") from exc


def review_project_test_scope(proposal,*,pins,repository,branch_before,commit,tree,ci,jobs,branch_after):
    """Review one fixed test scope against exact current and historical GETs."""
    p=validate_pins(pins)
    require(type(proposal) is dict and set(proposal)=={
        "repository","repository_id","base_sha","intent","paths","test_profile"},"SCHEMA_INVALID")
    require(proposal["repository"]==p["repository"] and type(proposal["repository_id"]) is int
            and proposal["repository_id"]==p["repository_id"],"REPOSITORY_NOT_ALLOWED")
    require(proposal["base_sha"]==p["base_sha"],"PROJECT_SOURCE_REVIEW_REQUIRED")
    require(proposal["intent"]=="test_only" and proposal["paths"]==[p["test_file"]]
            and proposal["test_profile"]==p["profile"],"PROJECT_SCOPE_NOT_ALLOWED")
    try:
        require(type(repository) is dict and repository["full_name"]==p["repository"]
                and type(repository["id"]) is int and repository["id"]==p["repository_id"]
                and type(repository["owner"]["id"]) is int and repository["owner"]["id"]==p["owner_id"]
                and repository["owner"].get("login")==p["owner_login"]
                and repository["default_branch"]==p["branch"] and repository["archived"] is False
                and repository["disabled"] is False and repository["private"] is False,
                "PROJECT_REPOSITORY_UNVERIFIED")
        for branch in (branch_before,branch_after):
            require(type(branch) is dict and branch["name"]==p["branch"]
                    and branch["commit"]["sha"]==p["base_sha"],"PROJECT_BASE_CHANGED")
        require(type(commit) is dict and commit["sha"]==p["base_sha"]
                and commit["commit"]["tree"]["sha"]==p["tree_sha"],"PROJECT_COMMIT_UNVERIFIED")
        _verified_tree(tree,p)
        require(type(ci) is dict and integer(ci["id"])
                and type(ci["repository"]["id"]) is int and ci["repository"]["id"]==p["repository_id"]
                and type(ci["head_repository"]["id"]) is int and ci["head_repository"]["id"]==p["repository_id"]
                and ci["head_sha"]==p["base_sha"] and ci["head_branch"]==p["branch"]
                and type(ci["workflow_id"]) is int and ci["workflow_id"]==p["workflow_id"]
                and ci["path"]==p["workflow"] and ci["event"]=="push"
                and ci["status"]=="completed" and ci["conclusion"]=="success"
                and integer(ci["run_attempt"]),"PROJECT_BASELINE_CI_UNVERIFIED")
        require(type(jobs) is list and len(jobs)==len(p["jobs"])
                and all(type(job) is dict and type(job.get("name")) is str for job in jobs)
                and {job["name"] for job in jobs}==set(p["jobs"]),"PROJECT_BASELINE_JOBS_UNVERIFIED")
        seen=set()
        for job in jobs:
            name=job["name"]; expected=p["jobs"][name]
            require(name not in seen and type(job["run_id"]) is int and job["run_id"]==ci["id"]
                    and type(job["run_attempt"]) is int and job["run_attempt"]==ci["run_attempt"]
                    and job["runner_group_name"]==expected["runner_group"] and job["labels"]==expected["labels"]
                    and job["head_sha"]==p["base_sha"] and job["status"]=="completed"
                    and job["conclusion"]=="success","PROJECT_BASELINE_JOBS_UNVERIFIED")
            steps=job["steps"]
            require(type(steps) is list and 1<=len(steps)<=256 and
                    all(type(step) is dict and label(step.get("name")) and step.get("status")=="completed"
                        and step.get("conclusion")=="success" for step in steps),"PROJECT_BASELINE_STEPS_UNVERIFIED")
            names=[step["name"] for step in steps]
            require(all(names.count(step)==1 for step in expected["steps"]),"PROJECT_BASELINE_STEPS_UNVERIFIED")
            seen.add(name)
    except (KeyError,TypeError,AttributeError,IndexError):
        raise ContractRejected("PROJECT_EVIDENCE_INVALID") from None
    reviewed=p|{"baseline_ci_run":ci["id"],"baseline_ci_attempt":ci["run_attempt"]}
    return {"schema":"jocontrol-cross-project-scope-review-v1","mode":"review_only",
            "decision":"PROJECT_SCOPE_REVIEWED_NO_AUTHORITY","scope_sha256":sha(reviewed),
            "pins":reviewed,"baseline_test_count":p["baseline_test_count"],
            "baseline_status":"HISTORICAL_EXACT_BASE_CI_VERIFIED","native_isolation":"NOT_VERIFIED",
            "owner_registration":"NOT_SUPPORTED_FOR_PROJECT","execution_authorized":False,
            "retry_authorized":False,"provider_dispatch":"NONE","hardware_action":"NONE",
            "production_deployment":"NONE","deletion_authority":False}
