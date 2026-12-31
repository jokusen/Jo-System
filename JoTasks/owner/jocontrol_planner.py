#!/usr/bin/env python3
"""Read-only, fail-closed adapter for JoTasks' optional planner preview.

No queue writes, no HTTP requests and no user-provided commands. JoTasks must
first have an independently reviewed/installed planner_preview.py.
"""
import json
from pathlib import Path
import subprocess
import sys
import control
import host_observation
import kernel_observation
import tap_observation
import tap_closeout_observation

PLANNER = Path(__file__).resolve().parent / "planner_preview.py"  # Follow the exact installed JoTasks owner release.
MAX_OUTPUT = 48_000
MAX_ROWS = 20


def planner_snapshot(path: Path = PLANNER, *, data_dir: Path | None = None) -> dict:
    """Run only the trusted fixed preview script, never the worker or a shell."""
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise RuntimeError("JoTasks-Planner nicht installiert")
    # Only the existing owner-selected directory is forwarded; no inherited
    # credentials or other process environment and no request-supplied path.
    selected_data = Path(control.DATA if data_dir is None else data_dir).absolute()
    try:
        completed = subprocess.run(
            [sys.executable, str(path)], shell=False,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=3, check=False,
            env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
                 "JOTASKS_DATA": str(selected_data)},
        )
        if completed.returncode != 0 or len(completed.stdout) > MAX_OUTPUT:
            raise RuntimeError("JoTasks-Planner nicht verfügbar")
        data = json.loads(completed.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise RuntimeError("JoTasks-Planner nicht verfügbar") from exc
    if (not isinstance(data, dict) or data.get("schema") != "jocontrol-preview-v1"
            or data.get("mode") != "read_only_dry_run"
            or type(data.get("host_verified_stable")) is not bool
            or data.get("rescue_state") not in {"active", "inactive", "unknown"}):
        raise RuntimeError("JoTasks-Planner liefert ungültige Daten")
    jobs, history = data.get("jobs"), data.get("history")
    if (not isinstance(jobs, list) or not isinstance(history, list)
            or len(jobs) > MAX_ROWS or len(history) > MAX_ROWS):
        raise RuntimeError("JoTasks-Planner liefert ungültige Daten")
    filtered_jobs = []
    for job in jobs:
        if (not isinstance(job, dict)
                or type(job.get("job_id")) is not int or job["job_id"] < 1
                or type(job.get("priority")) is not int
                or not 0 <= job["priority"] <= 100
                or job.get("status") not in {"queued", "running", "paused"}
                or job.get("recommendation") not in {"local", "defer", "blocked", "external_candidate"}
                or not isinstance(job.get("kind"), str) or len(job["kind"]) > 64
                or not isinstance(job.get("reason"), str) or len(job["reason"]) > 180):
            raise RuntimeError("JoTasks-Planner liefert ungültige Daten")
        filtered_jobs.append({key: job[key] for key in
            ("job_id", "kind", "priority", "status", "recommendation", "reason")})
    try:
        observed = host_observation.validate(data["host_observation"]) if "host_observation" in data else None
    except (ValueError, TypeError, OverflowError) as exc:
        raise RuntimeError("JoTasks-Planner liefert ungültige Ressourcenmesswerte") from exc
    tap,binding = tap_observation.read_with_binding() if path == PLANNER else (tap_observation.unknown(),None)
    closeout,tap_history = tap_closeout_observation.read_pair(binding)
    return {
        "host_observation": observed,
        "kernel_observation": kernel_observation.read() if path == PLANNER else kernel_observation.unknown(),
        "tap_observation": tap,
        "tap_closeout_observation": closeout,
        "tap_closeout_history": tap_history,
        "schema": "jocontrol-preview-v1",
        "mode": "read_only_dry_run",
        "host_verified_stable": data["host_verified_stable"],
        "rescue_state": data["rescue_state"],
        "jobs": filtered_jobs,
        # History is already displayed by the existing JoControl test-history
        # view. Avoid creating a second potentially inconsistent UI.
        "history_rows_seen": len(history),
    }
