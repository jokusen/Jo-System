"""Strict parser of supplied model advice, extracted from the JoTasks router.
No provider availability, execution, dispatch or permissions in this reader.
"""
from __future__ import annotations

from dataclasses import dataclass
import json

class RoutingBlocked(ValueError):
    """Non-secret, stable reason for an unadmitted dispatch."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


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
    except (ValueError, TypeError, RecursionError):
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
    state = ("NONE_REQUESTED" if proposed_provider is None
             else "NOT_CHECKED_BY_OFFLINE_READER")

    # A model can suggest priority and risk-review, but NEVER approve itself.
    # Even a future provider reporting available does not make this a grant.
    return OrganizerAdvice(project_id, domain, _ORGANIZER_PRIORITY[priority],
                           proposed_provider, review, state)


