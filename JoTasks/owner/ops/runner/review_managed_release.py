"""Read-only release evidence for the existing managed updater.

Never install, sign, issue a grant, or execute a candidate. The existing
operator/root boundary remains in force. GitHub observations and fixture
policy are not an independently protected production authorization.
"""
import base64
import hashlib
import json
import re
import subprocess
from pathlib import Path

if __package__:
    from . import review_managed_update as review
else:
    import review_managed_update as review

REPO = "jo-reference-owner/JoTasks"
REPOSITORY_ID = 990000000006
WORKFLOW_ID = 990000000002
WORKFLOW = ".github/workflows/regression.yml"
WORKFLOW_SHA256 = "addd4dda4cbe19d340214ce5fe41ec7dc513391094d5e6953752af53679e025e"
BRANCH = "integration/reference-fixture"
PR = 131
BASE = "f42325e22cc90b1a7c41dd4fff90d2d537195c94"
JOBS = {"regression (3.11)", "regression (3.13)"}
STEPS = (
    "Set up job",
    "Run actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
    "Run actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97",
    "Full regression including worker contracts",
    "Post Run actions/setup-python@5fda3b95a4ea91299a34e894583c3862153e4b97",
    "Post Run actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
    "Complete job",
)
need = review.need


def integer(n):
    return type(n) is int and 0 < n < 2**63


def repo_identity(value):
    return (type(value) is dict and value.get("id") == REPOSITORY_ID
            and value.get("full_name") == REPO)


def exact_pr(pr, head, *, number=PR, base=BASE, branch=BRANCH):
    need(pr["number"] == number and pr["state"] == "open" and pr["draft"] is True
         and pr["head"]["sha"] == head and pr["head"]["ref"] == branch
         and pr["base"]["sha"] == base
         and repo_identity(pr["head"]["repo"]) and repo_identity(pr["base"]["repo"]),
         "REMOTE_PR_DRIFT")


def blob_digest(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw,
                        usedforsecurity=False).hexdigest()


def verify_tree(commit, tree, report):
    need(commit["sha"] == report["target_head"]
         and [p["sha"] for p in commit["parents"]] == [report["previous_head"]],
         "DIRECT_PARENT_REQUIRED")
    need(tree["sha"] == commit["tree"]["sha"] and tree["truncated"] is False
         and type(tree["tree"]) is list and len(tree["tree"]) <= 4096,
         "REMOTE_TREE")
    seen, blobs = set(), {}
    for entry in tree["tree"]:
        path = entry["path"]
        review.relative(path)
        need(path not in seen, "REMOTE_DUPLICATE_PATH")
        seen.add(path)
        if entry["type"] == "tree":
            need(entry["mode"] == "040000", "REMOTE_MODE")
        else:
            need(entry["type"] == "blob" and entry["mode"] == "100644"
                 and type(entry["sha"]) is str and review.HEAD.fullmatch(entry["sha"]),
                 "REMOTE_MODE_OR_BLOB")
            blobs[path] = entry["sha"]
    need(blobs == report["owner_blob_ids"], "REMOTE_PAYLOAD_MISMATCH")
    return blobs


def verify_blob(blob, expected_id, expected_sha256):
    need(blob["sha"] == expected_id and blob["encoding"] == "base64"
         and type(blob["content"]) is str
         and len(blob["content"]) <= 2 * review.MAX_FILE
         and type(blob["size"]) is int and 0 <= blob["size"] <= review.MAX_FILE,
         "REMOTE_BLOB_METADATA")
    raw = base64.b64decode(blob["content"].replace("\n",""), validate=True)
    need(len(raw) == blob["size"] and blob_digest(raw) == expected_id
         and review.digest(raw) == expected_sha256, "REMOTE_BLOB_DIGEST")


def verify_ci(run, jobs, head, run_id, *, number=PR, branch=BRANCH):
    need(integer(run_id) and run["id"] == run_id and run["workflow_id"] == WORKFLOW_ID
         and run["path"] == WORKFLOW and run["name"] == "JoTasks regression"
         and run["event"] == "pull_request" and run["head_sha"] == head
         and run["head_branch"] == branch
         and repo_identity(run["repository"]) and repo_identity(run["head_repository"])
         and run["status"] == "completed" and run["conclusion"] == "success"
         and integer(run["run_attempt"])
         and [p["number"] for p in run["pull_requests"]] == [number], "REMOTE_CI_RUN")
    need(jobs["total_count"] == 2 and type(jobs["jobs"]) is list
         and len(jobs["jobs"]) == 2, "REMOTE_CI_JOB_COUNT")
    names, ids = set(), set()
    for j in jobs["jobs"]:
        need(j["name"] in JOBS and j["name"] not in names and integer(j["id"])
             and j["id"] not in ids and j["run_id"] == run_id
             and j["run_attempt"] == run["run_attempt"] and j["head_sha"] == head
             and j["status"] == "completed" and j["conclusion"] == "success"
             and j["labels"] == ["ubuntu-24.04"], "REMOTE_CI_JOB")
        steps = j["steps"]
        need(type(steps) is list and tuple(s["name"] for s in steps) == STEPS
             and all(s["status"] == "completed" and s["conclusion"] == "success"
                     for s in steps), "REMOTE_CI_STEPS")
        names.add(j["name"])
        ids.add(j["id"])
    need(names == JOBS, "REMOTE_CI_MATRIX")
    return dict(run_id=run_id, run_attempt=run["run_attempt"], job_ids=sorted(ids),
                workflow_sha256=WORKFLOW_SHA256)


