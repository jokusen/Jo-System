#!/usr/bin/env python3
"""Read-only JoTasks job/report adapter for the JoControl development overview.

This module cannot enqueue, pause, delete or run tasks. It never imports the
JoTasks worker and never opens its database with write permissions.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import subprocess
import os
import json

from jocontrol_handoff import KIND as HANDOFF_KIND, PREFIX as HANDOFF_PREFIX
from jocontrol_forms import REQUEST_ID
import re
from jocontrol_trends import summarize
from ai_software import correction_draft

DEFAULT_DB = Path.home() / ".local/share/jotasks-reference/jobs.sqlite3"
MAX_JOBS = 30
MAX_JOB_PAGE = 999_999_999
MAX_RESULT_CHARS = 1500
MAX_TEST_RUNS = 12
MAX_SYNC_ATTENTION = 10

PROVIDER_BLOCKERS = {
    "RATE_LIMITED": "KI-Kontingent / Ratenlimit erreicht. Kein automatischer Neuversuch; neuer geprüfter Auftrag erforderlich.",
    "APPSERVER_HARD_BUDGET_UNAVAILABLE": "Kein nachgewiesenes hartes KI-Budget. Modellaufruf gesperrt.",
    "APPSERVER_FRESH_GRANT_REQUIRED": "Neue gültige Freigabe erforderlich. Kein automatischer Start.",
    "APPSERVER_GRANT_NOT_CLAIMED": "Freigabe nicht gebunden. Kein automatischer Start.",
    "OWNER_RESTART_NO_REPLAY": "Unterbrochener KI-Auftrag: Ausgang unklar. Kein automatischer Neustart.",
    "EXECUTION_OR_STORAGE_UNCERTAIN": "Ausführung oder Speicherung unklar. Prüfung erforderlich.",
    "RUNTIME_NOT_AUTHORIZED": "Laufzeit nicht freigegeben. Keine automatische Ausführung.",
    "EXECUTOR_NOT_AUTHORIZED": "Ausführungsweg nicht freigegeben. Keine automatische Ausführung.",
    "EXTERNAL_REQUEST_NOT_AUTHORIZED": "Externer Auftrag nicht freigegeben. Keine automatische Ausführung.",
    "RESOURCE_LIMITER_UNAVAILABLE": "Testumgebung: vertrauenswürdige Ressourcenbegrenzung fehlt.",
    "WALL_LIMITER_UNAVAILABLE": "Testumgebung: vertrauenswürdige Zeitbegrenzung fehlt.",
    "UNTRUSTED_OR_MISSING_CLI": "Testumgebung: vertrauenswürdiges CLI fehlt.",
    "UNTRUSTED_SCRATCH_ROOT": "Testumgebung: Arbeitsverzeichnis nicht vertrauenswürdig.",
    "PTY_SPAWN_FAILED": "Testumgebung: Terminalstart fehlgeschlagen.",
    "PROJECT_CONFIG_NOT_ADMITTED": "Projektkonfiguration nicht zugelassen. Kein automatischer Start.",
    "TIMED_OUT": "Zeitgrenze erreicht. Ursache noch nicht bestimmt; kein automatischer Neuversuch.",
    "FUNCTIONAL_RESULT_UNAVAILABLE": "Funktionsnachweis fehlt. Ursache nicht bestätigt.",
    "DELIVERY_RECEIPT_MISSING": "Liefernachweis fehlt. Keine bestätigte Auslieferung.",
    "REPLAY_FORBIDDEN": "Wiederholung gesperrt. Ausgang prüfen.",
    "FUNCTIONAL_TEST_REJECTED": "Funktionstest hat den Kandidaten abgelehnt. Konkrete Fehlerursache noch zu prüfen.",
    "FUNCTIONAL_SANDBOX_UNAVAILABLE": "Testumgebung: Funktionsprüf-Sandbox nicht verfügbar.",
    "FUNCTIONAL_SANDBOX_OR_RECEIPT_UNVERIFIED": "Funktionsprüfung oder Nachweis nicht verifiziert. Ursache unbekannt.",
    "FUNCTIONAL_VERIFIER_UNAVAILABLE": "Testumgebung: Funktionsprüfer nicht verfügbar.",
    "FUNCTIONAL_VERIFIER_HASH_CHANGED": "Prüfer verändert. Vertrauensnachweis fehlt.",
}

# These are local delivery phases, never live GitHub confirmation or execution
# state. Use the same terminal GitHub job boundary as the existing worker.
LEGACY_SYNC_SCOPE = "j.origin='github' AND j.status IN ('done','failed')"
LEGACY_SYNC_STATES = ("unsent", "uncertain", "label_pending", "complete",
                      "invalid_ref", "unknown")
LEGACY_SYNC_STATE_SQL = """CASE WHEN NOT COALESCE((""" + LEGACY_SYNC_SCOPE + """),0)
    THEN NULL
    WHEN j.source_ref IS NULL OR typeof(j.source_ref)!='text'
      OR length(j.source_ref) NOT BETWEEN 8 AND 23
      OR substr(j.source_ref,1,7)!='github:'
      OR substr(j.source_ref,8,1) NOT GLOB '[1-9]'
      OR substr(j.source_ref,8) GLOB '*[^0-9]*'
      OR instr(j.source_ref,char(0))!=0 THEN 'invalid_ref'
    WHEN typeof(j.github_synced)!='integer' THEN 'unknown'
    WHEN j.github_synced=0 THEN 'unsent'
    WHEN j.github_synced=-1 THEN 'uncertain'
    WHEN j.github_synced=-2 THEN 'label_pending'
    WHEN j.github_synced=1 THEN 'complete'
    ELSE 'unknown' END"""
# Match the former JoControl filters, including failed attempts of recurring jobs.
JOB_FILTERS = {
    "all": "1",
    "queued": "j.status IN ('running','queued','paused')",
    "failed": "(j.status='failed' OR j.last_outcome='failed')",
    "done": "j.status='done'",
    "paused": "j.status='paused'",
    "cancelled": "j.status='cancelled'",
}


def worker_state() -> dict:
    """Passive systemd health check, independent of SQLite snapshot freshness."""
    if os.name != "posix" or not hasattr(os, "getuid"):
        # Windows clients never manage the linux JoTasks service.
        return {"state": "unknown", "substate": ""}
    env = os.environ.copy()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    try:
        result = subprocess.run(
            ["systemctl", "--user", "show", "jotasks.service",
             "-p", "ActiveState", "-p", "SubState", "-p", "Result"],
            capture_output=True, text=True, timeout=2, check=True, env=env,
        )
        attrs = dict(line.split("=", 1) for line in result.stdout.splitlines()
                     if "=" in line)
        state = attrs.get("ActiveState", "unknown")
        if state not in {"active", "inactive", "failed", "activating", "deactivating"}:
            state = "unknown"
        return {"state": state, "substate": attrs.get("SubState", "")[:40]}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {"state": "unknown", "substate": ""}



# Read-only UI presentation; a DB receipt is not fresh GitHub evidence.
# Only the fixed harmless acceptance repository may produce a clickable link.
_SMOKE_REPO = "jo-reference-owner/jotasks-reference-smoke"
_SHA40 = re.compile(r"[0-9a-f]{40}\Z")


def _verified_delivery_link(row: sqlite3.Row) -> str | None:
    if (row["kind"] != "codex_owner_v1" or row["status"] != "done"
            or row["last_outcome"] != "delivered"
            or row["task_phase"] != "DELIVERED"
            or row["delivery_phase"] != "VERIFIED"
            or not row["delivery_receipt"]
            or row["delivery_receipt"] != row["result"]):
        return None
    try:
        evidence = json.loads(row["result"])
    except (TypeError, ValueError):
        return None
    if type(evidence) is not dict:
        return None
    pr = evidence.get("pr_number")
    sha = evidence.get("commit_sha")
    if (evidence.get("schema") != "jotasks-github-delivery-v1"
            or evidence.get("repository") != _SMOKE_REPO
            or evidence.get("outcome") != "delivered"
            or evidence.get("ci_verified") is not True
            or evidence.get("hardware_action") != "NONE"
            or type(pr) is not int or not 1 <= pr <= 999999
            or type(sha) is not str or _SHA40.fullmatch(sha) is None
            or row["delivery_commit_sha"] != sha
            or type(row["delivery_pr_number"]) is not int
            or row["delivery_pr_number"] != pr):
        return None
        return None
    expected = f"https://github.com/{_SMOKE_REPO}/pull/{pr}"
    if evidence.get("pr_url") != expected:
        return None
    ci = evidence.get("ci")
    if ci is not None and (type(ci) is not dict
            or ci.get("head") != sha
            or ci.get("steps_verified") is not True
            or ci.get("attempt") != 1
            or evidence.get("cleanup_verified") is not True):
        return None
    return expected


def open_read_only(db_path):
    path = Path(db_path)
    if path.is_symlink() or not path.is_file():
        raise OSError("JoTasks-Datenbank nicht erreichbar")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)
    conn.row_factory = sqlite3.Row
    return conn


def native_batch_summary(raw):
    """Bounded owner-record observation; never a grant or CI authority."""
    try:
        if len(raw.encode()) > 4 * 1024 * 1024:
            return None
        state = json.loads(raw)
        prepared = state["grant"]["prepared"]
        receipts = state["receipts"]
        index = state["index"]
        phase = state["phase"]
        if (type(prepared) is not list or not 1 <= len(prepared) <= 30
                or type(receipts) is not list or type(index) is not int
                or not 0 <= index <= len(prepared) or len(receipts) != index
                or phase not in ("ready", "dispatching", "await_ci", "done", "failed")):
            return None
        if phase == "done" and index != len(prepared):
            return None
        deliveries = []
        for task, receipt in zip(prepared[:index], receipts):
            if type(task) is not dict or type(receipt) is not dict:
                continue
            proof = receipt.get("proof")
            pr = task.get("work_pr")
            if (type(pr) is int and 1 <= pr <= 9999999 and type(proof) is dict
                    and proof.get("ci") == "passed"
                    and type(proof.get("run")) is int and proof["run"] > 0
                    and type(proof.get("head")) is str
                    and re.fullmatch(r"[a-f0-9]{40}", proof["head"])
                    and proof["head"] == receipt.get("head")):
                deliveries.append({"pr": pr, "run": proof["run"]})
        return {"completed": index, "total": len(prepared), "phase": phase,
                "deliveries": deliveries}
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def tasks_snapshot(db_path: Path = DEFAULT_DB, *, job_filter="all", page=1) -> dict:
    """Return bounded, explicitly read-only data from the local JoTasks store.

    as_of is query time, NOT proof that the JoTasks worker is online.
    Each page is a fresh read snapshot; ordering can change between requests.
    """
    if type(page) is not int or not 1 <= page <= MAX_JOB_PAGE:
        raise ValueError("Ungültige Auftragsseite")
    try:
        conn = open_read_only(db_path)
        try:
            conn.execute("PRAGMA query_only=ON")
            # Keep the totals and bounded rows on the same read snapshot.
            conn.execute("BEGIN")
            counts = {
                str(row["status"]): int(row["n"])
                for row in conn.execute(
                    "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"
                )
            }
            matched_total = int(conn.execute(
                "SELECT COUNT(*) FROM jobs j WHERE " + JOB_FILTERS[job_filter]
            ).fetchone()[0])
            page_count = max(1, (matched_total + MAX_JOBS - 1) // MAX_JOBS)
            page = min(page, page_count)
            offset = (page - 1) * MAX_JOBS
            history_present = bool(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_runs'"
            ).fetchone())
            test_runs = []
            if history_present:
                test_runs = [dict(r) for r in conn.execute(
                    """SELECT id,job_id,attempt,kind,status,started,finished,
                              passed,failed,errors,skipped,duration_ms,
                              git_revision,suite_signature,provenance
                       FROM job_runs WHERE kind='jolight_cpu_smoke'
                       ORDER BY finished DESC,id DESC LIMIT ?""",(MAX_TEST_RUNS,)
                ).fetchall()]
            # A UI link must be bound to the owner-written delivery journal,
            # not to a possibly stale or reconstructed jobs.result alone.
            proof_tables = {
                item[0] for item in conn.execute(
                    """SELECT name FROM sqlite_master WHERE type='table'
                       AND name IN ('github_deliveries','codex_tasks')"""
                )
            }
            has_proof = proof_tables == {'github_deliveries','codex_tasks'}
            task_columns = {r["name"] for r in conn.execute("PRAGMA table_info(codex_tasks)")} if has_proof else set()
            draft_columns = ", ".join(
                ("c." + column if column in task_columns else "NULL") + " AS " + alias
                for column, alias in (("request_id", "task_request_id"),
                    ("contract", "task_contract"), ("cancel_requested", "task_cancelled")))
            proof_columns = (
                """d.receipt AS delivery_receipt,
                   d.phase AS delivery_phase,
                   d.commit_sha AS delivery_commit_sha,
                   d.pr_number AS delivery_pr_number,
                   c.phase AS task_phase, c.receipt AS task_receipt"""
                if has_proof else
                """NULL AS delivery_receipt,
                   NULL AS delivery_phase,
                   NULL AS delivery_commit_sha,
                   NULL AS delivery_pr_number,
                   NULL AS task_phase, NULL AS task_receipt"""
            )
            correction_table = bool(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='codex_correction_drafts'"
            ).fetchone())
            correction_columns = (
                "r.request_id AS correction_request_id, r.draft_sha256 AS correction_sha, "
                "r.draft_json AS correction_json, r.state AS correction_state, r.attempts AS correction_attempts"
                if correction_table else
                "NULL AS correction_request_id, NULL AS correction_sha, NULL AS correction_json, "
                "NULL AS correction_state, NULL AS correction_attempts")
            correction_join = (" LEFT JOIN codex_correction_drafts r ON r.job_id=j.id"
                               if correction_table else "")
            consent_table = bool(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='codex_correction_consents'"
            ).fetchone())
            consent_columns = ("a.draft_sha256 AS consent_sha, a.state AS consent_state, "
                "a.requested_max_attempts AS consent_attempts, a.expires_at AS consent_expiry"
                if consent_table else "NULL AS consent_sha, NULL AS consent_state, "
                "NULL AS consent_attempts, NULL AS consent_expiry")
            consent_join = (" LEFT JOIN codex_correction_consents a ON a.job_id=j.id"
                            if consent_table else "")
            proof_joins = (
                """LEFT JOIN github_deliveries d ON d.job_id=j.id
                   LEFT JOIN codex_tasks c ON c.job_id=j.id"""
                if has_proof else ""
            )
            job_columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
            source_ref = "j.source_ref" if "source_ref" in job_columns else "NULL AS source_ref"
            # Old stores may not expose both columns. Missing data must not
            # be presented as a healthy zero-backlog state.
            sync_available = {"source_ref", "github_synced"} <= job_columns
            sync_state = (LEGACY_SYNC_STATE_SQL if sync_available else
                          "CASE WHEN " + LEGACY_SYNC_SCOPE + " THEN 'unknown' ELSE NULL END")
            legacy_sync = {"available": sync_available}
            if sync_available:
                sync_counts = {key: 0 for key in LEGACY_SYNC_STATES}
                for entry in conn.execute(
                    "SELECT " + sync_state + " AS phase, COUNT(*) AS n FROM jobs j"
                    " WHERE " + LEGACY_SYNC_SCOPE + " GROUP BY phase"
                ):
                    sync_counts[entry["phase"]] = int(entry["n"])
                attention = [dict(entry) for entry in conn.execute(
                    "SELECT id, " + sync_state + " AS phase FROM jobs j WHERE "
                    + LEGACY_SYNC_SCOPE +
                    " AND (" + sync_state + ") IN ('uncertain','invalid_ref','unknown')"
                    " ORDER BY id LIMIT ?", (MAX_SYNC_ATTENTION,)
                )]
                legacy_sync.update(counts=sync_counts, attention=attention,
                    attention_total=sum(sync_counts[k] for k in ("uncertain","invalid_ref","unknown")))
            # The current development parent is independent of historical
            # priority, filtering and pagination. Never expose its raw grant.
            focus = conn.execute(
                """SELECT id, title, kind, status, priority, last_outcome, result
                   FROM jobs WHERE kind IN (?, ?, ?)
                   AND NOT (status='paused' AND last_outcome='project_backlog_waiting')
                   ORDER BY CASE WHEN status IN ('queued','running') THEN 0 ELSE 1 END,
                            id DESC LIMIT 1""",
                ("native_development_plan_v1", "native_development_batch_v1", "native_project_development_v1"),
            ).fetchone()
            waiting = conn.execute("SELECT id,priority,result FROM jobs WHERE kind='native_project_development_v1' AND status='paused' AND last_outcome='project_backlog_waiting' ORDER BY priority DESC,id").fetchall()
            rows = conn.execute(
                """SELECT j.id, j.title, j.kind, j.status, j.priority,
                          j.origin, j.created, j.started, j.finished, j.due,
                          j.repeat_seconds, j.attempts, j.last_outcome,
                          j.result, """ + source_ref + ", " + sync_state +
                " AS legacy_sync_state, " + proof_columns + ", " + draft_columns + ", " + correction_columns + ", " + consent_columns +
                """ FROM jobs j """ + proof_joins + correction_join + consent_join +
                " WHERE " + JOB_FILTERS[job_filter] +
                """ ORDER BY CASE j.status
                        WHEN 'running' THEN 0 WHEN 'queued' THEN 1
                        WHEN 'paused' THEN 2 ELSE 3 END,
                        j.priority DESC, j.id DESC LIMIT ? OFFSET ?""",
                (MAX_JOBS, offset),
            ).fetchall()
        finally:
            conn.close()
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise RuntimeError("JoTasks-Datenbank nicht lesbar") from exc

    jobs = []
    for row in rows:
        result = row["result"] if isinstance(row["result"], str) else ""
        jobs.append({
            "id": int(row["id"]),
            "title": str(row["title"])[:120],
            "kind": str(row["kind"])[:64],
            "status": str(row["status"])[:32],
            "priority": int(row["priority"]),
            "origin": str(row["origin"])[:32],
            "created": row["created"],
            "started": row["started"],
            "finished": row["finished"],
            "due": row["due"],
            "repeat_seconds": row["repeat_seconds"],
            "attempts": int(row["attempts"]),
            "last_outcome": str(row["last_outcome"] or "")[:32],
            "result_excerpt": result[:MAX_RESULT_CHARS],
            "result_truncated": len(result) > MAX_RESULT_CHARS,
            "delivery_pr_url": _verified_delivery_link(row),
        })
        if row["kind"]=="native_development_plan_v1":
            from antigravity_planning import summary
            jobs[-1]["native_plan"]=summary(result)
            jobs[-1]["result_excerpt"]=""
            jobs[-1]["result_truncated"]=False
        if row["kind"]=="native_development_batch_v1":
            jobs[-1]["native_batch"]=native_batch_summary(result)
            jobs[-1]["result_excerpt"]=""
            jobs[-1]["result_truncated"]=False
        if row["kind"]=="native_project_development_v1":
            from antigravity_project import summary
            jobs[-1]["native_project"]=summary(result)
            jobs[-1]["result_excerpt"]=""
            jobs[-1]["result_truncated"]=False
        if row["legacy_sync_state"] in LEGACY_SYNC_STATES:
            jobs[-1]["legacy_sync_state"] = row["legacy_sync_state"]
        # Only an exact owner-written receipt may produce a diagnostic.
        if (row["kind"] == "codex_owner_v1" and row["task_receipt"]
                and row["task_receipt"] == result and len(result) <= 65536):
            try:
                proof = json.loads(result)
            except (ValueError, TypeError):
                proof = None
            if (type(proof) is dict and proof.get("schema") == "jotasks-codex-v1"
                    and proof.get("phase") == row["task_phase"]
                    and proof.get("hardware_action") == "NONE"):
                reason = proof.get("reason")
                # Nested functional observations are accepted only from the
                # matching owner checkpoint, never from generic result text.
                if (reason == "APPSERVER_RESULT_REQUIRES_VALIDATION"
                        and row["task_phase"] == "VALIDATION_REQUIRED"):
                    functional = proof.get("functional_reason")
                    state = proof.get("functional_tests")
                    receipt = proof.get("functional_receipt")
                    if (functional == "FUNCTIONAL_TEST_REJECTED" and state == "FAILED"
                            and type(receipt) is dict
                            and receipt.get("schema") == "jotasks-functional-gate-v1"
                            and receipt.get("functional_pass") is False
                            and receipt.get("error_class") in ("AssertionError","ValueError","TypeError")
                            and type(proof.get("task_id")) is str
                            and REQUEST_ID.fullmatch(proof["task_id"])
                            and receipt.get("task_id") == proof["task_id"]
                            and type(proof.get("parent_sha")) is str
                            and _SHA40.fullmatch(proof["parent_sha"])
                            and receipt.get("parent_sha") == proof["parent_sha"]
                            and all(type(receipt.get(k)) is str and re.fullmatch(r"[a-f0-9]{64}", receipt[k])
                                    for k in ("source_sha256","verifier_sha256"))):
                        reason = functional
                    elif (state == "BLOCKED" and type(functional) is str
                          and functional in ("FUNCTIONAL_SANDBOX_UNAVAILABLE",
                              "FUNCTIONAL_SANDBOX_OR_RECEIPT_UNVERIFIED",
                              "FUNCTIONAL_VERIFIER_UNAVAILABLE","FUNCTIONAL_VERIFIER_HASH_CHANGED")):
                        reason = functional
                if (type(reason) is str and reason in PROVIDER_BLOCKERS
                        and (not reason.startswith("FUNCTIONAL_") or
                             reason == "FUNCTIONAL_RESULT_UNAVAILABLE" or
                             proof.get("reason") == "APPSERVER_RESULT_REQUIRES_VALIDATION")):
                    jobs[-1]["provider_blocker"] = reason
                    if reason == "FUNCTIONAL_TEST_REJECTED":
                        raw_contract = row["task_contract"]
                        try:
                            contract = json.loads(raw_contract) if (type(raw_contract) is str
                                and len(raw_contract) <= 4096) else None
                        except (ValueError,TypeError,RecursionError):
                            contract = None
                        draft = correction_draft(job_id=row["id"], status=row["status"],
                            phase=row["task_phase"], request_id=row["task_request_id"],
                            source_ref=row["source_ref"], cancelled=row["task_cancelled"],
                            contract=contract, proof=proof)
                        if draft is not None:
                            jobs[-1]["correction_draft"] = draft
                            saved = row["correction_sha"]
                            if saved is None:
                                jobs[-1]["correction_registration"] = "preview_only"
                            elif (row["correction_request_id"] == draft["request_id"]
                                  and saved == draft["draft_sha256"]
                                  and row["correction_json"] == json.dumps(draft,sort_keys=True,
                                      separators=(",",":"),ensure_ascii=True)
                                  and row["correction_state"] == "BLOCKED_NO_EXECUTION"
                                  and row["correction_attempts"] == 0):
                                jobs[-1]["correction_registration"] = "registered_blocked"
                                if row["consent_sha"] is None:
                                    jobs[-1]["correction_consent"] = ("not_recorded" if consent_table else "unavailable")
                                elif (row["consent_sha"]==draft["draft_sha256"]
                                      and row["consent_state"]=="CONSENT_RECORDED_EXECUTION_BLOCKED"
                                      and row["consent_attempts"]==1
                                      and type(row["consent_expiry"]) is int):
                                    jobs[-1]["correction_consent"] = "recorded_blocked"
                                else:
                                    jobs[-1]["correction_consent"] = "conflict_blocked"
                            else:
                                jobs[-1]["correction_registration"] = "conflict_blocked"
        if row["kind"] == HANDOFF_KIND and isinstance(row["source_ref"], str):
            ref = row["source_ref"]
            if ref.startswith("manual-work-v2:"):
                from project_work_binding import stored_review_summary
                jobs[-1]["project_review"] = stored_review_summary(result, ref,
                    status=row["status"], attempts=row["attempts"], origin=row["origin"])
                jobs[-1]["result_excerpt"] = ""
                jobs[-1]["result_truncated"] = False
            elif ref.startswith(HANDOFF_PREFIX) and REQUEST_ID.fullmatch(ref[len(HANDOFF_PREFIX):]):
                request_id = ref[len(HANDOFF_PREFIX):]
                jobs[-1]["handoff_id"] = request_id
                if row["origin"] == "jocontrol" and row["status"] == "paused" and row["attempts"] == 0:
                    from jocontrol_work_pilot import verified_observation
                    try:
                        observation = verified_observation(
                            {"id":row["id"], "status":row["status"], "record":json.loads(result)},
                            request_id)
                        if observation is not None:
                            jobs[-1]["work_event_observation"] = observation
                    except (ValueError, TypeError):
                        pass
    current_development = None
    if focus is not None:
        current_development = {
            "id": int(focus["id"]), "title": str(focus["title"])[:120],
            "kind": str(focus["kind"]), "status": str(focus["status"]),
            "priority": int(focus["priority"]),
            "last_outcome": str(focus["last_outcome"] or "")[:100],
        }
        raw = focus["result"] if isinstance(focus["result"], str) else ""
        if focus["kind"]=="native_development_plan_v1":
            from antigravity_planning import summary
            current_development["native_plan"]=summary(raw)
        elif focus["kind"]=="native_project_development_v1":
            from antigravity_project import summary
            current_development["native_project"]=summary(raw)
        else:
            current_development["native_batch"]=native_batch_summary(raw)
    backlog=[]
    from antigravity_project import summary as project_summary, project_for, backlog_lane
    for entry in waiting:
        observed=project_summary(entry["result"])
        if observed is not None:
            goal=observed["goal"]
            backlog.append({"id":entry["id"],"priority":entry["priority"],"goal":goal,
                            "lane":backlog_lane(project_for(goal),goal)})
    backlog.sort(key=lambda x:(x["lane"],-x["priority"],x["id"]))
    backlog=backlog[:30]
    return {
        "development_backlog": backlog,
        "current_development": current_development,
        "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "jotasks_sqlite_read_only",
        "worker_online": None,  # Legacy: do not derive this from SQLite.
        "worker": worker_state(),  # Independent passive user-systemd query.
        "total": sum(counts.values()),
        "matched_total": matched_total,
        "job_page": page,
        "job_page_count": page_count,
        "counts": {key: counts.get(key, 0) for key in
                   ("running", "queued", "paused", "done", "failed", "cancelled")},
        "jobs": jobs,
        "legacy_github_sync": legacy_sync,
        "test_history": {
            "available": history_present,
            "runs": test_runs,
            "comparison": summarize(test_runs),
            "limited": len(test_runs)==MAX_TEST_RUNS,
        },
        "limited": sum(counts.values()) > len(jobs),
    }
