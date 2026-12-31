"""JoTasks run history for safe synthetic CPU tests."""
import hashlib
import math
from pathlib import Path
import re
import subprocess

ROOT = Path("/home/jo-operator/JoStage/JoLightAI")
FILES = ("tests/test_camera_observation.py", "tests/test_vision_fusion.py", "tests/test_vision_cpu_profiles.py")
KIND = "jolight_cpu_smoke"

MAX_LOG = 2 * 1024 * 1024
MAX_LINE = 256
COUNT = re.compile(r"([0-9]+) (passed|failed|errors?|skipped|warnings?)")
DURATION = re.compile(r"([0-9]+(?:\.[0-9]+)?)s(?: \((?:[0-9]+ days?, )?[0-9]+:[0-5][0-9]:[0-5][0-9]\))?")
FIELDS = ("passed", "failed", "errors", "skipped")
SGR = re.compile(r"\x1b\[[0-9;:]*m")


def _last_pytest_summary(result):
    if not isinstance(result, str) or len(result) > MAX_LOG:
        return None
    matched = None
    for line in result.splitlines():
        # Normalize only terminal text styling; never interpret cursor commands.
        candidate = SGR.sub("", line).strip().strip("=").strip()
        head, sep, elapsed = candidate.rpartition(" in ")
        if sep and head == "no tests ran":
            matched = None
        elif sep and re.match(r"[0-9]+ [A-Za-z]+", head):
            # Keep the last summary-shaped record even if unsupported: do not
            # silently fall back to a preceding valid/green summary.
            matched = (head, elapsed) if len(candidate) <= MAX_LINE else None
    return matched


def _summary_values(result):
    m = _last_pytest_summary(result)
    if m is None:
        return None
    head, elapsed = m
    duration = DURATION.fullmatch(elapsed)
    if duration is None:
        return None
    seconds = float(duration.group(1))
    if not math.isfinite(seconds) or not 0 <= seconds <= 86400:
        return None
    counts = dict.fromkeys(FIELDS, 0)
    pieces = []
    seen = set()
    for part in head.split(", "):
        match = COUNT.fullmatch(part)
        if match is None:
            return None
        number, kind = match.groups()
        key = "errors" if kind in ("error", "errors") else "warnings" if kind in ("warning", "warnings") else kind
        if key in seen or len(number) > 7 or int(number) > 1_000_000:
            return None
        seen.add(key)
        if key != "warnings":
            counts[key] = int(number)
            pieces.append(f"{int(number)} {kind}")
    if not sum(counts.values()):
        return None
    return {**counts, "duration_ms": round(seconds * 1000)}, ", ".join(pieces) + " in " + duration.group(1) + "s"


def sanitized_pytest_summary(result):
    """Only numeric pytest outcome counts and duration; never raw output."""
    value = _summary_values(result)
    return value[1] if value is not None else ""


def parse_result(result):
    value = _summary_values(result)
    return value[0] if value is not None else dict.fromkeys((*FIELDS, "duration_ms"))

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
