"""Fixed read-only JoData evidence acquisition; never a GitHub writer."""
import json
import re
import subprocess

import project_work_binding as binding
import software_change_contract as contract

REPO = "jo-reference-owner/JoData"
BASELINE_RUN = 51747393467
NUMBER = re.compile(r"[1-9][0-9]{0,6}\Z", re.ASCII)


def numbers(fields, *, confirm=False):
    expected = {"issue", "pr"} | ({"scope_sha256", "scope_ack"} if confirm else set())
    binding.require(type(fields) is dict and set(fields) == expected
                    and all(type(fields[k]) is str and NUMBER.fullmatch(fields[k])
                            for k in ("issue", "pr")), "PROJECT_FORM_INVALID")
    issue, pr = int(fields["issue"]), int(fields["pr"])
    binding.require(issue != pr, "PROJECT_FORM_INVALID")
    if confirm:
        binding.require(fields["scope_ack"] == "on"
                        and type(fields["scope_sha256"]) is str
                        and re.fullmatch(r"[a-f0-9]{64}", fields["scope_sha256"]),
                        "PROJECT_SCOPE_ACK_MISMATCH")
    return issue, pr


def _reader(transport):
    def read(endpoint):
        try:
            r = transport(["gh", "api", "--hostname", "github.com", "--method", "GET",
                           "repos/" + REPO + endpoint],
                          text=True, capture_output=True, timeout=6, check=False)
            if r.returncode != 0 or len(r.stdout) > 2 * 1024 * 1024:
                raise OSError("Project read unavailable")
            def unique(pairs):
                obj = dict(pairs)
                if len(obj) != len(pairs):
                    raise ValueError("Duplicate JSON key")
                return obj
            return json.loads(r.stdout, object_pairs_hook=unique)
        except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
            raise OSError("PROJECT_EVIDENCE_UNAVAILABLE") from None
    return read


def read_review(issue, pr, *, transport=subprocess.run):
    """Only numeric issue/PR input. All other targets are reviewed constants."""
    binding.require(type(issue) is int and type(pr) is int
                    and 1 <= issue <= 9999999 and 1 <= pr <= 9999999
                    and issue != pr, "PROJECT_FORM_INVALID")
    p = contract.JODATA_REVIEW
    read = _reader(transport)

    before = read("/branches/main")
    repository = read("")
    commit = read("/commits/" + p["base_sha"])
    tree = read("/git/trees/" + p["tree_sha"] + "?recursive=1")
    ci = read("/actions/runs/" + str(BASELINE_RUN))
    binding.require(type(ci) is dict and ci.get("id") == BASELINE_RUN
                    and type(ci.get("run_attempt")) is int
                    and 1 <= ci["run_attempt"] <= 9999, "PROJECT_BASELINE_CI_UNVERIFIED")
    jobs = read("/actions/runs/" + str(BASELINE_RUN) + "/attempts/" +
                str(ci["run_attempt"]) + "/jobs?per_page=100&page=1")
    binding.require(type(jobs) is dict and jobs.get("total_count") == 2
                    and type(jobs.get("jobs")) is list and len(jobs["jobs"]) == 2,
                    "PROJECT_BASELINE_JOBS_UNVERIFIED")
    item = read("/issues/" + str(issue))
    pull = read("/pulls/" + str(pr))
    binding.require(type(item) is dict and item.get("number") == issue
                    and type(pull) is dict and pull.get("number") == pr,
                    "PROJECT_REQUEST_MISMATCH")
    try:
        head = pull["head"]["sha"]
    except (KeyError, TypeError):
        raise contract.ContractRejected("PROJECT_WORK_PR_UNVERIFIED") from None
    binding.require(binding.hex40(head), "PROJECT_WORK_PR_UNVERIFIED")
    work_commit = read("/commits/" + head)
    binding.require(read("/issues/" + str(issue)) == item
                    and read("/pulls/" + str(pr)) == pull,
                    "PROJECT_SNAPSHOT_CHANGED")
    after = read("/branches/main")
    evidence = dict(repository=repository, branch_before=before, commit=commit,
                    tree=tree, ci=ci, jobs=jobs["jobs"], branch_after=after)
    proposal = dict(repository=p["repository"], repository_id=p["repository_id"],
                    base_sha=p["base_sha"], intent="test_only", paths=[p["test_file"]],
                    test_profile=p["profile"])
    args = dict(project_evidence=evidence, issue=item, pull=pull, work_commit=work_commit)
    reviewed = binding.review_binding(proposal, **args)
    return proposal, args, reviewed


