"""JoTasks run history for safe synthetic CPU tests."""
import hashlib
from pathlib import Path
import re
import subprocess

ROOT = Path("/home/jo-operator/JoStage/JoLightAI")
FILES = ("tests/test_camera_observation.py", "tests/test_vision_fusion.py", "tests/test_vision_cpu_profiles.py")
SUMMARY = re.compile(r"(?m)^([^\n]*?\bin\s+(\d+(?:\.\d+)?)s)\s*$")
COUNT = re.compile(r"(\d+)\s+(passed|failed|errors?|skipped)\b")
KIND = "jolight_cpu_smoke"

def _last_pytest_summary(result):
    if not isinstance(result, str):
        return None
    matched = None
    for candidate in SUMMARY.finditer(result):
        if COUNT.search(candidate.group(1)):
            matched = candidate
    return matched


def sanitized_pytest_summary(result):
    """Only numeric pytest outcome counts and duration; never raw output."""
    m = _last_pytest_summary(result)
    if m is None or len(m.group(1)) > 256:
        return ""
    pieces = [str(int(number)) + " " + kind for number, kind in COUNT.findall(m.group(1))]
    summary = ", ".join(pieces) + " in " + m.group(2) + "s"
    return summary if len(summary) <= 160 else ""


def parse_result(result):
    if not isinstance(result, str):
        result = ""
    m = _last_pytest_summary(result)
    if not m:
        return {"passed": None, "failed": None, "errors": None, "skipped": None, "duration_ms": None}
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    found = False
    for n, kind in COUNT.findall(m.group(1)):
        found = True
        counts["errors" if kind in ("error", "errors") else kind] += int(n)
    if not found:
        return {key: None for key in (*counts, "duration_ms")}
    return {**counts, "duration_ms": round(float(m.group(2)) * 1000)}

def provenance():
    """Bind comparison to selected test contents and current local source."""
    try:
        revision = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3, check=True).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(ROOT), "status", "--porcelain"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3, check=True).stdout
        if dirty or not re.fullmatch("[0-9a-f]{40}", revision):
            revision = ""
        digest = hashlib.sha256()
        for name in FILES:
            digest.update(name.encode() + b"\0" + (ROOT / name).read_bytes())
        return revision, digest.hexdigest()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return "", ""

def create_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS job_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id INTEGER NOT NULL, attempt INTEGER NOT NULL,
        kind TEXT NOT NULL, status TEXT NOT NULL,
        started TEXT, finished TEXT,
        passed INTEGER, failed INTEGER, errors INTEGER, skipped INTEGER,
        duration_ms INTEGER,
        git_revision TEXT NOT NULL DEFAULT '',
        suite_signature TEXT NOT NULL DEFAULT '',
        result_excerpt TEXT NOT NULL DEFAULT '',
        provenance TEXT NOT NULL,
        UNIQUE(job_id, attempt)
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS job_runs_recent ON job_runs(kind,finished DESC,id DESC)")

def capture(conn, *, job_id, attempt, kind, status, started, finished,
            result, revision="", signature="", provenance_type="measured"):
    if kind != KIND:
        return
    metrics = parse_result(result)
    conn.execute("""INSERT OR IGNORE INTO job_runs
        (job_id,attempt,kind,status,started,finished,passed,failed,errors,
         skipped,duration_ms,git_revision,suite_signature,result_excerpt,provenance)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (job_id,attempt,kind,status,started,finished,metrics["passed"],metrics["failed"],
         metrics["errors"],metrics["skipped"],metrics["duration_ms"],
         revision,signature,result[:1200],provenance_type))

def import_last_only(conn):
    """Historical jobs retain only their most recent run; never claim older runs."""
    rows = conn.execute("""SELECT id,attempts,last_outcome,status,started,finished,result
        FROM jobs WHERE kind=? AND attempts>0 AND finished IS NOT NULL AND result!=''""",
        (KIND,)).fetchall()
    for row in rows:
        status = row["last_outcome"] if row["last_outcome"] in ("done","failed") else row["status"]
        if status not in ("done","failed") and row["status"] in ("queued", "running", "paused", "cancelled"):
            # Before last_outcome, queued/paused/cancelled jobs may retain the
            # previous report, as may a new running attempt. Backfill only
            # outcomes supported by both the original exit code and pytest counts.
            lines = row["result"].splitlines()
            metrics = parse_result(row["result"])
            if (row["last_outcome"] in ("", None) and len(lines) >= 2
                    and lines[0].startswith("$ ") and metrics["passed"] is not None):
                exit_match = re.fullmatch(r"Exit (-?\d+)", lines[1].strip())
                if exit_match:
                    exit_code = int(exit_match.group(1))
                    if (exit_code == 0 and metrics["passed"] > 0
                            and metrics["failed"] == 0 and metrics["errors"] == 0):
                        status = "done"
                    elif (exit_code != 0 and
                          (metrics["failed"] > 0 or metrics["errors"] > 0)):
                        status = "failed"
        if status not in ("done","failed"):
            continue
        # Running recurring jobs retain the preceding completed result.
        previous = row["status"] == "running"
        attempt = row["attempts"] - (1 if previous else 0)
        if attempt < 1:
            continue
        capture(conn,job_id=row["id"],attempt=attempt,kind=KIND,
                status=status,started=None if previous else row["started"],finished=row["finished"],
                result=row["result"],provenance_type="legacy_last")
