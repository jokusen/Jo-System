"""Manual Work handoffs in the existing owner. GitHub access is read-only."""
import json
import re
import subprocess

from jocontrol_forms import REQUEST_ID
from jocontrol_software_scope import ScopeRejected, from_form, require_commit_scope

KIND = "manual_work_handoff_v1"
PREFIX = "manual-work:"
REPO = "jo-reference-owner/JoTasks"
GITHUB = "https://github.com/" + REPO
SHA = re.compile(r"[a-f0-9]{40}")
NUMBER = re.compile(r"[1-9][0-9]{0,15}")
REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,254}\Z", re.ASCII)


def scoped_pr_snapshot(pull, record, *, initial=False):
    """Verify the GitHub PR's real BASE independently of the work parent.

    The parent is the existing PR HEAD on which the next delivery commit
    must be made. The pr_base_sha is the DIFFERENT target-branch HEAD.
    GitHub cannot open a pull request with both HEAD and BASE at one SHA.
    Both values are pinned when a scoped handoff is first stored.
    """
    try:
        pr = record["pr"]
        parent = record["parent"]
        head = pull["head"]["sha"]
        base = pull["base"]["sha"]
        ref = pull["base"]["ref"]
        if (type(pr) is not int or pr < 1 or
                type(parent) is not str or not SHA.fullmatch(parent) or
                type(pull.get("number")) is not int or pull["number"] != pr or
                pull["state"] != "open" or pull["draft"] is not True or
                pull["head"]["repo"]["full_name"] != REPO or
                pull["base"]["repo"]["full_name"] != REPO or
                type(head) is not str or not SHA.fullmatch(head) or
                type(base) is not str or not SHA.fullmatch(base) or
                type(ref) is not str or not REF.fullmatch(ref) or
                base == parent):
            raise Conflict("GitHub-PR nicht exakt und sicher zugeordnet.")
        if initial:
            if head != parent:
                raise Conflict("Neuer Softwareauftrag braucht den aktuellen PR-Head.")
            return {"pr_base_sha": base, "pr_base_ref": ref}
        if (record.get("pr_base_sha") != base or
                record.get("pr_base_ref") != ref or
                (type(record.get("pr_base_sha")) is not str or
                 not SHA.fullmatch(record["pr_base_sha"]))):
            raise Conflict("Der gebundene PR-Basisstand hat sich verändert.")
        return head
    except (KeyError, AttributeError, TypeError):
        raise Conflict("GitHub liefert keine verifizierbare PR-Bindung.") from None


def start(conn, fields, at, *, initial_pull=None):
    required = {"request_id", "title", "pr", "parent"}
    extra = set(fields) - required
    declared_scope_keys = {"intent", "paths", "scope_ack"}
    if (not required <= set(fields) or
            extra - declared_scope_keys - {"monitor"} or
            (extra & declared_scope_keys and (extra & declared_scope_keys) != declared_scope_keys)):
        raise ValueError("Auftragsformat ungültig.")
    if "monitor" in fields and fields["monitor"] != "on":
        raise ValueError("GitHub-Überwachung ungültig.")
    monitor = fields.get("monitor") == "on"
    request_id, title, pr, parent = (fields[key] for key in ("request_id", "title", "pr", "parent"))
    title = title.strip()
    if (not REQUEST_ID.fullmatch(request_id) or not 1 <= len(title) <= 120
            or not title.isprintable() or not NUMBER.fullmatch(pr) or not SHA.fullmatch(parent)):
        raise ValueError("Aufgabe, PR-Nummer oder Ausgangscommit ungültig.")
    ref = PREFIX + request_id
    record = {"pr": int(pr), "parent": parent}
    if declared_scope_keys <= set(fields):
        try:
            record["scope"] = from_form(
                {key: fields[key] for key in declared_scope_keys},
                pr=int(pr), parent=parent)
        except ScopeRejected:
            raise ValueError("Softwareumfang ungültig oder nicht bestätigt.") from None
    if monitor:
        record["monitor"] = True
    # Idempotent retries must not request fresh GitHub metadata after the PR
    # has moved. They may only recover the exact existing owner record.
    existing = load(conn, request_id)
    if existing is not None:
        expected = {k: v for k, v in existing["record"].items()
                    if k not in ("pr_base_sha", "pr_base_ref", "approval", "proof", "source_receipt", "work_pilot_preparation", "work_event_observation")}
        if (existing["title"] != title or expected != record or
                ("scope" in record and
                 not (isinstance(existing["record"].get("pr_base_sha"), str) and
                      isinstance(existing["record"].get("pr_base_ref"), str)))):
            raise Conflict("Die Kennung gehört bereits zu einem anderen Auftrag.")
        return request_id
    if "scope" in record:
        pull = (_read(limited_gh, f"/pulls/{record['pr']}")
                if initial_pull is None else initial_pull)
        record.update(scoped_pr_snapshot(pull, record, initial=True))
    conn.execute("""INSERT INTO jobs(kind,title,status,origin,source_ref,created,result)
                    SELECT ?,?,'paused','jocontrol',?,?,?
                    WHERE NOT EXISTS (
                      SELECT 1 FROM jobs WHERE kind=? AND origin='jocontrol'
                      AND CASE WHEN json_valid(result) THEN
                        json_type(result, '$.issue_binding')='object'
                        AND json_extract(result, '$.pr')=?
                      ELSE 0 END)
                    ON CONFLICT(source_ref) DO NOTHING""",
                 (KIND, title, ref, at, json.dumps(record), KIND, record["pr"]))
    row = load(conn, request_id)
    if (row is None or row["title"] != title
            or any(row["record"].get(key) != value for key, value in record.items())
            or bool(row["record"].get("monitor", False)) != monitor
            or row["record"].get("scope") != record.get("scope")):
        raise Conflict("Die Kennung gehört bereits zu einem anderen Auftrag.")
    return request_id


