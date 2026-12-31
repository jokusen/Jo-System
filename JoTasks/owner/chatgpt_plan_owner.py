"""Direct text route for the existing one-shot JoTasks owner.

Separate contract: a post-hoc acceptance limit is NOT HARD_ENFORCED.
The accepted pilot contract is limited to the existing pinned intervals task.
An explicit private single-use grant and the existing owner claim are still
required. The old AppServer and delivery contracts are unchanged.
"""
from dataclasses import dataclass
from pathlib import Path
import os
import stat
import re
import time

import ai_software
import chatgpt_plan_catalog as catalog
import chatgpt_plan_responses as protocol
import chatgpt_plan_renewal as renewal
import chatgpt_plan_transport as transport
import intervals_ci_contract
import codex_provider
from ops import chatgpt_plan_signin as login

EXECUTOR = "chatgpt_plan_text_v1"
POLICY = "SUBSCRIPTION_ONLY_POSTHOC_ACCEPTANCE_V1"
GRANT_FILE = "chatgpt-plan-grant.json"


@dataclass(frozen=True)
class Runtime:
    scratch_root: Path
    parent_sha: str
    grant_id: str
    model: str
    approved_at: int
    expires_at: int
    token_limit_policy: str = POLICY
    timeout_seconds: int = 120
    cost_policy: str = "existing_chatgpt_subscription_only"
    # Local-only diagnostic location; never a field in the grant JSON.
    diagnostic_root: Path | None = None

    def validate(self, task=None, *, now=None):
        now = int(time.time()) if now is None else now
        if (type(self.parent_sha) is not str or not re.fullmatch("[0-9a-f]{40}", self.parent_sha)
                or type(self.grant_id) is not str or not re.fullmatch("[0-9a-f]{32}", self.grant_id)
                or type(self.model) is not str or not protocol.SLUG.fullmatch(self.model)
                or type(self.approved_at) is not int or type(self.expires_at) is not int
                or not self.approved_at <= now < self.expires_at <= self.approved_at+600
                or self.token_limit_policy != POLICY
                or self.cost_policy != "existing_chatgpt_subscription_only"
                or type(self.timeout_seconds) is not int or self.timeout_seconds != 120
                or not isinstance(self.scratch_root, Path) or not self.scratch_root.is_absolute()):
            raise ValueError("DIRECT_TEXT_GRANT_INVALID")
        if task is not None and (task.kind != ai_software.KIND
                or task.parent_sha != self.parent_sha
                or task.external_grant_id != self.grant_id
                or task.max_cost_cents != 0 or task.timeout_seconds != self.timeout_seconds):
            raise ValueError("DIRECT_TEXT_TASK_NOT_AUTHORIZED")
        return self


def load(config_dir, data_dir):
    """Read an explicit local single-use grant. Never issue or modify one.

    A valid file alone is insufficient: independent policy acceptance stays
    a separate code gate. No fallback to a different provider on invalid input.
    """
    cfg = Path(config_dir)
    path = cfg / GRANT_FILE
    if not os.path.lexists(path):
        return None
    if cfg.resolve() != cfg or not codex_provider._private_root(cfg):
        raise ValueError("DIRECT_TEXT_CONFIG_UNTRUSTED")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                or stat.S_IMODE(st.st_mode) != 0o600 or st.st_nlink != 1
                or not 1 <= st.st_size <= 4096):
            raise ValueError("DIRECT_TEXT_GRANT_UNTRUSTED")
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("DIRECT_TEXT_GRANT_UNTRUSTED")
    data = login.decode(raw)
    if (type(data) is not dict or set(data) != {
            "schema", "approved", "allowed_task", "model_calls", "max_cost_cents",
            "grant_id", "parent_sha", "model", "approved_at", "expires_at",
            "token_limit_policy", "cost_policy", "timeout_seconds"}
            or data["schema"] != "jotasks-chatgpt-plan-grant-v1"
            or data["approved"] is not True
            or data["allowed_task"] != ai_software.KIND
            or type(data["model_calls"]) is not int or data["model_calls"] != 1
            or type(data["max_cost_cents"]) is not int or data["max_cost_cents"] != 0
            or data["parent_sha"] != intervals_ci_contract.BASELINE_SHA):
        raise ValueError("DIRECT_TEXT_GRANT_INVALID")
    fields = {k: v for k,v in data.items() if k not in
              ("schema","approved","allowed_task","model_calls","max_cost_cents")}
    scratch = Path(data_dir) / "chatgpt-plan-scratch"
    if not codex_provider._private_root(scratch) or scratch.resolve() != scratch:
        raise ValueError("DIRECT_TEXT_SCRATCH_UNTRUSTED")
    runtime = Runtime(scratch_root=scratch, diagnostic_root=cfg, **fields).validate()
    if not policy_accepted(runtime):
        raise ValueError("DIRECT_TEXT_POLICY_NOT_ACCEPTED")
    return runtime