def checked_out_head(raw):
    """Bounded checkout evidence from the pinned action's job log.

    Logs are supplementary provenance, not a signature or authorization.
    Require one exact checkout log marker and the next line's full SHA.
    """
    need(type(raw) is str and 0 < len(raw) <= 16 * 1024 * 1024, "CI_LOG_SIZE")
    lines = raw.splitlines()
    marker = re.compile(r"^[0-9T:.Z-]+ \[command\]/usr/bin/git log -1 --format=%H$")
    indexes = [i for i,line in enumerate(lines) if marker.fullmatch(line)]
    need(len(indexes)==1 and indexes[0]+1<len(lines), "CI_CHECKOUT_LOG")
    m = re.fullmatch(r"[0-9T:.Z-]+ ([0-9a-f]{40})", lines[indexes[0]+1])
    need(m is not None, "CI_CHECKOUT_SHA")
    return m.group(1)


def check_remote(report, run_id, get, get_logs):
    """Fixed repository/PR/workflow; supplied transport is read-only.

    This is evidence, not an installer or root-side authority. A later
    protected updater must collect fresh evidence itself at cutover.
    """
    need(report["status"] == "PROVIDER_PATCH_CANDIDATE"
         and report["target_pr_number"] == PR and report["target_pr_base_sha"] == BASE
         and report["transaction_matches"] is True and report["install_authorized"] is False
         and not report["changed_root_files"]
         and 0 < len(report["changed_owner_files"]) <= len(review.PROVIDER_FILES)
         and set(report["changed_owner_files"]) <= review.PROVIDER_FILES,
         "CANDIDATE_SCOPE")
    return check_exact_release(report,run_id,get,get_logs,number=PR,base=BASE,branch=BRANCH)


def check_current_release(report,run_id,get,get_logs):
    """Reusable evidence for a direct, owner-only successor.

    Broader changes stay ATTENDED_REVIEW_REQUIRED, not eligible for the
    old narrow signed fixture. No branch name, PR, CI or digest grants
    execution or independent release authority.
    """
    need(report["status"] in ("PROVIDER_PATCH_CANDIDATE","WIDER_APPLICATION_REVIEW","SOURCE_LAYOUT_REVIEW")
         and report["transaction_matches"] is True and report["install_authorized"] is False
         and not report["changed_root_files"] and bool(report["changed_owner_files"])
         and integer(report["target_pr_number"])
         and report["target_pr_base_sha"]==report["previous_head"]
         and review.HEAD.fullmatch(report["previous_head"]),
         "CURRENT_RELEASE_SCOPE")
    number=report["target_pr_number"];base=report["previous_head"];head=report["target_head"]
    pr=get("repos/"+REPO+"/pulls/"+str(number))
    branch=pr["head"]["ref"]
    need(type(branch) is str and 0<len(branch)<=180 and
         re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]*",branch) and
         all(x not in ("",".","..") and not x.startswith(".") for x in branch.split("/")),
         "REMOTE_BRANCH")
    exact_pr(pr,head,number=number,base=base,branch=branch)
    result=check_exact_release(report,run_id,get,get_logs,number=number,base=base,branch=branch)
    # This is explicitly separate from the old signed fixture evidence.
    return result|{"schema":"jotasks-current-release-evidence-v1",
                   "release_decision":"ATTENDED_REVIEW_REQUIRED"}