def load(conn, request_id):
    if not REQUEST_ID.fullmatch(request_id):
        raise ValueError("Auftragskennung ungültig.")
    row = conn.execute("SELECT id,title,status,result FROM jobs WHERE source_ref=? AND kind=?",
                       (PREFIX + request_id, KIND)).fetchone()
    if row is None:
        return None
    return dict(row) | {"record": json.loads(row["result"])}


class Conflict(ValueError):
    pass


def _read(gh, endpoint):
    try:
        response = gh("api", "--hostname", "github.com", "repos/" + REPO + endpoint)
        if response.returncode == 0:
            return json.loads(response.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    raise OSError("GitHub konnte nicht gelesen werden.")


def _verify_source(record, pull, head, gh, *, expected_tree=None, expected_branch=None):
    """Observe the exact bound commit; never grant execution or completion."""
    pr = record["pr"]
    if "scope" in record:
        if scoped_pr_snapshot(pull, record) != head:
            raise Conflict("Der gelieferte Commit entspricht nicht dem PR-Head.")
    elif (pull["number"] != pr or pull["state"] != "open" or pull["draft"] is not True
            or pull["head"]["sha"] != head or pull["head"]["repo"]["full_name"] != REPO
            or pull["base"]["repo"]["full_name"] != REPO):
        raise Conflict("Der Commit gehört nicht zum zugeordneten Draft-PR.")
    commit = _read(gh, f"/commits/{head}")
    if expected_tree is not None or expected_branch is not None:
        if ("scope" not in record or type(expected_tree) is not str
                or not SHA.fullmatch(expected_tree) or type(expected_branch) is not str
                or not REF.fullmatch(expected_branch)
                or pull["head"].get("ref") != expected_branch
                or commit.get("commit", {}).get("tree", {}).get("sha") != expected_tree):
            raise Conflict("Gelieferter Git-Baum oder Arbeitszweig weicht vom geprüften Kandidaten ab.")
    markers = [line for line in commit["commit"]["message"].splitlines()
               if line.startswith("JoTasks-Request:")]
    if (commit["sha"] != head or [parent["sha"] for parent in commit["parents"]] != [record["parent"]]
            or markers != ["JoTasks-Request: " + record["request_id"]]):
        raise Conflict("GitHub bestätigt Ausgangscommit und Auftragskennung nicht.")
    if "scope" in record:
        try:
            require_commit_scope(commit, record["scope"],
                                 pr=pr, parent=record["parent"])
        except ScopeRejected:
            raise Conflict("Die gelieferten Dateien oder die Scope-Kennung sind nicht freigegeben.") from None


def _run_matches(run, pr, head):
    """Only exclude positively identified foreign runs, never ambiguous rows."""
    if (type(run) is not dict or type(run.get("id")) is not int or run["id"] < 1
            or type(run.get("workflow_id")) is not int or run["workflow_id"] < 1
            or type(run.get("event")) is not str or not run["event"]
            or type(run.get("path")) is not str or not run["path"]
            or type(run.get("head_sha")) is not str or not SHA.fullmatch(run["head_sha"])):
        raise Conflict("CI-Laufidentität ist unvollständig.")
    if (run["event"] != "pull_request" or run["workflow_id"] != 990000000002
            or run["path"] != ".github/workflows/regression.yml" or run["head_sha"] != head):
        return False
    associations = run.get("pull_requests")
    if type(associations) is not list:
        raise Conflict("CI-PR-Zuordnung ist unvollständig.")
    # GitHub can explicitly return [] for a closed/merged PR. It cannot
    # prove a match or a foreign PR, so discovery must compare its ID.
    if not associations:
        return None
    matched = False
    for item in associations:
        if (type(item) is not dict or type(item.get("number")) is not int
                or item["number"] < 1 or type(item.get("head")) is not dict
                or type(item["head"].get("sha")) is not str
                or not SHA.fullmatch(item["head"]["sha"])):
            raise Conflict("CI-PR-Zuordnung ist unvollständig.")
        matched = matched or (item["number"] == pr and item["head"]["sha"] == head)
    return matched


def _ci_observation(run):
    """Compare complete snapshots of the same run, including a possible rerun."""
    if (type(run.get("run_attempt")) is not int or run["run_attempt"] < 1
            or type(run.get("status")) is not str or not run["status"]
            or "conclusion" not in run
            or (run["conclusion"] is not None and type(run["conclusion"]) is not str)):
        raise Conflict("CI-Laufzustand ist unvollständig.")
    return run["run_attempt"], run["status"], run["conclusion"]


def _matching_runs(gh, pr, head):
    """Same exact-commit CI discovery for automatic and manual feedback."""
    page = _read(gh, f"/actions/runs?head_sha={head}&event=pull_request&per_page=50")
    # A truncated or inconsistent listing cannot prove the newest run.
    # Do not silently use a partial page or widen the bounded GET budget.
    if (type(page) is not dict or type(page.get("workflow_runs")) is not list
            or type(page.get("total_count")) is not int
            or not 0 <= page["total_count"] <= 50
            or len(page["workflow_runs"]) != page["total_count"]):
        raise OSError("GitHub liefert keine vollständige Liste von CI-Läufen.")
    matching = {}
    identities = {}
    unresolved = set()
    for run in page["workflow_runs"]:
        matched = _run_matches(run, pr, head)
        run_id = run["id"]
        identity = (run["event"], run["workflow_id"], run["path"], run["head_sha"], matched)
        if run_id in identities and identities[run_id] != identity:
            raise Conflict("Widersprüchliche CI-Laufdaten.")
        identities[run_id] = identity
        if matched is None:
            unresolved.add(run_id)
        elif matched:
            observation = _ci_observation(run)
            if run_id in matching and matching[run_id] != observation:
                raise Conflict("Widersprüchliche CI-Laufdaten.")
            matching[run_id] = observation
    # An older explicitly unassociated run cannot supersede the newest
    # positively matched run. A newer/only unknown association can.
    if unresolved and (not matching or max(unresolved) >= max(matching)):
        raise Conflict("Neueste CI-PR-Zuordnung ist unklar.")
    return matching


def evidence(fields, record, gh, at, *, expected_tree=None, expected_branch=None):
    if set(fields) != {"head", "run"} or not SHA.fullmatch(fields["head"]) or not NUMBER.fullmatch(fields["run"]):
        raise ValueError("GitHub-Commit oder CI-Laufnummer ungültig.")
    head, run_id = fields["head"], int(fields["run"])
    pr = record["pr"]
    endpoint = f"/pulls/{pr}"
    try:
        pull = _read(gh, endpoint)
        _verify_source(record, pull, head, gh, expected_tree=expected_tree, expected_branch=expected_branch)
        run = _read(gh, f"/actions/runs/{run_id}")
        if not _run_matches(run, pr, head) or run["id"] != run_id:
            raise Conflict("Der CI-Lauf gehört nicht zum zugeordneten PR und Commit.")
        # Manual feedback must not resurrect an older successful run after
        # a newer failure/pending run. Recheck discovery even for auto mode:
        # a newer CI may have appeared since its first list read.
        matching = _matching_runs(gh, pr, head)
        if not matching or max(matching) != run_id:
            raise Conflict("CI-Lauf ist nicht der neueste zugeordnete Lauf.")
        # A GitHub rerun retains its run ID. Do not accept an older green
        # detail response if discovery now observes a different attempt/state.
        if matching[run_id] != _ci_observation(run):
            raise Conflict("Der CI-Lauf hat sich während der Prüfung geändert.")
        current = _read(gh, endpoint)
        if (current["state"] != "open" or current["draft"] is not True
                or current["head"]["sha"] != head
                or ("scope" in record and scoped_pr_snapshot(current, record) != head)
                or any(current["base"].get(key) != pull["base"].get(key) for key in ("sha", "ref"))
                or current["base"]["repo"]["full_name"] != REPO
                or (expected_branch is not None and current["head"].get("ref") != expected_branch)):
            raise Conflict("Der PR hat sich während der Prüfung geändert.")
        ci = ("pending" if run["status"] != "completed" else
              "passed" if run["conclusion"] == "success" else "failed")
    except (KeyError, TypeError, AttributeError):
        raise OSError("GitHub hat keine vollständigen Prüfdaten geliefert.") from None
    proof = {"head": head, "run": run_id, "ci": ci, "checked": at}
    if ci == "failed":
        conclusion = run["conclusion"]
        # The validated GitHub conclusion is not a root-cause analysis.
        # Store only fixed diagnostic codes, never raw API/log content.
        codes = {"cancelled": "CI_CANCELLED", "timed_out": "CI_TIMED_OUT",
                 "action_required": "CI_ACTION_REQUIRED", "startup_failure": "CI_STARTUP_FAILURE",
                 "neutral": "CI_NO_SUCCESS", "skipped": "CI_NO_SUCCESS", "stale": "CI_NO_SUCCESS"}
        proof["diagnostic_code"] = (codes.get(conclusion, "CI_CAUSE_UNKNOWN")
                                    if type(conclusion) is str else "CI_CAUSE_UNKNOWN")
    return proof


def auto_evidence(record, gh, at, *, expected_tree=None, expected_branch=None):
    """Read the current PR and its newest matching CI run, then reuse strict proof.

    This does not launch a provider or infer a successful delivery. No GitHub
    writes, model calls or job state changes occur during discovery.
    """
    if (type(record) is not dict or type(record.get("pr")) is not int
            or not NUMBER.fullmatch(str(record["pr"]))
            or not SHA.fullmatch(record.get("parent", ""))
            or not REQUEST_ID.fullmatch(record.get("request_id", ""))):
        raise ValueError("Auftragsdaten ungültig.")
    pr = record["pr"]
    pull = _read(gh, f"/pulls/{pr}")
    try:
        head = pull["head"]["sha"]
        if (pull["number"] != pr or pull["state"] != "open"
                or pull["draft"] is not True
                or pull["head"]["repo"]["full_name"] != REPO
                or pull["base"]["repo"]["full_name"] != REPO
                or not isinstance(head, str) or not SHA.fullmatch(head)):
            raise Conflict("Der zugeordnete Draft-PR wurde geändert.")
    except (TypeError, KeyError, AttributeError):
        raise OSError("GitHub liefert unvollständige PR-Daten.") from None
    if "scope" in record:
        scoped_pr_snapshot(pull, record)
    if head == record["parent"]:
        raise Conflict("Noch kein neuer Commit für diesen Auftrag vorhanden.")
    matching = _matching_runs(gh, pr, head)
    if not matching:
        # Legacy/unscoped jobs keep their existing behavior. Only an exact,
        # pre-bound, scoped handoff can receive an interim source observation.
        if "scope" not in record:
            raise Conflict("Für den aktuellen Commit liegt noch kein zugeordneter PR-CI-Lauf vor.")
        try:
            _verify_source(record, pull, head, gh, expected_tree=expected_tree, expected_branch=expected_branch)
            current = _read(gh, f"/pulls/{pr}")
            if (scoped_pr_snapshot(current, record) != head or
                    (expected_branch is not None and current["head"].get("ref") != expected_branch)):
                raise Conflict("Der PR hat sich während der Prüfung geändert.")
        except (KeyError, TypeError, AttributeError):
            raise OSError("GitHub hat keine vollständigen Prüfdaten geliefert.") from None
        return {"head": head, "run": None, "ci": "pending", "checked": at}
    # Never fall back to an older green workflow after a newer failed run.
    return evidence({"head": head, "run": str(max(matching))}, record, gh, at,
                    expected_tree=expected_tree, expected_branch=expected_branch)


def save(conn, row, proof, at):
    if "native_batch_id" in row["record"]:
        raise Conflict("Nur der gebundene native Owner darf diesen Auftrag abschliessen.")
    if row["status"] not in ("paused", "done"):
        raise Conflict("Dieser Auftrag ist nicht mehr offen für Rückmeldungen.")
    # A source observation is not a CI proof. Keep it separate so a rollback
    # to the previous owner can still render the paused job without a fake link.
    record = dict(row["record"])
    # Verified source/CI evidence supersedes advisory event observation.
    record.pop("work_event_observation", None)
    if proof["run"] is None:
        if (row["status"] != "paused" or proof["ci"] != "pending"
                or "scope" not in record or
                (record.get("proof") is not None and record["proof"].get("run") is not None)):
            raise Conflict("Quellcode-Rückmeldung ersetzt keinen CI-Nachweis.")
        record.pop("proof", None)
        record["source_receipt"] = proof
    else:
        record.pop("source_receipt", None)
        record["proof"] = proof
    done = proof["ci"] == "passed"
    updated = conn.execute("""UPDATE jobs SET status=?,last_outcome=?,finished=?,result=?
                              WHERE id=? AND kind=? AND status=? AND result=?""",
                           ("done" if done else "paused",
                            "done" if done else proof["ci"],
                            at if done else None, json.dumps(record),
                            row["id"], KIND, row["status"], row["result"]))
    if updated.rowcount != 1:
        raise Conflict("Der Auftragsstand hat sich geändert. Bitte neu laden.")



def limited_gh(*args):
    """Fixed read-only GitHub transport with a short per-request deadline."""
    if (len(args) != 4 or args[:3] != ("api", "--hostname", "github.com")
            or not args[3].startswith("repos/" + REPO + "/")):
        raise OSError("GitHub-Aufruf nicht zugelassen.")
    return subprocess.run(["gh", *args], text=True, capture_output=True,
                          timeout=6, check=False)


def monitor_once(db_factory, gh, at, after_id=0):
    """One bounded opt-in Work-result check in the existing JoTasks owner.

    Only newly opted-in paused handoffs participate. Legacy paused jobs,
    especially job #29, must never be resumed, updated or silently enrolled.
    Network calls happen outside any SQLite transaction. CAS finalization
    uses the original result and status, rejecting concurrent owner updates.
    """
    if type(after_id) is not int or after_id < 0:
        raise ValueError("Überwachungs-Cursor ungültig.")
    with db_factory() as conn:
        query = """SELECT id,source_ref,result FROM jobs
                   WHERE kind=? AND origin='jocontrol' AND status='paused'
                     AND id>?"""

        def page(lower, upper=None):
            bound = "" if upper is None else " AND id<=?"
            params = (KIND, lower) if upper is None else (KIND, lower, upper)
            return conn.execute(query + bound + " ORDER BY id LIMIT 200", params).fetchall()

        def choose(rows):
            for raw in rows:
                try:
                    record = json.loads(raw["result"])
                    request = raw["source_ref"].removeprefix(PREFIX)
                    if (raw["source_ref"].startswith(PREFIX)
                            and REQUEST_ID.fullmatch(request)
                            and type(record) is dict and record.get("monitor") is True
                            and "native_batch_id" not in record):
                        candidate = load(conn, request)
                        if candidate is not None and candidate["id"] == raw["id"]:
                            return candidate, request
                except (TypeError, ValueError, KeyError, AttributeError):
                    pass
            return None, None

        rows = page(after_id)
        selected, request_id = choose(rows)
        # A short, ineligible tail has exhausted the forward range. Wrap
        # immediately without rescanning that tail or losing a monitor tick.
        # A full page may hide later eligible rows: advance, never wrap early.
        # At most two bounded DB pages and still only one network observation.
        if selected is None and after_id > 0 and len(rows) < 200:
            rows = page(0, after_id)
            selected, request_id = choose(rows)
        cursor = selected["id"] if selected is not None else (rows[-1]["id"] if rows else 0)
    if selected is None:
        return cursor
    try:
        proof = auto_evidence(selected["record"] | {"request_id": request_id}, gh, at)
    except (Conflict, ValueError, TypeError, OSError):
        # Same selected opt-in job, existing monitor cadence, no transition.
        import jocontrol_work_pilot as pilot
        pilot.monitor_observe(db_factory, selected, request_id, gh, at)
    else:
        # A concurrent manual update is not a request for another network read.
        try:
            with db_factory() as conn:
                save(conn, selected, proof, at)
        except (Conflict, ValueError, TypeError, OSError):
            pass
    return cursor