def policy_accepted(runtime):
    """Recognize only the separately reviewed, bounded pilot contract.

    This is policy compatibility, NOT grant issuance or proof of a server-side
    cap, credit settings, or provider identity. Release acceptance is separate.
    No caller-controlled switch, old hard-cap policy, or alternate task qualifies.
    The existing private grant loader, durable owner claim and execution-time
    rechecks remain mandatory.
    """
    if type(runtime) is not Runtime:
        return False
    try:
        runtime.validate()
        return (runtime.parent_sha == intervals_ci_contract.BASELINE_SHA
                and runtime.scratch_root.resolve() == runtime.scratch_root
                and codex_provider._private_root(runtime.scratch_root))
    except (OSError, ValueError, TypeError, RuntimeError):
        return False


def execute(task, runtime, *, cancel=None, progress=None, diagnostic=None):
    if type(runtime) is not Runtime:
        return {"status":"BLOCKED","reason":"DIRECT_TEXT_FRESH_GRANT_REQUIRED"}
    try:
        runtime.validate(task)
        if not policy_accepted(runtime):
            return {"status":"BLOCKED","reason":"DIRECT_TEXT_POLICY_NOT_ACCEPTED"}
        if cancel is not None and cancel.is_set():
            return {"status":"CANCELLED","reason":"CANCEL_BEFORE_TURN"}
        bound = ai_software.request(task.request_id, task.parent_sha)
        renewed = renewal.renew_if_due()
        if renewed["state"] not in ("RENEWED", "NOT_DUE"):
            return {"status":"BLOCKED","reason":"DIRECT_TEXT_SESSION_UNAVAILABLE"}
        # Shared lock prevents credential rotation mid-request. No credential
        # is ever handed to generated code or the local source verifier.
        path = Path.home()/".config/jotasks-reference/chatgpt-plan"
        with catalog.existing_store(path) as fd:
            token = catalog.session(fd, int(time.time()))
            if token is None:
                return {"status":"BLOCKED","reason":"DIRECT_TEXT_RENEWAL_REQUIRED"}
            # Check the grant and cancellation again immediately before I/O.
            runtime.validate(task)
            if not policy_accepted(runtime):
                return {"status":"BLOCKED","reason":"DIRECT_TEXT_POLICY_NOT_ACCEPTED"}
            if cancel is not None and cancel.is_set():
                return {"status":"CANCELLED","reason":"CANCEL_BEFORE_TURN"}
            if progress is not None:
                progress("DIRECT_TEXT_REQUEST")
            def before_post():
                runtime.validate(task)
                if not policy_accepted(runtime) or (cancel is not None and cancel.is_set()):
                    raise ValueError("DIRECT_TEXT_AUTHORITY_CHANGED")
            if diagnostic is None:
                result = transport._exchange(bound, runtime.model, token, before_post=before_post, cancel=cancel)
            else:
                result = transport._exchange(bound, runtime.model, token, before_post=before_post,
                                             cancel=cancel, diagnostic=diagnostic)
        if cancel is not None and cancel.is_set():
            return {"status":"CANCELLED","reason":"CANCELLED_NO_REPLAY"}
        if result["state"] == "RATE_LIMITED":
            return {"status":"BLOCKED","reason":"RATE_LIMITED"}
        if result["state"] != "TRANSCRIPT_PARSED":
            return {"status":"UNCERTAIN","reason":"DIRECT_TEXT_TRANSFER_NOT_COMPLETED",
                    "transfer_diagnostic":transport.diagnostic(result.get("diagnostic"))}
        if not protocol.valid_id(result.get("response_id")):
            return {"status":"UNCERTAIN","reason":"DIRECT_TEXT_RECEIPT_MISSING"}
        return {"status":"SUCCEEDED","candidate":result["candidate"],
                "usage":result["reported_usage"],"response_id":result["response_id"]}
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return {"status":"BLOCKED","reason":"DIRECT_TEXT_PREFLIGHT_FAILED"}