def check_exact_release(report,run_id,get,get_logs,*,number,base,branch):
    need(integer(run_id), "CI_RUN_ID")
    head = report["target_head"]
    need(type(head) is str and review.HEAD.fullmatch(head), "TARGET")
    prefix = "repos/" + REPO
    exact_pr(get(prefix + "/pulls/" + str(number)), head,number=number,base=base,branch=branch)
    c = get(prefix + "/git/commits/" + head)
    tree_id = c["tree"]["sha"]
    need(type(tree_id) is str and review.HEAD.fullmatch(tree_id), "REMOTE_TREE_ID")
    blobs = verify_tree(c, get(prefix + "/git/trees/" + tree_id + "?recursive=1"), report)
    need(report["owner_sha256"].get(WORKFLOW) == WORKFLOW_SHA256, "WORKFLOW_PIN")
    # SHA-256 compare the real changed blob contents and the pinned workflow;
    # all remaining files matched the installed SHA-256 tree in the classifier.
    for path in sorted((set(report["changed_owner_files"]) & set(blobs)) | {WORKFLOW}):
        oid = blobs[path]
        verify_blob(get(prefix + "/git/blobs/" + oid), oid, report["owner_sha256"][path])
    run_path = prefix + "/actions/runs/" + str(run_id)
    run = get(run_path)
    need(integer(run["run_attempt"]), "CI_ATTEMPT")
    ci = verify_ci(run, get(run_path + "/attempts/" + str(run["run_attempt"])
                            + "/jobs?per_page=100"), head, run_id,number=number,branch=branch)
    if base==report["previous_head"]:
        # For a current direct successor, require the exact PR association
        # including the source and base revisions, not just its number.
        associated=run["pull_requests"][0]
        need(associated.get("head",{}).get("sha")==head
             and associated.get("head",{}).get("ref")==branch
             and associated.get("head",{}).get("repo",{}).get("id")==REPOSITORY_ID
             and associated.get("base",{}).get("sha")==base
             and associated.get("base",{}).get("repo",{}).get("id")==REPOSITORY_ID,
             "REMOTE_CI_PR_BINDING")
    checked = [checked_out_head(get_logs(job)) for job in ci["job_ids"]]
    need(len(set(checked)) == 1, "CI_CHECKOUT_DRIFT")
    tested = checked[0]
    if tested != head:
        # pull_request checkout normally uses GitHub's synthetic merge commit.
        # Do not silently equate a green PR head with identical tested content.
        merge = get(prefix + "/git/commits/" + tested)
        need(merge["sha"] == tested
             and [p["sha"] for p in merge["parents"]] == [base, head]
             and merge["tree"]["sha"] == tree_id, "CI_TESTED_TREE_MISMATCH")
    ci["tested_commit"] = tested
    ci["tested_tree"] = tree_id
    # Detect a superseded head or rerun across the observations.
    exact_pr(get(prefix + "/pulls/" + str(number)), head,number=number,base=base,branch=branch)
    again = get(run_path)
    need(all(again[k] == run[k] for k in ("head_sha","run_attempt","status","conclusion",
                                        "updated_at")), "CI_CHANGED_DURING_REVIEW")
    return dict(schema="jotasks-managed-release-evidence-v1", repository_id=REPOSITORY_ID,
                pr=number, base=base, previous_head=report["previous_head"], target_head=head,
                package_content_sha256=report["package_content_sha256"], tree_sha=tree_id,
                changed_owner_files=sorted(report["changed_owner_files"]), ci=ci,
                install_authorized=False, root_private_claims_verified=False,
                hardware_action="NONE")


def gh_get(path):
    # Existing unprivileged read-only GitHub CLI access only.
    raw = subprocess.check_output(["/usr/bin/gh","api","--hostname","github.com",path],
                                  timeout=25)
    need(len(raw) <= 16 * 1024 * 1024, "REMOTE_RESPONSE_LIMIT")
    return json.loads(raw, object_pairs_hook=review.unique)


def gh_logs(job_id):
    need(integer(job_id), "CI_JOB_ID")
    raw = subprocess.check_output(["/usr/bin/gh","api","--hostname","github.com",
                                   "repos/"+REPO+"/actions/jobs/"+str(job_id)+"/logs"],
                                  timeout=25)
    need(len(raw) <= 16 * 1024 * 1024, "CI_LOG_SIZE")
    return raw.decode("utf-8",errors="strict")


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--current",action="store_true",help="verify a direct current successor; no install authority")
    args = parser.parse_args()
    owner = Path("/opt/jotasks-managed/owner").resolve(strict=True)
    report = review.review_package(args.package.resolve(strict=True), owner,
                                   Path("/usr/local/lib/jotasks-runner"))
    result = (check_current_release if args.current else check_remote)(report,args.run_id,gh_get,gh_logs)
    # Repeat byte validation after remote reads; never trust a writable package
    # to stay unchanged just because the previous review succeeded.
    again = review.review_package(args.package.resolve(strict=True),
                                  Path("/opt/jotasks-managed/owner").resolve(strict=True),
                                  Path("/usr/local/lib/jotasks-runner"))
    need(again == report, "PACKAGE_CHANGED_DURING_REVIEW")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
