"""JoTasks P0: bounded local provider routing through the existing worker.

No network, shell, SQLite connection, model API, or second queue writer.
Only the existing JoTasks owner may supply the trusted submit callback.
This is a functional local diagnostic adapter, NOT a software-change executor.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Callable


class RoutingBlocked(ValueError):
    """Non-secret, stable reason for an unadmitted dispatch."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


# The first real provider is the existing JoTasks diagnostic worker. External
# providers are registered as UNAVAILABLE until a separately verified adapter,
# authority, isolation and bounded cost policy actually exist.
_CAPABILITIES = {
    "local.system.read": "system",
    "local.services.read": "services",
    "local.root_capacity.read": "safe_root_capacity_v1",
}
_EXTERNAL = ("codex", "chatgpt_work", "gemini")
# Organizational targets, NOT executable provider permissions. JoTasks may
# coordinate changes to each domain, but it must not become a runtime backend
# for home automation or live PA/DMX hardware.
_PROJECT_DOMAINS = {
    "jotasks": "development",
    "jocontrol": "development",
    "johome": "home",
    "joenergy": "home",
    "jostage": "event",
    "jolight": "event",
    "visionlab": "event",
    "jocam": "event",
    "jopower": "event",
}


def project_domain(project_id: str) -> str:
    """Return a declared project boundary, without claiming a live installation."""
    if type(project_id) is not str or project_id not in _PROJECT_DOMAINS:
        raise RoutingBlocked("PROJECT_SCOPE_NOT_ADMITTED")
    return _PROJECT_DOMAINS[project_id]


_ORGANIZER_PROJECTS = {
    "JoHome": "johome",
    "JoEnergy": "joenergy",
    "JoStage": "jostage",
    "JoControl": "jocontrol",
}
_ORGANIZER_PRIORITY = {"low": 30, "normal": 50, "urgent": 70}
_ORGANIZER_PROVIDERS = {
    "work": "chatgpt_work",
    "codex": "codex",
    "gemini": "gemini",
    "blocked": None,
}


@dataclass(frozen=True)
class OrganizerAdvice:
    """Untrusted local model output, explicitly NOT a JoTasks dispatch receipt."""
    project_id: str | None
    project_domain: str | None
    suggested_priority: int
    suggested_provider: str | None
    model_suggests_review: bool
    provider_status: str
    disposition: str = "ADVISORY_ONLY_NO_DISPATCH"
    can_dispatch: bool = False


