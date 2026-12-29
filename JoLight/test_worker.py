from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from typing import Any, Mapping, Sequence

from .engine import LightingEngine
from .fixtures import load_patch
from .lab_control import configuration_digest, normalized_run_configuration, report_session
from .outputs import NullOutput
from .test_fixture_runner import FixtureTestRunner
from .test_models import BuildIdentity, TestAuthorizationScope
from .test_orchestrator import TestOrchestrator
from .test_profiles import load_test_profile, resolve_profile_fixtures
from .test_reporting import TestReportStore, safe_identifier, decode_report_json, read_report_bytes
from .test_dry_runtime import DryRunCameraService, _dry_run_group_runner, _dry_run_learning_runner
from .test_runtime_services import TestRuntimeServices


SPEC_SCHEMA = "jolight.test-worker-spec/v1"
PUBLIC_WORKER_MARKER = "jo-system.public-lab-worker/v1"


class WorkerControlRequest(RuntimeError):
    pass


def _worker_gate(folder: Path):
    # Existing cross-platform nonblocking lock; never signal a PID.
    from .fixture_knowledge import _advisory_file_lock
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("invalid session directory")
    for name in ("worker.lock", ".worker.lock.lock"):
        path = folder / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("invalid worker lock")
    return _advisory_file_lock(folder / "worker.lock")


