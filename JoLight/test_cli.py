from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

from .engine import LightingEngine
from .fixtures import load_patch
from .lab_control import (
    LAB_CONTRACT_SCHEMA,
    build_run_config,
    compare_sessions,
    report_session,
    write_comparison_artifact,
)
from .outputs import NullOutput
from .test_models import BuildIdentity
from .test_profiles import load_test_profile
from .test_reporting import TestReportStore
from .test_worker import _profile_and_patch, _build_identity, _load_spec, _worker_gate, _public_marker
from .test_runtime_services import TestRuntimeServices, static_preflight, unverified_real_hardware_gates


SCHEMA = "jolight.test-cli/v1"
TERMINAL_STATES = {"complete", "blocked", "failed_safe", "recovery_required", "aborted"}
_DETACHED_PROCESSES: list[subprocess.Popen] = []


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _forbidden_io_probe() -> None:
    raise RuntimeError("hardware I/O probe must never run from static CLI preflight")


class _NeverCamera:
    def connect(self):
        _forbidden_io_probe()

    def status(self):
        return {}

    def capture(self, **kwargs):
        _forbidden_io_probe()

    def close(self):
        pass


def _envelope(command: str, *, ok: bool, session_id: str | None = None,
              state: str | None = None, result: str | None = None,
              report_path: str | None = None, errors=(), data=None) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "contract": LAB_CONTRACT_SCHEMA,
        "command": command,
        "ok": bool(ok),
        "run_id": session_id,
        "session_id": session_id,
        "state": state,
        "result": result,
        "report_path": report_path,
        "errors": list(errors),
        "data": {} if data is None else data,
    }


def _exit_code_from_payload(payload: dict[str, Any]) -> int:
    state = str(payload.get("state") or "")
    result = str(payload.get("result") or "")
    if state == "complete":
        return {"pass": 0, "warn": 1, "fail": 2}.get(result, 5)
    if state == "blocked":
        return 3
    if state in {"failed_safe", "recovery_required", "aborted"}:
        return 4
    return 5


def _add_data_run_parser(sub, name: str) -> None:
    run = sub.add_parser(name)
    run.add_argument("--profile", required=True)
    run.add_argument("--repeat", type=int, default=1)
    process_mode = run.add_mutually_exclusive_group()
    process_mode.add_argument("--detach", action="store_true")
    process_mode.add_argument("--wait", action="store_true")
    hardware_mode = run.add_mutually_exclusive_group()
    hardware_mode.add_argument("--real", action="store_true")
    hardware_mode.add_argument("--dry-run", action="store_true")
    run.add_argument("--json", action="store_true")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jolight test")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "list-profiles"):
        item = sub.add_parser(name)
        item.add_argument("--json", action="store_true")
    status = sub.add_parser("status")
    status.add_argument("session_id", nargs="?")
    status.add_argument("--json", action="store_true")
    preflight = sub.add_parser("preflight")
    preflight.add_argument("--profile", required=True)
    preflight_mode = preflight.add_mutually_exclusive_group()
    preflight_mode.add_argument("--real", action="store_true")
    preflight_mode.add_argument("--dry-run", action="store_true")
    preflight.add_argument("--inspect-local", action="store_true")
    preflight.add_argument("--profile-file")
    preflight.add_argument("--patch-file")
    preflight.add_argument("--shelly-host")
    preflight.add_argument("--shelly-device-id")
    preflight.add_argument("--inspect-cameras", action="store_true")
    preflight.add_argument("--calcam-host")
    preflight.add_argument("--kicam-left-id")
    preflight.add_argument("--kicam-right-id")
    preflight.add_argument("--kicam-left-url")
    preflight.add_argument("--kicam-right-url")
    preflight.add_argument("--inspect-dmx-usb", action="store_true")
    preflight.add_argument("--dmx-usb-serial")
    preflight.add_argument("--json", action="store_true")
    _add_data_run_parser(sub, "data-run")
    _add_data_run_parser(sub, "run")
    inspect = sub.add_parser("inspect")
    inspect.add_argument("session_id")
    inspect.add_argument("--json", action="store_true")
    for name in ("abort", "safe-dark"):
        item = sub.add_parser(name)
        item.add_argument("session_id")
        item.add_argument("--json", action="store_true")
    report = sub.add_parser("report")
    report.add_argument("session_id")
    report.add_argument("--json", action="store_true")
    compare = sub.add_parser("compare")
    compare.add_argument("session_ids", nargs="+")
    compare.add_argument("--json", action="store_true")
    return parser


