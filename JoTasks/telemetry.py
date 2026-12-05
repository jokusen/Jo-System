"""Strict, data-minimal JoTask metric envelope. No free-text logs or secrets."""
import math
import re

ALLOWED_METRICS = {
    "duration_ms": (0, 86_400_000),
    "cpu_percent": (0, 100),
    "peak_ram_mib": (0, 1_048_576),
    "passed": (0, 1_000_000),
    "failed": (0, 1_000_000),
    "errors": (0, 1_000_000),
    "io_read_bytes": (0, 10**15),
    "io_write_bytes": (0, 10**15),
    "reported_cost_eur": (0, 100_000),
    "reported_tokens": (0, 1_000_000_000),
}
ALLOWED_ROUTES = {"local", "defer", "external_candidate", "blocked", "external_completed"}
ALLOWED_OUTCOMES = {"planned", "done", "failed", "skipped"}


def event(task_id: str, route: str, outcome: str, metrics: dict,
          *, git_revision: str = "") -> dict:
    """Reject arbitrary payloads. Metric availability is not inferred."""
    if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", task_id):
        raise ValueError("invalid task identifier")
    if route not in ALLOWED_ROUTES or outcome not in ALLOWED_OUTCOMES:
        raise ValueError("unknown route or outcome")
    if not isinstance(git_revision, str) or (git_revision and not re.fullmatch(r"[a-f0-9]{40}", git_revision)):
        raise ValueError("invalid source revision")
    if not isinstance(metrics, dict) or not set(metrics).issubset(ALLOWED_METRICS):
        raise ValueError("unknown or unsafe metrics")
    safe = {}
    for name, value in metrics.items():
        minimum, maximum = ALLOWED_METRICS[name]
        if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
            raise ValueError("invalid measured value")
        if name in {"passed", "failed", "errors", "reported_tokens", "io_read_bytes", "io_write_bytes"} and type(value) is not int:
            raise ValueError("count must be integer")
        safe[name] = value
    return {"schema": "jocontrol-telemetry-v1", "task_id": task_id,
            "route": route, "outcome": outcome,
            "git_revision": git_revision, "metrics": safe}