def organizer_advice(raw: str) -> OrganizerAdvice:
    """Validate model-only suggestions without any DB, network or execution.

    The model is not trusted to choose permissions, authorize a paid provider,
    downgrade physical safety, enqueue tasks or issue shell commands. A future
    adapter must *separately* pass existing owner admission and grant gates.
    """
    if type(raw) is not str or len(raw.encode("utf-8")) > 2048 or not raw.strip():
        raise RoutingBlocked("ORGANIZER_FORMAT_INVALID")
    value = raw.strip()
    # llama.cpp emits this exact terminal sentinel even for grammar-bound JSON.
    if value.endswith("[end of text]"):
        value = value[:-len("[end of text]")].rstrip()

    def unique(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise RoutingBlocked("ORGANIZER_DUPLICATE_FIELD")
            result[key] = item
        return result

    try:
        data = json.loads(value, object_pairs_hook=unique)
    except RoutingBlocked:
        raise
    except (ValueError, TypeError):
        raise RoutingBlocked("ORGANIZER_FORMAT_INVALID") from None
    required = {"project", "priority", "provider", "needs_review"}
    if type(data) is not dict or set(data) != required:
        raise RoutingBlocked("ORGANIZER_SCHEMA_INVALID")
    project, priority, provider, review = (
        data["project"], data["priority"], data["provider"], data["needs_review"])
    if (type(project) is not str
            or project not in (*_ORGANIZER_PROJECTS, "unknown")
            or type(priority) is not str or priority not in _ORGANIZER_PRIORITY
            or type(provider) is not str or provider not in _ORGANIZER_PROVIDERS
            or type(review) is not bool):
        raise RoutingBlocked("ORGANIZER_SCHEMA_INVALID")

    project_id = _ORGANIZER_PROJECTS.get(project)
    domain = project_domain(project_id) if project_id else None
    proposed_provider = _ORGANIZER_PROVIDERS[provider]
    states = {x["provider"]: x["status"] for x in provider_status()}
    state = ("NONE_REQUESTED" if proposed_provider is None
             else states.get(proposed_provider, "UNAVAILABLE_NO_VERIFIED_ADAPTER"))

    # A model can suggest priority and risk-review, but NEVER approve itself.
    # Even a future provider reporting available does not make this a grant.
    return OrganizerAdvice(project_id, domain, _ORGANIZER_PRIORITY[priority],
                           proposed_provider, review, state)


_ID = re.compile(r"[0-9a-f]{32}\Z")


@dataclass(frozen=True)
class Task:
    request_id: str
    capability: str
    priority: int = 50
    title: str = ""
    max_cost_cents: int = 0
    risk_class: str = "READ_ONLY"
    project_id: str = "jotasks"  # Existing host diagnostics are not target-project work.


@dataclass(frozen=True)
class Receipt:
    request_id: str
    provider: str
    kind: str
    job_id: int
    mode: str = "QUEUED_TO_EXISTING_WORKER"


def provider_status() -> tuple[dict, ...]:
    """A truthful, read-only capability inventory; no simulated ready flags."""
    result = ({"provider": "local_jotasks", "status": "AVAILABLE_VIA_OWNER_CALLBACK",
               "capabilities": tuple(sorted(_CAPABILITIES)), "cost_cents": 0},)
    return result + tuple({"provider": name, "status": "UNAVAILABLE_NO_VERIFIED_ADAPTER",
                           "capabilities": (), "cost_cents": None} for name in _EXTERNAL)


def validate(task: Task) -> str:
    """Check the entire typed request before invoking any external callback."""
    if type(task) is not Task or type(task.request_id) is not str or not _ID.fullmatch(task.request_id):
        raise RoutingBlocked("INVALID_REQUEST_ID")
    if type(task.capability) is not str or task.capability not in _CAPABILITIES:
        raise RoutingBlocked("CAPABILITY_UNAVAILABLE")
    if type(task.priority) is not int or task.priority not in (30, 50, 70):
        raise RoutingBlocked("PRIORITY_NOT_ADMITTED")
    if type(task.title) is not str or len(task.title) > 80 or any(ord(ch) < 32 or ord(ch) == 127 for ch in task.title):
        raise RoutingBlocked("INVALID_TITLE")
    if type(task.max_cost_cents) is not int or task.max_cost_cents < 0:
        raise RoutingBlocked("INVALID_BUDGET")
    if type(task.risk_class) is not str or task.risk_class != "READ_ONLY":
        raise RoutingBlocked("RISK_NOT_ADMITTED")
    # Today's local diagnostic capabilities belong only to the JoTasks owner.
    # A user-supplied home/event project label cannot convert them into a
    # JoHome, JoStage, JoLight or physical-device execution authority.
    if project_domain(task.project_id) != "development" or task.project_id != "jotasks":
        raise RoutingBlocked("PROJECT_SCOPE_NOT_ADMITTED")
    return _CAPABILITIES[task.capability]


def _same_existing(row: dict, source_ref: str, kind: str,
                   title: str, priority: int, repeat_seconds: int = 0,
                   origin: str = "agent_router") -> bool:
    """Refuse replay collisions instead of trusting add_job's INSERT OR IGNORE."""
    return (type(row) is dict and
            type(row.get("id")) is int and row["id"] > 0 and
            type(row.get("kind")) is str and row["kind"] == kind and
            type(row.get("title")) is str and row["title"] == title and
            type(row.get("priority")) is int and row["priority"] == priority and
            type(row.get("repeat_seconds")) is int and row["repeat_seconds"] == repeat_seconds and
            type(row.get("origin")) is str and row["origin"] == origin and
            type(row.get("source_ref")) is str and row["source_ref"] == source_ref)


def dispatch(task: Task, *, submit: Callable[..., int],
             lookup: Callable[[str], dict | None]) -> Receipt:
    """Route an admitted task inside the existing sole owner process.

    Both callbacks are supplied by the same trusted JoTasks worker. lookup
    reads the existing jobs row by source_ref; it must return a plain
    dict or None. A reused request ID with a different payload is rejected
    before submission; afterwards an exact persisted receipt is required.
    No new database writer or self-retry is created here.
    """
    kind = validate(task)
    if not callable(submit) or not callable(lookup):
        raise RoutingBlocked("OWNER_NOT_AVAILABLE")
    title = task.title or {
        "system": "Systemstatus (nur lesend)",
        "services": "Jo-Dienste (nur lesend)",
        "safe_root_capacity_v1": "Root-Kapazitaet (nur lesend)",
    }[kind]
    source_ref = "agent-router-v1:" + task.request_id
    job_id = _submit_verified(kind, title, task.priority, 0, "agent_router",
                              source_ref, submit=submit, lookup=lookup)
    return Receipt(task.request_id, "local_jotasks", kind, job_id)


def dispatch_private(kind, title, priority, repeat_seconds, *, origin, source_ref,
                     submit, lookup):
    """Existing private protocol, admitted again at the trusted owner boundary.

    No new capability: reuse control.enqueue's full allowlist and wire schema.
    Old jocontrol request IDs and daily diagnostics retain their identity.
    Caller must serialize lookup/insert/readback inside the existing owner.
    """
    import control
    if type(origin) is not str or origin != "jocontrol":
        raise RoutingBlocked("INVALID_ORIGIN")
    if type(source_ref) is not str or not source_ref.startswith("jocontrol:"):
        raise RoutingBlocked("INVALID_REQUEST_ID")

    def admitted(k, t, p, r, *, origin, source_ref):
        return _submit_verified(k, t, p, r, origin, source_ref,
                                submit=submit, lookup=lookup)

    return control.enqueue(dict(action="queue", kind=kind, title=title,
                                priority=priority, repeat_seconds=repeat_seconds,
                                request_id=source_ref[len("jocontrol:"):]), admitted)


def _submit_verified(kind, title, priority, repeat_seconds, origin, source_ref,
                     *, submit, lookup):
    """Shared idempotent handoff for typed and legacy private requests."""
    if not callable(submit) or not callable(lookup):
        raise RoutingBlocked("OWNER_NOT_AVAILABLE")
    try:
        prior = lookup(source_ref)
    except Exception:
        raise RoutingBlocked("OWNER_LOOKUP_FAILED") from None
    if prior is not None:
        if not _same_existing(prior, source_ref, kind, title, priority,
                              repeat_seconds, origin):
            raise RoutingBlocked("REQUEST_ID_CONFLICT")
        return prior["id"]
    try:
        job_id = submit(kind, title, priority, repeat_seconds, origin=origin,
                        source_ref=source_ref)
    except Exception:
        raise RoutingBlocked("OWNER_REJECTED_OR_UNCERTAIN") from None
    if type(job_id) is not int or job_id < 1:
        raise RoutingBlocked("INVALID_OWNER_RECEIPT")
    try:
        persisted = lookup(source_ref)
    except Exception:
        raise RoutingBlocked("OWNER_LOOKUP_FAILED") from None
    if not _same_existing(persisted, source_ref, kind, title, priority,
                          repeat_seconds, origin) or persisted["id"] != job_id:
        raise RoutingBlocked("OWNER_RECEIPT_MISMATCH")
    return job_id
