"""Private, signed transport for untrusted Work text proposals.

The owner alone constructs requests and publishes project drafts. This module
does not execute model output, grant repository write authority to Work, or
create a provider queue. Native automation activation is a separate step.
"""
import base64
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from ops.runner import native_systemd as profile
from ops.runner import native_runner as runner

REPO = "jo-reference-owner/JoTasks"
REPO_ID = 990000000006
OWNER_ID = 990000000001
BASE_REF = "integration/reference-fixture"
TITLE = "JoTasks – Entwicklungspilot"
MARKER = "JOTASK-WORK-PROPOSAL/2\n"
SCHEMA = "jotasks-work-request-v2"
RECEIPT = "jotasks-work-proposal-v2"
MAX_PACKET = 256 * 1024
MAX_REPLY = 64 * 1024
MAX_AGE = 1800
KEY_FILE = "work-proposal-signing.pem"
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")


def need(ok, code):
    if not ok:
        raise ValueError(code)


def unique(pairs):
    out = {}
    for key, value in pairs:
        need(key not in out, "PROJECT_WORK_DUPLICATE_KEY")
        out[key] = value
    return out


def wire(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("ascii")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def request_check(request):
    need(type(request) is dict and request.get("index") in (0,1), "PROJECT_WORK_REQUEST")
    expected = profile.project_request(request["project"], request["goal"],
        request["base"], request["index"], request["request_id"], request["context"])
    need(request == expected, "PROJECT_WORK_REQUEST")
    return request


def key_fd(cfg):
    fd = os.open(Path(cfg) / KEY_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        s = os.fstat(fd)
        need(stat.S_ISREG(s.st_mode) and s.st_uid == os.getuid()
             and s.st_nlink == 1 and stat.S_IMODE(s.st_mode) == 0o600
             and 0 < s.st_size <= 4096, "PROJECT_WORK_KEY")
        return fd
    except BaseException:
        os.close(fd)
        raise


def public_key(cfg):
    fd = key_fd(cfg)
    try:
        proc = subprocess.run(["/usr/bin/openssl", "pkey", "-in",
            "/proc/self/fd/" + str(fd), "-pubout", "-outform", "DER"],
            stdin=subprocess.DEVNULL, capture_output=True, pass_fds=(fd,), timeout=5)
        # Exact Ed25519 SubjectPublicKeyInfo DER prefix, followed by 32 bytes.
        need(proc.returncode == 0 and len(proc.stdout) == 44
             and proc.stdout.startswith(bytes.fromhex("302a300506032b6570032100")),
             "PROJECT_WORK_KEY")
        return proc.stdout
    finally:
        os.close(fd)


def ready(cfg):
    """Owner-local enablement, not a live native automation status proof."""
    try:
        fd = os.open(Path(cfg) / "work-proposal-enabled.json",
                     os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            s = os.fstat(f.fileno())
            need(stat.S_ISREG(s.st_mode) and s.st_uid == os.getuid()
                 and s.st_nlink == 1 and stat.S_IMODE(s.st_mode) == 0o600
                 and 0 < s.st_size <= 4096, "PROJECT_WORK_DISABLED")
            value = json.loads(f.read(4097), object_pairs_hook=unique)
        return value == {"schema": "jotasks-work-enabled-v2",
                         "automation_id": "Automation_f4489e62896081919dafd1a1d75a1dc2",
                         "public_key_sha256": sha(public_key(cfg))}
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return False


def signature(cfg, raw):
    fd = key_fd(cfg)
    try:
        with tempfile.TemporaryDirectory(prefix="jotasks-work-sign-") as tmp:
            path = Path(tmp) / "message"
            path.write_bytes(raw)
            proc = subprocess.run(["/usr/bin/openssl", "pkeyutl", "-sign", "-rawin",
                "-inkey", "/proc/self/fd/" + str(fd), "-in", str(path)],
                stdin=subprocess.DEVNULL, capture_output=True, pass_fds=(fd,), timeout=5)
            need(proc.returncode == 0 and len(proc.stdout) == 64, "PROJECT_WORK_SIGNATURE")
            return base64.b64encode(proc.stdout).decode("ascii")
    finally:
        os.close(fd)


def packet(cfg, request, job_id, nonce, base, now):
    request_check(request)
    need(type(job_id) is int and job_id > 0 and profile.ID.fullmatch(nonce)
         and profile.PROJECT_SHA.fullmatch(base) and type(now) is int and now > 0,
         "PROJECT_WORK_REQUEST")
    body = {"schema": SCHEMA, "provider": "work", "job_id": job_id,
            "job_nonce": nonce, "transport_repository_id": REPO_ID,
            "transport_base": base, "transport_base_ref": BASE_REF,
            "issued_at": now, "expires_at": now + MAX_AGE, "request": request}
    raw = wire({"body": body, "signature": signature(cfg, wire(body))})
    need(len(raw) <= MAX_PACKET, "PROJECT_WORK_REQUEST_SIZE")
    return raw


def branch_path(request_id):
    need(type(request_id) is str and profile.ID.fullmatch(request_id), "PROJECT_WORK_REQUEST")
    return ("pilot/work-proposal-" + request_id, "docs/work-pilot/proposal-" + request_id + ".json")


def receipt(comments, meta, request, created):
    """A proposal is data, never proof of a model run or permission to write."""
    request_check(request)
    need(type(comments) is list and len(comments) < 100
         and all(type(c) is dict for c in comments), "PROJECT_WORK_COMMENTS")
    matches = [c for c in comments if type(c.get("body")) is str
               and c["body"].startswith(MARKER)]
    if not matches:
        return None
    need(len(matches) == 1, "PROJECT_WORK_AMBIGUOUS_REPLY")
    c = matches[0]
    need(c["user"]["id"] == OWNER_ID and type(c["id"]) is int and c["id"] > 0
         and c["created_at"] == c["updated_at"], "PROJECT_WORK_REPLY_IDENTITY")
    timestamp = datetime.fromisoformat(c["created_at"].replace("Z", "+00:00")).timestamp()
    need(created <= timestamp <= meta["expires_at"], "PROJECT_WORK_REPLY_TIME")
    raw = c["body"][len(MARKER):].encode()
    need(0 < len(raw) <= MAX_REPLY, "PROJECT_WORK_REPLY_SIZE")
    v = json.loads(raw, object_pairs_hook=unique)
    need(type(v) is dict and set(v) == {"schema", "request_id", "request_sha256",
        "packet_sha256", "trigger_head", "run_id", "proposal"}
         and v["schema"] == RECEIPT and v["request_id"] == request["request_id"]
         and v["request_sha256"] == request["request_sha256"]
         and v["packet_sha256"] == meta["packet_sha256"] and v["trigger_head"] == meta["head"]
         and type(v["run_id"]) is str and UUID.fullmatch(v["run_id"])
         and type(v["proposal"]) is dict, "PROJECT_WORK_REPLY_BINDING")
    return {"proposal": v["proposal"], "comment": c["id"], "reported_run": v["run_id"]}


class Transport:
    def __init__(self, transport=None):
        if transport is None:
            import runner_owner
            transport = runner_owner.gh_transport()
        self.transport = transport
        self.repo = SimpleNamespace(repository=REPO)

    def api(self, path, payload=None, *, absent=False):
        return self.transport._api(self.repo, path, payload, absent=absent)

    def base(self):
        repo = self.api("")
        need(repo["id"] == REPO_ID and repo["full_name"] == REPO and repo["private"] is True
             and repo["owner"]["id"] == OWNER_ID and repo["archived"] is False
             and repo["permissions"]["push"] is True, "PROJECT_WORK_TRANSPORT_REPO")
        head = self.api("git/ref/heads/" + quote(BASE_REF, safe=""))["object"]["sha"]
        need(type(head) is str and profile.PROJECT_SHA.fullmatch(head), "PROJECT_WORK_TRANSPORT_BASE")
        return head

    def dispatch(self, cfg, request, job_id, nonce, now, checkpoint):
        base = self.base()
        raw = packet(cfg, request, job_id, nonce, base, now)
        branch, path = branch_path(request["request_id"])
        need(self.api("git/ref/heads/" + quote(branch, safe=""), absent=True) is None,
             "PROJECT_WORK_BRANCH_EXISTS")
        blob = runner.git_hash("blob", raw)
        need(self.api("git/blobs", {"encoding": "base64",
             "content": base64.b64encode(raw).decode()})["sha"] == blob, "PROJECT_WORK_BLOB")
        tree = self.api("git/commits/" + base)["tree"]["sha"]
        tree = self.api("git/trees", {"base_tree": tree, "tree": [{"path": path,
            "mode": "100644", "type": "blob", "sha": blob}]})["sha"]
        commit = self.api("git/commits", {"message": "JoTasks Work proposal transport",
            "tree": tree, "parents": [base]})
        head = commit["sha"]
        need(profile.PROJECT_SHA.fullmatch(head) and commit["tree"]["sha"] == tree
             and [x["sha"] for x in commit["parents"]] == [base], "PROJECT_WORK_COMMIT")
        need(self.base() == base, "PROJECT_WORK_TRANSPORT_BASE")
        meta = {"branch": branch, "path": path, "base": base, "head": head, "blob": blob,
                "packet_sha256": sha(raw), "expires_at": now + MAX_AGE}
        checkpoint(meta | {"step": "branch_intent"})
        ref = self.api("git/refs", {"ref": "refs/heads/" + branch, "sha": head})
        need(ref["object"]["sha"] == head, "PROJECT_WORK_TRANSPORT_UNCERTAIN")
        checkpoint(meta | {"step": "pr_intent"})
        pr = self.api("pulls", {"title": TITLE, "body": "Signierte private JoTasks-Anfrage. Keine Ausführungsanweisungen im PR-Text.",
            "head": branch, "base": BASE_REF, "draft": True})
        need(type(pr["number"]) is int and pr["number"] > 0, "PROJECT_WORK_TRANSPORT_UNCERTAIN")
        meta = meta | {"pr": pr["number"], "step": "waiting"}
        checkpoint(meta)
        self.verify(meta, request)
        return meta

    def verify(self, meta, request):
        request_check(request)
        branch, path = branch_path(request["request_id"])
        need(meta["branch"] == branch and meta["path"] == path
             and self.base() == meta["base"], "PROJECT_WORK_TRANSPORT_CHANGED")
        pr = self.api("pulls/" + str(meta["pr"]))
        need(pr["number"] == meta["pr"] and pr["state"] == "open" and pr["draft"] is True
             and pr["title"] == TITLE and pr["user"]["id"] == OWNER_ID
             and pr["head"]["repo"]["id"] == pr["base"]["repo"]["id"] == REPO_ID
             and pr["head"]["ref"] == branch and pr["head"]["sha"] == meta["head"]
             and pr["base"]["ref"] == BASE_REF and pr["base"]["sha"] == meta["base"],
             "PROJECT_WORK_TRANSPORT_CHANGED")
        need(self.api("git/ref/heads/" + quote(branch, safe=""))["object"]["sha"] == meta["head"],
             "PROJECT_WORK_TRANSPORT_CHANGED")
        commit = self.api("commits/" + meta["head"])
        need(commit["sha"] == meta["head"] and [x["sha"] for x in commit["parents"]] == [meta["base"]]
             and len(commit["files"]) == 1, "PROJECT_WORK_TRANSPORT_CHANGED")
        f = commit["files"][0]
        need(f["filename"] == path and f["status"] == "added" and f["sha"] == meta["blob"],
             "PROJECT_WORK_TRANSPORT_CHANGED")
        value = self.api("git/blobs/" + meta["blob"])
        raw = base64.b64decode(value["content"].replace("\n", ""), validate=True)
        need(value["encoding"] == "base64" and value["sha"] == meta["blob"]
             and 0 < len(raw) <= MAX_PACKET and runner.git_hash("blob", raw) == meta["blob"]
             and sha(raw) == meta["packet_sha256"], "PROJECT_WORK_TRANSPORT_CHANGED")
        envelope = json.loads(raw, object_pairs_hook=unique)
        need(envelope["body"]["request"] == request and envelope["body"]["transport_base"] == meta["base"]
             and envelope["body"]["expires_at"] == meta["expires_at"], "PROJECT_WORK_TRANSPORT_CHANGED")
        return datetime.fromisoformat(pr["created_at"].replace("Z", "+00:00")).timestamp()

    def verify_claim(self, meta, request):
        claim = "pilot/work-proposal-claim-" + request["request_id"]
        ref = self.api("git/ref/heads/" + quote(claim, safe=""), absent=True)
        need(type(ref) is dict and ref.get("object", {}).get("sha") == meta["head"],
             "PROJECT_WORK_CLAIM_UNCONFIRMED")

    def poll(self, meta, request, now):
        need(now <= meta["expires_at"], "PROJECT_WORK_REPLY_NOT_OBSERVED")
        created = self.verify(meta, request)
        comments = self.api("issues/" + str(meta["pr"]) + "/comments?per_page=100&page=1")
        result = receipt(comments, meta, request, created)
        if result is not None:
            self.verify_claim(meta, request)
            need(self.verify(meta, request) == created, "PROJECT_WORK_TRANSPORT_CHANGED")
            need(receipt(self.api("issues/" + str(meta["pr"]) + "/comments?per_page=100&page=1"),
                         meta, request, created) == result, "PROJECT_WORK_REPLY_CHANGED")
            self.verify_claim(meta, request)
        return result