def _list_profiles(command: str) -> dict[str, Any]:
    profile, _ = _profile_and_patch("synthetic-rig")
    return _envelope(command, ok=True, data={"profiles": [
        {"profile_id": profile.profile_id, "version": profile.version}
    ]})


def _preflight(profile_id: str, *, real: bool = False,
               inspect_local: bool = False, shelly_host: str | None = None,
               shelly_device_id: str | None = None,
               inspect_cameras: bool = False,
               calcam_host: str | None = None, kicam_left_id: str | None = None,
               kicam_right_id: str | None = None,
               inspect_dmx_usb: bool = False,
               dmx_usb_serial: str | None = None,
               profile_file: str | None = None, patch_file: str | None = None,
               kicam_left_url: str | None = None, kicam_right_url: str | None = None) -> dict[str, Any]:
    """Static by default; local inspection requires explicit real mode and files."""
    if any(type(value) is not bool for value in (real,inspect_local,inspect_cameras,inspect_dmx_usb)):
        raise ValueError("explicit boolean preflight flags required")
    if any((profile_file,patch_file,kicam_left_url,kicam_right_url)):
        if not (real and inspect_local and profile_file and patch_file):
            raise ValueError("explicit local profile and patch files require real inspection mode")
        if any((kicam_left_url,kicam_right_url)) and not inspect_cameras:
            raise ValueError("camera endpoints require explicit camera inspection")
        from .lab_local_preflight import load_local_inspection_config, inspect_attic_local
        profile,patches=load_local_inspection_config(profile_file,patch_file)
        if profile.profile_id!=profile_id:
            raise ValueError("explicit profile identity mismatch")
        health=unverified_real_hardware_gates()+inspect_attic_local(
            profile,patches,shelly_host=shelly_host,shelly_device_id=shelly_device_id,
            inspect_cameras=inspect_cameras,calcam_host=calcam_host,
            kicam_left_id=kicam_left_id,kicam_right_id=kicam_right_id,
            kicam_left_url=kicam_left_url,kicam_right_url=kicam_right_url,
            inspect_dmx_usb=inspect_dmx_usb,dmx_usb_serial=dmx_usb_serial)
        return _envelope("preflight",ok=False,state="blocked",result="fail",
                         errors=tuple(h.state for h in health if not h.ready),
                         data={"mode":"real","io_mode":"local_observation_only",
                               "simulation_ready":False,"real_hardware_ready":False,
                               "authorization_state":"missing",
                               "health":[{"name":h.name,"state":h.state,"ready":h.ready,
                                          "details":dict(h.details)} for h in health]})
    profile, patches = _profile_and_patch(profile_id)
    engine = LightingEngine(patches, NullOutput())
    services = TestRuntimeServices(
        engine=engine, cameras=_NeverCamera(), power_switch=None, power_channel_id=None,
        output_backend_name="null", build_identity=_build_identity(_repo_root()),
    )
    simulation_health = static_preflight(services, profile)
    simulation_ready = all(item.ready for item in simulation_health)
    # Synthetic build/NullOutput/disabled power are simulation-only facts.
    # Expose them in a separate namespace; never mark real hardware checked.
    real_health = unverified_real_hardware_gates() if real else ()
    local_health = ()
    health = real_health + local_health if real else simulation_health
    errors = [
        item.state for item in simulation_health if not item.ready
    ] if real else []
    errors.extend(item.state for item in health if not item.ready)
    if real and inspect_local:
        errors.append("REAL_LOCAL_INSPECTION_UNAVAILABLE")
    data = {
        "mode": "real" if real else "simulation",
        "io_mode": "static_only",
        "simulation_ready": simulation_ready,
        "real_hardware_ready": False,
        "authorization_state": "missing" if real else "not_requested",
        "health": [
            {"name": h.name, "state": h.state, "ready": h.ready, "details": dict(h.details)}
            for h in health
        ],
    }
    if real:
        data["simulation_health"] = [
            {"name": h.name, "state": h.state, "ready": h.ready, "details": dict(h.details)}
            for h in simulation_health
        ]
    return _envelope(
        "preflight", ok=not errors, state="blocked" if real else "precheck",
        result="fail" if errors else None, errors=errors, data=data,
    )


