"""Deterministic, read-only batch planning for JoControl.

The planner selects at most one local *recommendation*, never a job to run.
No database writes, worker calls, shell commands, files, network or API clients.
The caller supplies an already validated host snapshot and allowlisted specs.
Unknown host stability and rescue status remain fail-closed in resource_policy.
"""
from dataclasses import dataclass
import math

from JoTasks.resource_policy import ExternalBudget, decide

MAX_JOBS = 20


def plan_batch(rows, host, estimates, *, now_seconds, budget=ExternalBudget()):
    """Annotate already ordered SQLite rows without changing their metadata.

    Rows: (id, kind, priority, status, due), restricted to queued/running/paused.
    At most ONE not-yet-running job can be proposed for local work.
    A running job occupies this slot. Existing JoTasks worker is NOT modified.
    All returned fields are allowlisted, with no titles, origins or logs.
    """
    if not isinstance(rows, (list, tuple)) or len(rows) > MAX_JOBS:
        raise ValueError("invalid batch size")
    if type(now_seconds) not in (int, float) or not math.isfinite(now_seconds):
        raise ValueError("invalid evaluation time")

    cleaned = []
    seen = set()
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 5:
            raise ValueError("invalid job row")
        jid, kind, priority, status, due = row
        if (type(jid) is not int or jid < 1 or jid in seen
                or not isinstance(kind, str) or len(kind) > 64
                or type(priority) is not int or not 0 <= priority <= 100
                or status not in {"queued", "running", "paused"}
                or type(due) not in (int, float) or not math.isfinite(due)):
            raise ValueError("invalid job metadata")
        seen.add(jid)
        cleaned.append((jid, kind, priority, status, due))

    # The SQL caller supplies deterministic queue order (running first,
    # then queued by priority descending and ID ascending). If the input
    # is not pre-sorted, sort locally; never alter database rows.
    order = {"running": 0, "queued": 1, "paused": 2}
    cleaned.sort(key=lambda x: (order[x[3]], -x[2], x[0]))
    local_slot_available = not any(x[3] == "running" for x in cleaned)
    planned = []

    for jid, kind, priority, status, due in cleaned:
        if status == "running":
            route, reason = "defer", "Auftrag laeuft bereits; keine Doppelplanung"
        elif status == "paused":
            route, reason = "defer", "Auftrag ist pausiert"
        elif due > now_seconds:
            route, reason = "defer", "Auftrag noch nicht faellig"
        elif kind not in estimates:
            route, reason = "blocked", "Unbekannter Aufgabentyp"
        else:
            advice = decide(estimates[kind], host, budget)
            route, reason = advice.route, advice.reason
            if route == "local":
                if local_slot_available:
                    local_slot_available = False
                else:
                    route = "defer"
                    reason = "Lokaler Planungsslot bereits belegt"
        planned.append({
            "job_id": jid, "kind": kind if kind in estimates else "unknown", "priority": priority,
            "status": status, "recommendation": route, "reason": reason,
        })

    return planned

# Advisory decisions only. A diagnosis is not execution authority, and a
# rejected function test does not identify a particular source-code defect.
_RECOVERY_GROUPS = {
    "wait_capacity": frozenset({"RATE_LIMITED", "APPSERVER_HARD_BUDGET_UNAVAILABLE"}),
    "review_permission": frozenset({"APPSERVER_FRESH_GRANT_REQUIRED",
        "APPSERVER_GRANT_NOT_CLAIMED", "RUNTIME_NOT_AUTHORIZED",
        "EXECUTOR_NOT_AUTHORIZED", "EXTERNAL_REQUEST_NOT_AUTHORIZED",
        "PROJECT_CONFIG_NOT_ADMITTED", "CI_ACTION_REQUIRED"}),
    "inspect_environment": frozenset({"RESOURCE_LIMITER_UNAVAILABLE",
        "WALL_LIMITER_UNAVAILABLE", "UNTRUSTED_OR_MISSING_CLI",
        "UNTRUSTED_SCRATCH_ROOT", "PTY_SPAWN_FAILED",
        "FUNCTIONAL_SANDBOX_UNAVAILABLE", "FUNCTIONAL_VERIFIER_UNAVAILABLE",
        "FUNCTIONAL_VERIFIER_HASH_CHANGED", "CI_STARTUP_FAILURE"}),
    "prepare_correction": frozenset({"FUNCTIONAL_TEST_REJECTED"}),
    "reconcile_evidence": frozenset({"OWNER_RESTART_NO_REPLAY",
        "EXECUTION_OR_STORAGE_UNCERTAIN", "FUNCTIONAL_RESULT_UNAVAILABLE",
        "DELIVERY_RECEIPT_MISSING", "REPLAY_FORBIDDEN",
        "FUNCTIONAL_SANDBOX_OR_RECEIPT_UNVERIFIED"}),
    "inspect_timeout": frozenset({"TIMED_OUT", "CI_TIMED_OUT"}),
    "inspect_ci": frozenset({"CI_CAUSE_UNKNOWN", "CI_CANCELLED", "CI_NO_SUCCESS"}),
    "observe_ci": frozenset({"CI_PENDING"}),
}

RECOVERY_ADVICE = {
    "wait_capacity": "Zwischenstand behalten; Kontingent oder Budgetnachweis prüfen. Keine automatische Wiederholung.",
    "review_permission": "Nur diesen Auftrag zurückstellen; gültige Freigabe und Umfang prüfen.",
    "inspect_environment": "Testumgebung diagnostizieren; Schutzfunktionen nicht abschwächen.",
    "prepare_correction": "Korrekturentwurf vorbereiten: fehlgeschlagenen Test und Sollverhalten vergleichen, kleinsten Änderungsumfang festlegen und separat prüfen. Kein neuer Auftrag freigegeben.",
    "reconcile_evidence": "Gespeicherten Nachweis und tatsächlichen Ausgang abgleichen; keine Wiederholung bei unklarem Ausgang.",
    "inspect_timeout": "Zeitgrenze und Ursache prüfen; Laufzeit nicht automatisch erhöhen.",
    "inspect_ci": "CI-Protokoll und exakten Commit prüfen; Fehlerursache noch nicht bestätigt.",
    "observe_ci": "Vorhandenen CI-Lauf nur beobachten; keine neue Ausführung auslösen.",
    "diagnose_unknown": "Ursache zuerst anhand bestätigter Belege klären; keine automatische Korrektur.",
}


def recovery_advice(status, reason):
    """Pure advisory policy for a paused/failed job and verified observation.

    Does not create, authorize, retry, schedule or mutate anything. Never
    return arbitrary input, command text, or a runnable action. Other queued
    jobs remain subject to the existing independent batch/resource policy.
    """
    if type(status) is not str or status not in ("paused", "failed"):
        return None
    code = "diagnose_unknown"
    if type(reason) is str:
        for group, reasons in _RECOVERY_GROUPS.items():
            if reason in reasons:
                code = group
                break
    return {"recommendation": code, "reason": RECOVERY_ADVICE[code],
            "execution_authorized": False, "retry_authorized": False}
