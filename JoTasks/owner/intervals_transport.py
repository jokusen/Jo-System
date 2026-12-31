"""Bounded intervals.py GitHub transport for the existing single SQLite owner.

Construction alone grants no authority. The separate intervals_delivery.Runtime
requires a fresh task/source/validator-bound grant plus genuine hard-budget
evidence; production wiring remains absent. Never pass this object to a model,
web request, legacy smoke broker, root runner, or untrusted client.

All GitHub writes are limited to a single new intervals.py blob, a branch on
the pinned private test-repo baseline, and one draft PR. No merge or workflow
modification. No shell-provided arguments, raw endpoints, or credentials.
"""
import base64
import hashlib
import re
from urllib.parse import quote

import github_delivery
import intervals_ci_contract as contract
import intervals_delivery


_HEX40 = re.compile(r"[0-9a-f]{40}\Z")
_RUN_NAME = "JoTasks intervals static verification"
_STEP_NAME = "Verify exact head and static source only"


class _Repository:
    repository = contract.REPOSITORY


class GitHubIntervals:
    """Explicit, pinned gh transport. Not provisioned by JoTasks defaults."""

    def __init__(self, executable, *, expected_sha256):
        if executable != "/usr/bin/gh" or not isinstance(expected_sha256, str):
            raise ValueError("INTERVALS_GH_NOT_PINNED")
        # Reuse the existing root/owner/mode/sha-checked CLI implementation.
        self._client = github_delivery.GitHubCLI(
            executable, expected_sha256=expected_sha256)
        self._repo = _Repository()

    def _api(self, path, payload=None, *, absent=False, method=None):
        return self._client._api(
            self._repo, path, payload, absent=absent, method=method)

    @staticmethod
    def _artifact(artifact):
        # The owner previously ran intervals_delivery._artifact and its
        # one-use Runtime grant. Independently reject malformed transport data.
        if type(artifact) is not dict or set(artifact) != {
                "task_id", "parent_sha", "file", "branch",
                "functional_receipt"}:
            raise ValueError("INTERVALS_ARTIFACT_INVALID")
        task, parent, f = (artifact["task_id"], artifact["parent_sha"],
                           artifact["file"])
        if (type(task) is not str or not re.fullmatch(r"[0-9a-f]{32}", task)
                or type(parent) is not str or not _HEX40.fullmatch(parent)
                or type(f) is not dict
                or set(f) != {"path", "content", "sha256"}
                or f["path"] != contract.SOURCE_PATH
                or type(f["content"]) is not str
                or not 1 <= len(f["content"].encode()) <= 4096
                or type(f["sha256"]) is not str
                or not re.fullmatch(r"[0-9a-f]{64}", f["sha256"])
                or hashlib.sha256(f["content"].encode()).hexdigest()
                    != f["sha256"]
                or artifact["branch"] != "feature/jotasks-intervals-" + task):
            raise ValueError("INTERVALS_ARTIFACT_INVALID")
        receipt = artifact["functional_receipt"]
        if receipt != dict(schema="jotasks-functional-gate-v1",
                task_id=task, parent_sha=parent, source_sha256=f["sha256"],
                verifier_sha256=intervals_delivery.intervals_functional.VERIFIER_SHA256,
                functional_pass=True, cases=157):
            raise ValueError("INTERVALS_FUNCTIONAL_PROOF_INVALID")
        return artifact

    @staticmethod
    def _encoded_branch(artifact):
        return quote(artifact["branch"], safe="")

    @staticmethod
    def _blob(raw):
        if (not isinstance(raw, dict) or raw.get("encoding") != "base64"
                or not isinstance(raw.get("content"), str)
                or len(raw["content"]) > 12000):
            raise ValueError("INTERVALS_REMOTE_BLOB_INVALID")
        try:
            # GitHub wraps base64 at line boundaries. Remove whitespace, then
            # reject all remaining non-base64 bytes and invalid padding.
            encoded = "".join(raw["content"].split()).encode("ascii")
            return base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError, UnicodeError, base64.binascii.Error):
            raise ValueError("INTERVALS_REMOTE_BLOB_INVALID") from None

    def _inventory(self):
        repo = self._api("")
        main = self._api("git/ref/heads/" + contract.BASE_BRANCH)
        sha = main["object"]["sha"]
        if sha != contract.BASELINE_SHA:
            raise ValueError("INTERVALS_BASE_MOVED")
        base = self._api("git/commits/" + sha)
        tree = self._api("git/trees/" + base["tree"]["sha"] + "?recursive=1")
        if tree.get("truncated") or not isinstance(tree.get("tree"), list):
            raise ValueError("INTERVALS_REMOTE_TREE_INCOMPLETE")
        entries = {x["path"]: x for x in tree["tree"]}
        if len(entries) != len(tree["tree"]):
            raise ValueError("INTERVALS_REMOTE_TREE_DUPLICATE")
        smoke = entries.get(".github/workflows/smoke.yml", {})
        workflow = entries.get(contract.WORKFLOW_PATH, {})
        source = entries.get(contract.SOURCE_PATH)
        report = dict(
            repository=repo.get("full_name"), repository_id=repo.get("id"),
            visibility=repo.get("visibility"), archived=repo.get("archived"),
            base=contract.BASE_BRANCH, base_sha=sha,
            readme_present=entries.get("README.md", {}).get("type") == "blob",
            smoke_workflow_present=smoke.get("type") == "blob",
            intervals_workflow_present=workflow.get("type") == "blob",
            intervals_source_present=source is not None,
            smoke_workflow_blob=smoke.get("sha"),
            intervals_workflow_blob=workflow.get("sha"))
        contract.check_baseline(report)
        # Do not trust a same-name workflow with different contents.
        exact = self._blob(self._api("git/blobs/" + workflow["sha"]))
        if exact != contract.SAFE_WORKFLOW.encode():
            raise ValueError("INTERVALS_WORKFLOW_BYTES_CHANGED")
        return report, base["tree"]["sha"]

    def _branch(self, artifact):
        ref = self._api("git/ref/heads/" + self._encoded_branch(artifact),
                        absent=True)
        sha = ref["object"]["sha"] if ref else None
        if sha is not None and not _HEX40.fullmatch(sha):
            raise ValueError("INTERVALS_REMOTE_HEAD_INVALID")
        verified = False
        if sha and sha != contract.BASELINE_SHA:
            commit = self._api("commits/" + sha)
            files = commit.get("files", [])
            if (len(commit.get("parents", [])) != 1
                    or commit["parents"][0]["sha"] != contract.BASELINE_SHA
                    or commit["commit"]["message"] !=
                        "JoTasks intervals " + artifact["task_id"]
                    or len(files) != 1 or files[0].get("filename") != "intervals.py"
                    or files[0].get("status") != "added"):
                raise ValueError("INTERVALS_COMMIT_SCOPE_MISMATCH")
            remote = self._api("contents/intervals.py?ref=" + sha)
            content = self._blob(remote)
            if (len(content) > 4096 or
                    hashlib.sha256(content).hexdigest() != artifact["file"]["sha256"]
                    or content != artifact["file"]["content"].encode()):
                raise ValueError("INTERVALS_SOURCE_CHANGED")
            verified = True
        return sha, verified

    def _pr(self, artifact, head):
        prs = self._api("pulls?state=all&per_page=100&head=" +
                        quote("jo-reference-owner:" + artifact["branch"], safe=""))
        if type(prs) is not list or len(prs) > 1:
            raise ValueError("INTERVALS_DUPLICATE_PR")
        if not prs:
            return None
        p = prs[0]
        marker = "<!-- jotasks-intervals:" + artifact["task_id"] + " -->"
        if (p.get("state") != "open" or p.get("draft") is not True
                or p["head"]["sha"] != head
                or p["head"]["repo"]["full_name"] != contract.REPOSITORY
                or p["base"]["ref"] != contract.BASE_BRANCH
                or p["base"]["sha"] != contract.BASELINE_SHA
                or p.get("body") != marker
                or type(p.get("number")) is not int or p["number"] < 1):
            raise ValueError("INTERVALS_REMOTE_PR_INVALID")
        return dict(number=p["number"], draft=True, head=head,
                    base=contract.BASE_BRANCH, base_sha=contract.BASELINE_SHA,
                    body=marker)

    def _ci(self, artifact, head, pr):
        if pr is None:
            return None
        runs = self._api("actions/runs?head_sha=" + head +
                         "&event=pull_request&per_page=100")
        items = runs.get("workflow_runs", [])
        if (type(items) is not list or type(runs.get("total_count")) is not int
                or runs["total_count"] != len(items)):
            raise ValueError("INTERVALS_CI_PAGINATION")
        matching = [r for r in items if r.get("path") == contract.WORKFLOW_PATH
                    and r.get("name") == _RUN_NAME
                    and any(p.get("number") == pr["number"]
                            for p in r.get("pull_requests", []))]
        if len(matching) > 1:
            raise ValueError("INTERVALS_CI_DUPLICATE")
        if not matching:
            return None
        r = matching[0]
        if (r.get("head_sha") != head or r.get("event") != "pull_request"
                or type(r.get("run_attempt")) is not int
                or r["run_attempt"] != 1 or type(r.get("id")) is not int
                or r["id"] < 1):
            raise ValueError("INTERVALS_CI_RUN_MISMATCH")
        if r.get("status") != "completed":
            return None
        status = "failed"
        if r.get("conclusion") == "success":
            jobs = self._api("actions/runs/" + str(r["id"]) +
                             "/attempts/1/jobs?per_page=100")
            rows = jobs.get("jobs", [])
            if (jobs.get("total_count") != 1 or len(rows) != 1
                    or rows[0].get("name") != "intervals-static"
                    or rows[0].get("head_sha") != head
                    or rows[0].get("status") != "completed"
                    or rows[0].get("conclusion") != "success"
                    or not any(s.get("name") == _STEP_NAME and
                               s.get("conclusion") == "success"
                               for s in rows[0].get("steps", []))):
                raise ValueError("INTERVALS_CI_JOB_UNVERIFIED")
            status = "success"
        record = dict(
            repository=contract.REPOSITORY, repository_id=contract.REPOSITORY_ID,
            base=contract.BASE_BRANCH, base_sha=contract.BASELINE_SHA,
            branch=artifact["branch"], draft=True, head=head,
            path=contract.SOURCE_PATH,
            source_sha256=artifact["file"]["sha256"],
            workflow_path=contract.WORKFLOW_PATH,
            workflow_sha256=contract.WORKFLOW_SHA256, ci_head=head,
            ci_run_attempt=1, ci_status=status, pr_number=pr["number"],
            changed_files=["A:intervals.py"], test_kind="static_only")
        if status == "success":
            contract.check_head(record, task_id=artifact["task_id"],
                                expected_head=head,
                                source_sha256=artifact["file"]["sha256"])
        return record

    def observe(self, artifact):
        item = self._artifact(artifact)
        inventory, _ = self._inventory()
        head, verified = self._branch(item)
        pr = self._pr(item, head)
        if pr and not verified:
            raise ValueError("INTERVALS_PR_WITHOUT_VERIFIED_FILE")
        ci = self._ci(item, head, pr) if pr and verified else None
        # Prove no drift during the multi-request observation.
        current = self._api("git/ref/heads/" + contract.BASE_BRANCH)
        branch = self._api("git/ref/heads/" + self._encoded_branch(item),
                           absent=True)
        if (current["object"]["sha"] != contract.BASELINE_SHA
                or (branch["object"]["sha"] if branch else None) != head):
            raise ValueError("INTERVALS_HEAD_MOVED_DURING_READ")
        return dict(baseline=inventory, branch_sha=head,
                    file_verified=verified, pr=pr, ci=ci)

    @staticmethod
    def _allowed(check):
        if not callable(check) or check() is not True:
            raise ValueError("INTERVALS_WRITE_NOT_AUTHORIZED")

    def _mutate(self, path, data, allow_write, *, method=None):
        self._allowed(allow_write)
        return self._api(path, data, method=method)

    def write(self, operation, artifact, *, expected_branch, allow_write):
        if operation not in ("branch", "file", "pr"):
            raise ValueError("INTERVALS_OPERATION_NOT_ALLOWED")
        self._allowed(allow_write)
        item = self._artifact(artifact)
        seen = self.observe(item)
        actual = seen["branch_sha"]
        if actual != expected_branch or seen["baseline"]["base_sha"] != contract.BASELINE_SHA:
            raise ValueError("INTERVALS_STALE_REMOTE")
        branch_ref = "git/ref/heads/" + self._encoded_branch(item)
        if operation == "branch":
            if actual is not None or seen["pr"] is not None:
                raise ValueError("INTERVALS_BRANCH_PREEXISTS")
            self._mutate("git/refs",
                         dict(ref="refs/heads/" + item["branch"],
                              sha=contract.BASELINE_SHA), allow_write)
        elif operation == "file":
            if actual != contract.BASELINE_SHA or seen["pr"] is not None:
                raise ValueError("INTERVALS_FILE_STAGE_INVALID")
            _, base_tree = self._inventory()
            blob = self._mutate("git/blobs",
                dict(content=item["file"]["content"], encoding="utf-8"),
                allow_write)
            tree = self._mutate("git/trees", dict(base_tree=base_tree,
                tree=[dict(path="intervals.py", mode="100644",
                           type="blob", sha=blob["sha"])]), allow_write)
            commit = self._mutate("git/commits", dict(
                message="JoTasks intervals " + item["task_id"],
                tree=tree["sha"], parents=[contract.BASELINE_SHA]), allow_write)
            if not _HEX40.fullmatch(commit.get("sha", "")):
                raise ValueError("INTERVALS_COMMIT_INVALID")
            current = self._api(branch_ref)
            main = self._api("git/ref/heads/" + contract.BASE_BRANCH)
            if (current["object"]["sha"] != contract.BASELINE_SHA
                    or main["object"]["sha"] != contract.BASELINE_SHA):
                raise ValueError("INTERVALS_BRANCH_MOVED_BEFORE_UPDATE")
            self._mutate(branch_ref, dict(sha=commit["sha"], force=False),
                         allow_write, method="PATCH")
        else:
            if actual in (None, contract.BASELINE_SHA) or (
                    seen["file_verified"] is not True or seen["pr"] is not None):
                raise ValueError("INTERVALS_PR_STAGE_INVALID")
            current = self._api(branch_ref)
            if current["object"]["sha"] != actual:
                raise ValueError("INTERVALS_BRANCH_MOVED_BEFORE_PR")
            self._mutate("pulls", dict(
                title="JoTasks intervals " + item["task_id"],
                head=item["branch"], base=contract.BASE_BRANCH,
                draft=True, maintainer_can_modify=False,
                body="<!-- jotasks-intervals:" + item["task_id"] + " -->"),
                allow_write)