def _payload_for_session(command: str, session_id: str, store: TestReportStore) -> dict[str, Any]:
    data = store.read_session(session_id)
    if data.get("state") in TERMINAL_STATES:
        if not _terminal_committed(store._session_dir(session_id), data):
            return _envelope(command, ok=False, session_id=session_id,
                             errors=("REPORT_NOT_COMMITTED",), data={"session": data})
    return _envelope(
        command, ok=data.get("state") not in {"blocked", "failed_safe", "recovery_required", "aborted"} and data.get("result") != "fail", session_id=session_id,
        state=data.get("state"), result=data.get("result"),
        report_path=str(store.root / session_id), errors=data.get("errors", ()),
        data={"session": data},
    )


def _latest_session(store: TestReportStore) -> str | None:
    candidates = [p for p in store.root.iterdir() if not p.is_symlink() and p.is_dir() and (p / "session.json").is_file() and not (p / "session.json").is_symlink()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime_ns).name


def _dry_run_recovery_services() -> TestRuntimeServices:
    """Minimal NullOutput runtime used only to finalize an abandoned dry run."""
    return TestRuntimeServices(
        engine=LightingEngine((), NullOutput()), cameras=_NeverCamera(),
        power_switch=None, power_channel_id=None, output_backend_name="null",
        build_identity=BuildIdentity("cli-recovery", "dry-run"),
    )


def _recover_stale_sessions(store: TestReportStore, session_id: str | None = None) -> None:
    """Fail closed for abandoned workers through the supported CLI surface."""
    from .test_orchestrator import recover_unfinished_session
    from .test_worker import _runtime
    from .fixture_knowledge import KnowledgeError

    candidates = ((session_id,) if session_id is not None else
                  tuple(p.name for p in store.root.iterdir()
                        if p.is_dir() and not p.is_symlink() and _public_marker(p / "worker.lock")))
    for session_id in candidates:
        folder = store._session_dir(session_id)
        marker = folder / "worker.lock"
        if not _public_marker(marker):
            continue
        try:
            with _worker_gate(folder):
                if not _public_marker(marker):
                    continue
                spec = _load_spec(folder / "session-spec.json")
                payload = store.read_session(session_id)
                if payload.get("state") in TERMINAL_STATES:
                    # Worker may have died after commit, before marker cleanup.
                    # Never rewrite the completed report; validate then remove the stale marker.
                    report_session(store, session_id)
                    marker.unlink()
                    continue
                # Recovery uses the same restricted runtime and never replays the run.
                try:
                    _, _, services = _runtime(spec)
                except (ValueError, PermissionError, OSError):
                    services = _dry_run_recovery_services()
                recover_unfinished_session(session_id, services, store)
                report_session(store, session_id)
                marker.unlink()
        except (KnowledgeError, OSError, ValueError, RuntimeError):
            # Active/unknown lock or invalid session: leave evidence untouched.
            continue


def _request_control(command: str, session_id: str, store: TestReportStore) -> dict[str, Any]:
    folder = store._session_dir(session_id)
    lock = folder / "worker.lock"
    from .fixture_knowledge import KnowledgeError
    if not _public_marker(lock):
        return _envelope(command, ok=False, session_id=session_id,
                         errors=("NO_ACTIVE_WORKER",), report_path=str(folder))
    try:
        with _worker_gate(folder):
            # Lock available: no active worker.
            return _envelope(command, ok=False, session_id=session_id,
                             errors=("NO_ACTIVE_WORKER",), report_path=str(folder))
    except KnowledgeError:
        pass
    marker = "abort.request" if command == "abort" else "safe-dark.request"
    if store.read_session(session_id).get("state") in TERMINAL_STATES:
        return _envelope(command, ok=False, session_id=session_id, errors=("NO_ACTIVE_WORKER",))
    path = folder / marker
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(command + "\n")
    except FileExistsError:
        if path.is_symlink() or not path.is_file():
            raise ValueError("invalid control marker")
    data = store.read_session(session_id)
    return _envelope(command, ok=True, session_id=session_id,
                     state=data.get("state"), result=data.get("result"), report_path=str(folder))


def _worker_command(spec_path: Path) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--test-worker", str(spec_path)]
    return [sys.executable, "-B", "-m", "JoLight.test_worker", str(spec_path)]