def read_registered_delivery(conn, job_id, *, transport=subprocess.run):
    """Read-only observation of one existing owner record. Never finish a job.

    A read transaction is not held over remote calls. Compare the exact
    original row again at the end; the future writer still needs its own
    CAS and separate execution/approval gates.
    """
    import base64
    import binascii
    import project_delivery_review as delivery
    import jocontrol_handoff as handoff
    binding.require(type(job_id) is int and job_id > 0 and not conn.in_transaction,
                    "PROJECT_OWNER_READ_INVALID")
    def local():
        row = conn.execute(
            "SELECT kind,origin,status,attempts,source_ref,result FROM jobs WHERE id=?",
            (job_id,)).fetchone()
        binding.require(row is not None, "PROJECT_OWNER_RECORD_UNVERIFIED")
        return tuple(row)
    before = local()
    kind, origin, status, attempts, ref, raw = before
    binding.require(kind == handoff.KIND and binding.stored_review_summary(
        raw, ref, status=status, attempts=attempts, origin=origin) is not None,
        "PROJECT_OWNER_RECORD_UNVERIFIED")
    record=json.loads(raw)
    original = binding.original_review(record)
    if "local_scope_audit" in record:
        binding.require(record["local_scope_audit"]["draft"]["job_id"] == job_id,
                        "PROJECT_SCOPE_AUDIT_INVALID")
    read = _reader(transport)
    def base():
        result = read("/branches/main")
        binding.require(result["name"] == original["target_branch"]
                        and result["commit"]["sha"] == original["base_sha"],
                        "PROJECT_BASE_CHANGED")
        return result
    try:
        repo = read("")
        binding.require(binding.repo_identity(repo, original)
                        and repo["owner"]["id"] == contract.JODATA_REVIEW["owner_id"]
                        and repo["archived"] is False and repo["disabled"] is False
                        and repo["private"] is False and repo["default_branch"] == "main",
                        "PROJECT_REPOSITORY_UNVERIFIED")
        base_before = base()
        endpoint = "/pulls/" + str(original["work_pr"])
        pull_before = read(endpoint)
        head = delivery._pull(original, pull_before)
        if head == original["expected_head_sha"]:
            binding.require(delivery._pull(original, read(endpoint)) == head,
                            "PROJECT_DELIVERY_PR_CHANGED")
            base()
            binding.require(local() == before, "PROJECT_OWNER_RECORD_CHANGED")
            return {"decision": "NO_DELIVERY_OBSERVED", "job_id": job_id,
                    "request_id": original["request_id"], "scope_sha256": original["scope_sha256"],
                    "execution_authorized": False, "completion_authorized": False,
                    "provider_dispatch": "NONE"}
        binding.require(head != original["base_sha"], "PROJECT_DELIVERY_PR_CHANGED")
        commit = read("/commits/" + head)
        binding.require(commit["sha"] == head and
                        [x["sha"] for x in commit["parents"]] == [original["expected_head_sha"]],
                        "PROJECT_DELIVERY_COMMIT_UNVERIFIED")
        tree_sha = commit["commit"]["tree"]["sha"]
        binding.require(binding.hex40(tree_sha), "PROJECT_DELIVERY_TREE_UNVERIFIED")
        tree_before = read("/git/trees/" + original["expected_tree_sha"] + "?recursive=1")
        tree_after = read("/git/trees/" + tree_sha + "?recursive=1")
        old = delivery._tree(tree_before, original["expected_tree_sha"])
        new = delivery._tree(tree_after, tree_sha)
        allowed = original["allowed_test_file"]
        binding.require(set(old) == set(new) and allowed in old
                        and {p for p in old if old[p] != new[p]} == {allowed}
                        and old[allowed]["mode"] == new[allowed]["mode"],
                        "PROJECT_DELIVERY_SCOPE_MISMATCH")
        def blob(entry):
            digest = entry["blob"]
            binding.require(binding.hex40(digest) and entry["size"] <= 1024*1024,
                            "PROJECT_DELIVERY_BYTES_MISMATCH")
            data = read("/git/blobs/" + digest)
            binding.require(data["sha"] == digest and data["size"] == entry["size"]
                            and data["encoding"] == "base64" and type(data["content"]) is str,
                            "PROJECT_DELIVERY_BYTES_MISMATCH")
            try:
                raw_bytes = base64.b64decode(data["content"].replace("\n",""), validate=True)
            except (ValueError, binascii.Error):
                raise contract.ContractRejected("PROJECT_DELIVERY_BYTES_MISMATCH") from None
            binding.require(len(raw_bytes) == entry["size"]
                            and delivery.git_hash("blob", raw_bytes) == digest,
                            "PROJECT_DELIVERY_BYTES_MISMATCH")
            return raw_bytes
        old_test, new_test = blob(old[allowed]), blob(new[allowed])
        runs_path = ("/actions/workflows/" + str(original["ci_expectation"]["workflow_id"])
                     + "/runs?head_sha=" + head + "&event=pull_request&per_page=50&page=1")
        runs_before = read(runs_path)
        observations = delivery._runs(original, original, head, runs_before)
        run = jobs = None
        if observations:
            rid = max(observations)
            run = read("/actions/runs/" + str(rid))
            proof = binding.review_ci_identity(original, original=original,
                                                 delivered_head=head, run=run)
            attempt = proof["attempt"]
            binding.require(proof["run"] == rid and observations[rid] ==
                            (attempt, run["status"], run["conclusion"]), "PROJECT_CI_SNAPSHOT_CHANGED")
            if run["status"] == "completed" and run["conclusion"] == "success":
                jobs = read("/actions/runs/" + str(rid) + "/attempts/" + str(attempt)
                            + "/jobs?per_page=100&page=1")
        runs_after = read(runs_path)
        result = delivery.review_delivery(original, original=original, pull_before=pull_before,
            pull_after=read(endpoint), base_before=base_before, base_after=base(),
            commit=commit, tree_before=tree_before, tree_after=tree_after,
            old_test=old_test, new_test=new_test, runs_before=runs_before, runs_after=runs_after,
            run=run, jobs=jobs)
        binding.require(local() == before, "PROJECT_OWNER_RECORD_CHANGED")
        return result | {"job_id":job_id}
    except (KeyError, TypeError, AttributeError, IndexError):
        raise contract.ContractRejected("PROJECT_DELIVERY_EVIDENCE_INVALID") from None