def _claim_lock(folder: Path) -> Path:
    lock = folder / "worker.lock"
    with lock.open("x", encoding="utf-8") as stream:
        json.dump({"schema": PUBLIC_WORKER_MARKER, "pid": os.getpid()}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    return lock


def _public_marker(path: Path) -> bool:
    try:
        payload = decode_report_json(read_report_bytes(path))
        return isinstance(payload, dict) and payload.get("schema") == PUBLIC_WORKER_MARKER
    except (ValueError, OSError):
        return False


def _control_poll(folder: Path) -> str | None:
    if (folder / "safe-dark.request").exists():
        return "safe_dark_request"
    if (folder / "abort.request").exists():
        return "abort_request"
    return None


def _exit_code(state: str | None, result: str | None) -> int:
    if state == "complete":
        return {"pass": 0, "warn": 1, "fail": 2}.get(result or "", 5)
    if state == "blocked":
        return 3
    if state in {"failed_safe", "recovery_required", "aborted"}:
        return 4
    return 5


def _load_spec(path: Path) -> dict[str, Any]:
    if path.name != "session-spec.json" or path.is_symlink() or path.parent.is_symlink():
        raise ValueError("invalid worker spec path")
    payload = decode_report_json(read_report_bytes(path))
    if not isinstance(payload, dict) or safe_identifier(payload.get("session_id")) != path.parent.name:
        raise ValueError("worker session mismatch")
    if payload.get("schema") != SPEC_SCHEMA:
        raise ValueError("unsupported worker spec")
    if payload.get("dry_run") is not True:
        raise PermissionError("v1 worker accepts dry_run sessions only")
    return payload


def _resource_root() -> Path:
    if getattr(sys, "frozen", False):
        bundled = getattr(sys, "_MEIPASS", None)
        return Path(bundled) if bundled else Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _build_identity(base_dir: Path) -> BuildIdentity:
    actual = None
    dirty = True
    git = shutil.which("git")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    if git and (base_dir / ".git").exists():
        try:
            head = subprocess.run(
                [git, "rev-parse", "HEAD"], cwd=base_dir, text=True, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False,
            )
            value = (head.stdout or "").strip().lower()
            if head.returncode == 0 and len(value) == 40 and all(ch in "0123456789abcdef" for ch in value):
                actual = value
            status = subprocess.run(
                [git, "status", "--porcelain", "--untracked-files=all"], cwd=base_dir, text=True, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False,
            )
            dirty = status.returncode != 0 or bool((status.stdout or "").strip())
        except (OSError, subprocess.TimeoutExpired):
            actual = None
    return BuildIdentity("jo-system-lab-v1", actual or "", dirty)


def _profile_and_patch(profile_id: str):
    if profile_id != "synthetic-rig":
        raise ValueError("unknown public test profile")
    example = _resource_root() / "JoLight" / "examples" / "lab_dry_run"
    return load_test_profile(example / "test_profile.json"), load_patch(str(example / "patch.json"))


def _runtime(spec: dict[str, Any]):
    base_dir = _resource_root()
    profile, patches = _profile_and_patch(spec["profile_id"])
    expected_digest = str(spec.get("configuration_digest") or "")
    snapshot = spec.get("configuration")
    if not expected_digest or not isinstance(snapshot, Mapping):
        raise PermissionError("RUN_CONFIGURATION_SNAPSHOT_REQUIRED")
    if configuration_digest(snapshot) != expected_digest:
        raise PermissionError("RUN_CONFIGURATION_SPEC_MISMATCH")
    active_configuration = normalized_run_configuration(profile, patches, dry_run=True)
    if configuration_digest(active_configuration) != expected_digest:
        raise PermissionError("RUN_CONFIGURATION_CHANGED")
    engine = LightingEngine(patches, NullOutput())
    engine.enable_output_safely()
    cameras = DryRunCameraService()
    services = TestRuntimeServices(
        engine=engine, cameras=cameras, power_switch=None, power_channel_id=None,
        output_backend_name="null", build_identity=_build_identity(base_dir),
    )
    return profile, patches, services


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jolight-test-worker")
    parser.add_argument("session_spec")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(list(argv) if argv is not None else None)
    spec_path = Path(args.session_spec).absolute()
    try:
        spec = _load_spec(spec_path)
        store = TestReportStore(spec_path.parent.parent)
        session_id = spec["session_id"]
        folder = store._session_dir(session_id)
        with _worker_gate(folder):
            if (folder / "worker.lock").exists():
                return 5  # Only the CLI recovery path may finalize an abandoned run.
            if store.read_session(session_id).get("state") not in {"pending", "idle"}:
                return 5
            lock_path = _claim_lock(folder)
            try:
                stored = decode_report_json(read_report_bytes(folder / "run-config.json"))
                if (stored.get("run_id") != session_id
                        or stored.get("configuration_digest") != spec.get("configuration_digest")
                        or stored.get("configuration") != spec.get("configuration")
                        or stored.get("repeat") != {"group_id": spec.get("repeat_group_id"),
                                                    "index": spec.get("repeat_index"),
                                                    "count": spec.get("repeat_count")}):
                    raise PermissionError("WORKER_RUN_CONFIG_MISMATCH")
                profile, patches, services = _runtime(spec)
                return _run_session(spec, store, folder, profile, patches, services)
            finally:
                # A partially written or failed session is not replayable.
                # Preserve the marker until a finalized report is independently readable.
                try:
                    report_session(store, session_id)
                except (ValueError, OSError):
                    pass
                else:
                    lock_path.unlink()
    except Exception:
        return 5


def _run_session(spec, store, folder, profile, patches, services):
    session_id = spec["session_id"]
    orchestrator = TestOrchestrator(
        profile, patches, services, store, FixtureTestRunner(services.engine, services.cameras),
        group_runner=_dry_run_group_runner,
        learning_runner=_dry_run_learning_runner,
        control_poll=lambda: _control_poll(folder),
        session_id=session_id, existing_session=True,
    )
    try:
        waiting = orchestrator.preflight()
        if waiting.state.value != "wait_for_session_auth":
            payload = store.read_session(session_id)
            return _exit_code(payload.get("state"), payload.get("result"))
        fixture_ids = tuple(p.stable_instance_id for p in resolve_profile_fixtures(profile, patches))
        orchestrator.authorize(TestAuthorizationScope(
            session_id, fixture_ids, allow_real_output=False,
            allow_pan_tilt=False, allow_power=False,
        ))
        snapshot = orchestrator.run()
        return _exit_code(snapshot.state.value, snapshot.result.value if snapshot.result else None)
    except WorkerControlRequest as exc:
        snapshot = orchestrator.abort(str(exc))
        return _exit_code(snapshot.state.value, snapshot.result.value if snapshot.result else None)
    except Exception as exc:
        try:
            orchestrator.abort(f"worker_error:{exc}")
        except Exception:
            pass
        return 5
    finally:
        try:
            services.cameras.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