def _spawn_worker(spec_path: Path) -> subprocess.Popen:
    kwargs: dict[str, Any] = {
        "cwd": str(_repo_root()), "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
        "env": os.environ.copy(), "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        kwargs["start_new_session"] = True
    process = subprocess.Popen(_worker_command(spec_path.absolute()), **kwargs)
    _DETACHED_PROCESSES.append(process)
    return process


def _create_run(profile_id: str, store: TestReportStore, *,
                repeat_group_id: str | None = None, repeat_index: int = 1,
                repeat_count: int = 1, command: str = "data-run") -> tuple[str, Path]:
    profile, patches = _profile_and_patch(profile_id)
    session_id = f"test-{uuid.uuid4().hex}"
    store.create(session_id, {
        "schema": "jolight.test-session/v1", "run_id": session_id,
        "session_id": session_id, "profile_id": profile_id,
        "state": "pending", "result": None, "authorized": False,
        "errors": [], "history": ["idle"],
    })
    run_config = build_run_config(
        profile, patches, run_id=session_id, repeat_group_id=repeat_group_id,
        repeat_index=repeat_index, repeat_count=repeat_count, dry_run=True,
    )
    store.write_json(session_id, "run-config.json", run_config)
    spec_path = store.write_json(session_id, "session-spec.json", {
        "schema": "jolight.test-worker-spec/v1", "session_id": session_id,
        "profile_id": profile_id, "dry_run": True,
        "lab_command": command,
        "configuration_digest": run_config["configuration_digest"],
        "configuration": run_config["configuration"],
        "repeat_group_id": repeat_group_id,
        "repeat_index": repeat_index,
        "repeat_count": repeat_count,
    })
    return session_id, spec_path


def _terminal_committed(folder: Path, payload: dict[str, Any]) -> bool:
    if payload.get("state") not in TERMINAL_STATES or (folder / "worker.lock").exists():
        return False
    if (folder / "manifest.json").is_file():
        report_session(TestReportStore(folder.parent), folder.name)
        return True
    return False


def _run_command(profile_id: str, store: TestReportStore, *, detach: bool,
                 command: str = "data-run", repeat_group_id: str | None = None,
                 repeat_index: int = 1, repeat_count: int = 1) -> tuple[int, dict[str, Any]]:
    _recover_stale_sessions(store)
    session_id, spec_path = _create_run(
        profile_id, store, repeat_group_id=repeat_group_id,
        repeat_index=repeat_index, repeat_count=repeat_count, command=command,
    )
    process = _spawn_worker(spec_path)
    folder = store.root / session_id
    claim_deadline = time.monotonic() + 5.0
    while time.monotonic() < claim_deadline:
        current = store.read_session(session_id)
        if (folder / "worker.lock").exists() or current.get("state") != "pending":
            break
        if process.poll() is not None:
            return 5, _envelope(command, ok=False, session_id=session_id,
                                state=current.get("state"), report_path=str(folder),
                                errors=("WORKER_FAILED_TO_CLAIM",))
        time.sleep(0.02)
    else:
        return 5, _envelope(command, ok=False, session_id=session_id,
                            state="pending", report_path=str(folder),
                            errors=("WORKER_CLAIM_TIMEOUT",))

    current = store.read_session(session_id)
    if detach:
        if _terminal_committed(folder, current):
            payload = _payload_for_session(command, session_id, store)
            return _exit_code_from_payload(payload), payload
        if process.poll() is not None:
            current = store.read_session(session_id)
            if _terminal_committed(folder, current):
                payload = _payload_for_session(command, session_id, store)
                return _exit_code_from_payload(payload), payload
            return 5, _envelope(command, ok=False, session_id=session_id,
                                errors=("WORKER_EXIT_WITHOUT_REPORT",))
        # A terminal snapshot is written before the manifest and lock release.
        # A detached acknowledgement must not misreport it as a committed result.
        finalizing = current.get("state") in TERMINAL_STATES
        return 0, _envelope(command, ok=True, session_id=session_id,
                            state="finalizing" if finalizing else current.get("state"),
                            result=None,
                            report_path=str(folder), data={"worker_pid": process.pid})

    deadline = time.monotonic() + _wait_timeout()
    while time.monotonic() < deadline:
        current = store.read_session(session_id)
        if _terminal_committed(folder, current):
            payload = _payload_for_session(command, session_id, store)
            return _exit_code_from_payload(payload), payload
        if process.poll() is not None:
            _recover_stale_sessions(store, session_id)
            current = store.read_session(session_id)
            if _terminal_committed(folder, current):
                payload = _payload_for_session(command, session_id, store)
                return _exit_code_from_payload(payload), payload
            return 5, _envelope(command, ok=False, session_id=session_id, state=current.get("state"), errors=("WORKER_EXIT_WITHOUT_REPORT",))
        time.sleep(0.05)
    return 5, _envelope(command, ok=False, session_id=session_id,
                        state=current.get("state"), report_path=str(folder),
                        errors=("WORKER_WAIT_TIMEOUT",))


def _wait_timeout() -> float:
    import math
    value = float(os.environ.get("JOLIGHT_TEST_WAIT_TIMEOUT", "120"))
    if not math.isfinite(value) or value <= 0:
        raise ValueError("invalid worker wait timeout")
    return value


def _run_many(profile_id: str, store: TestReportStore, *, command: str,
              repeat: int, detach: bool, real: bool) -> tuple[int, dict[str, Any]]:
    if repeat < 1:
        return 5, _envelope(command, ok=False, errors=("REPEAT_MUST_BE_POSITIVE",))
    if real:
        return 3, _envelope(
            command, ok=False, state="blocked", result="fail",
            errors=("REAL_HARDWARE_AUTH_REQUIRED",),
            data={
                "mode": "real",
                "authorization_state": "missing",
                "detail": "real data-run requires a current local Safety/Hardware Authorization provider",
            },
        )
    if detach and repeat > 1:
        return 5, _envelope(command, ok=False, errors=("DETACH_REPEAT_UNSUPPORTED",))

    if not detach:
        _wait_timeout()
    repeat_group_id = f"repeat-{uuid.uuid4().hex}" if repeat > 1 else None
    payloads: list[dict[str, Any]] = []
    codes: list[int] = []
    for index in range(1, repeat + 1):
        code, payload = _run_command(
            profile_id, store, detach=detach, command=command,
            repeat_group_id=repeat_group_id, repeat_index=index, repeat_count=repeat,
        )
        codes.append(code)
        payloads.append(payload)
        if code in {4, 5}:
            break

    if repeat == 1:
        return codes[0], payloads[0]

    run_ids = [str(item.get("session_id")) for item in payloads if item.get("session_id")]
    comparison = None
    comparison_path = None
    if len(run_ids) >= 2:
        try:
            comparison = compare_sessions(store, run_ids)
            comparison_path = write_comparison_artifact(store.root, comparison)
        except Exception as exc:
            return 5, _envelope(
                command, ok=False, state=payloads[-1].get("state"),
                result=payloads[-1].get("result"), errors=(f"COMPARE_FAILED:{exc}",),
                data={"repeat_group_id": repeat_group_id, "run_ids": run_ids, "runs": payloads},
            )

    aggregate_code = max(codes) if codes else 5
    if comparison is not None and not comparison["consistent"] and aggregate_code < 1:
        aggregate_code = 1
    if aggregate_code == 0:
        aggregate_result = "pass"
    elif aggregate_code == 1:
        aggregate_result = "warn"
    else:
        aggregate_result = "fail"
    complete = len(payloads) == repeat and all(item.get("state") in TERMINAL_STATES for item in payloads)
    return aggregate_code, _envelope(
        command,
        ok=len(payloads) == repeat and all(bool(item.get("ok")) for item in payloads),
        state="complete" if complete else payloads[-1].get("state"),
        result=aggregate_result,
        report_path=str(comparison_path) if comparison_path is not None else None,
        data={
            "repeat_group_id": repeat_group_id,
            "repeat_count": repeat,
            "run_ids": run_ids,
            "runs": payloads,
            "comparison": comparison,
            "comparison_path": str(comparison_path) if comparison_path is not None else None,
        },
    )


def _emit(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, sort_keys=True, ensure_ascii=False))
    else:
        print(f"{payload['command']}: {payload.get('state') or ('ok' if payload['ok'] else 'error')}")
        for error in payload.get("errors", ()):
            print(f"- {error}")


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(list(argv) if argv is not None else None)
    try:
        if args.command not in {"list", "list-profiles", "preflight"}:
            override = os.environ.get("JOLIGHT_TEST_REPORT_DIR", "").strip()
            root = (Path(os.path.expandvars(os.path.expanduser(override))) if override
                    else Path.home() / "Documents" / "Jo-System" / "JoLight-Simulation")
            store = TestReportStore(root)
        if args.command in {"list", "list-profiles"}:
            payload = _list_profiles(args.command)
            code = 0
        elif args.command == "preflight":
            if (not args.real and (
                    args.inspect_local or args.profile_file or args.patch_file or args.shelly_host or args.shelly_device_id
                    or args.inspect_cameras or args.calcam_host
                    or args.kicam_left_id or args.kicam_right_id or args.kicam_left_url or args.kicam_right_url
                    or args.inspect_dmx_usb or args.dmx_usb_serial)
                    or not args.inspect_local and (
                        args.profile_file or args.patch_file or args.shelly_host or args.shelly_device_id
                        or args.inspect_cameras or args.calcam_host
                        or args.kicam_left_id or args.kicam_right_id or args.kicam_left_url or args.kicam_right_url
                        or args.inspect_dmx_usb or args.dmx_usb_serial)
                    or not args.inspect_cameras and (
                        args.calcam_host or args.kicam_left_id or args.kicam_right_id or args.kicam_left_url or args.kicam_right_url)
                    or args.inspect_cameras and not all((
                        args.calcam_host, args.kicam_left_id, args.kicam_right_id))
                    or args.dmx_usb_serial and not args.inspect_dmx_usb
                    or args.inspect_dmx_usb and not args.dmx_usb_serial):
                payload = _envelope(
                    "preflight", ok=False, state="blocked", result="fail",
                    errors=("READ_ONLY_LOCAL_INSPECTION_REQUIRES_EXPLICIT_REAL_MODE",),
                    data={"real_hardware_ready": False, "io_mode": "static_only"},
                )
                code = 3
            else:
                payload = _preflight(
                    args.profile, real=bool(args.real),
                    inspect_local=bool(args.inspect_local),
                    shelly_host=args.shelly_host,
                    shelly_device_id=args.shelly_device_id,
                    inspect_cameras=bool(args.inspect_cameras),
                    calcam_host=args.calcam_host,
                    kicam_left_id=args.kicam_left_id,
                    kicam_right_id=args.kicam_right_id,
                    inspect_dmx_usb=bool(args.inspect_dmx_usb),
                    dmx_usb_serial=args.dmx_usb_serial,
                    profile_file=args.profile_file, patch_file=args.patch_file,
                    kicam_left_url=args.kicam_left_url,kicam_right_url=args.kicam_right_url,
                )
                code = 0 if payload["ok"] else 3
        elif args.command == "inspect":
            payload = _payload_for_session("inspect", args.session_id, store)
            code = _exit_code_from_payload(payload)
        elif args.command == "status":
            _recover_stale_sessions(store, args.session_id)
            session_id = args.session_id or _latest_session(store)
            if session_id is None:
                payload = _envelope("status", ok=False, errors=("NO_SESSIONS",))
                code = 5
            else:
                payload = _payload_for_session("status", session_id, store)
                code = _exit_code_from_payload(payload) if payload["state"] in TERMINAL_STATES or not payload["ok"] else 0
        elif args.command in {"abort", "safe-dark"}:
            payload = _request_control(args.command, args.session_id, store)
            code = 0 if payload["ok"] else 5
        elif args.command == "report":
            report = report_session(store, args.session_id)
            payload = _envelope(
                "report", ok=True, session_id=args.session_id,
                state=report.get("state"), result=report.get("result"),
                report_path=report.get("artifact_root"), data={"report": report},
            )
            code = 0
        elif args.command == "compare":
            comparison = compare_sessions(store, args.session_ids)
            path = write_comparison_artifact(store.root, comparison)
            payload = _envelope(
                "compare", ok=True, state="complete",
                result="pass" if comparison["consistent"] else "warn",
                report_path=str(path), data={"comparison": comparison},
            )
            code = 0 if comparison["consistent"] else 1
        elif args.command in {"data-run", "run"}:
            code, payload = _run_many(
                args.profile, store, command=args.command, repeat=int(args.repeat),
                detach=bool(args.detach), real=bool(args.real),
            )
        else:
            payload = _envelope(args.command, ok=False, errors=("UNKNOWN_COMMAND",))
            code = 5
    except Exception as exc:
        payload = _envelope(args.command, ok=False, errors=(str(exc),))
        code = 5
    _emit(payload, bool(getattr(args, "json", False)))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
