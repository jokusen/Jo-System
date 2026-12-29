"""Original synthetic worker adapters, with no camera or hardware connection."""
from __future__ import annotations

import numpy as np
from .camera_observation import CameraObservation
from .kicam_transport import UnifiedFrame
from .autonomous_learning_factory import build_autonomous_learning_executor
from .test_orchestrator import TestOrchestrator
from .test_profiles import resolve_profile_fixtures

class _DryRunCalCamStream:
    def __init__(self) -> None:
        self.frame_id = 0
        self._capture_index = 0

    def lock_measurement(self) -> None:
        self._capture_index = 0

    def device_status(self):
        return {
            "camera_ready": 1, "fresh_lock_required": 0,
            "aec": 0, "agc": 0, "awb": 0, "awb_gain": 0,
            "exposure": 100, "gain": 1, "mode": "dry-run",
            "width": 32, "height": 32,
        }

    def read_fresh(self, *, after_frame_id: int, timeout: float):
        self.frame_id = max(self.frame_id + 1, int(after_frame_id) + 1)
        image = np.zeros((32, 32, 3), dtype=np.uint8)
        if self._capture_index >= 2:
            image[12:20, 12:20, :] = 255
        self._capture_index += 1
        return True, image, self.frame_id

    def enable_auto(self) -> None:
        self._capture_index = 0


class DryRunCameraService:
    """Injectable, memory-only camera scenarios for worker regression tests."""
    def __init__(self, *, roles=("calcam", "kicam_left", "kicam_right"),
                 observation_scenarios=None) -> None:
        self.connected = False
        self.calcam = _DryRunCalCamStream()
        self.roles = tuple(roles)
        self.observation_scenarios = tuple(observation_scenarios or ())
        self._capture_count = 0

    def _calcam_identity(self) -> str:
        return "dry-calcam"

    def connect(self):
        self.connected = True
        return self.status()

    def status(self):
        return {
            role: {"connected": self.connected and role in self.roles,
                   "device_id": f"dry-{role}"}
            for role in ("calcam", "kicam_left", "kicam_right")
        }

    def capture(self, *, measurement_id: str, session_id: str):
        if not self.connected:
            raise RuntimeError("synthetic camera service is not connected")
        sample = measurement_id.endswith(":sample")
        scenario = (self.observation_scenarios[self._capture_count]
                    if self._capture_count < len(self.observation_scenarios) else {})
        self._capture_count += 1
        now = "2020-01-01T00:00:00Z"
        result = []
        for index, role in enumerate(self.roles, start=1):
            configured = scenario.get(role, 0.25 if sample else 0.0)
            if isinstance(configured, Exception):
                result.append(CameraObservation.camera_error(
                    observation_id=f"{measurement_id}:{role}", measurement_id=measurement_id,
                    camera_role=role, camera_device_id=f"dry-{role}", source_type=role,
                    transport="memory", session_id=session_id,
                    software_provenance="jolight-test-worker-dry-run", error=str(configured)))
                continue
            brightness = float(configured)
            frame = UnifiedFrame(
                f"dry-{role}", role, now, index, index + 1,
                f"synthetic-frame-{self._capture_count}-{role}".encode("ascii"), 32, 32, self._capture_count,
                backend="dry-run", transport="memory",
            )
            result.append(CameraObservation.from_frame(
                frame, observation_id=f"{measurement_id}:{role}",
                measurement_id=measurement_id, session_id=session_id,
                software_provenance="jolight-test-worker-dry-run",
                features={"brightness": brightness, "fixture_response": True,
                          "sharpness": 120.0, "signal_to_noise": 12.0,
                          "local_contrast": 0.25, "overexposed_fraction": 0.0},
            ))
        return tuple(result)

    def close(self):
        self.connected = False


def _dry_run_group_runner(orchestrator: TestOrchestrator) -> dict[str, Any]:
    return {
        "status": "simulated",
        "fixture_count": len(orchestrator.snapshot().fixture_results),
    }


def _dry_run_learning_runner(orchestrator: TestOrchestrator) -> dict[str, Any]:
    folder = orchestrator.reports.root / orchestrator.session_id
    artifacts = folder / "learning-artifacts"
    rows: list[dict[str, Any]] = []
    for index, patch in enumerate(
            resolve_profile_fixtures(orchestrator.profile, orchestrator.patches), start=1):
        if orchestrator.snapshot().state.value in {"aborted","failed_safe"}:
            break
        executor = build_autonomous_learning_executor(
            patch, orchestrator.services.cameras,
            knowledge_path=artifacts / f"{index:02d}-knowledge.json",
            audit_path=artifacts / f"{index:02d}-latest-audit.json",
            run_id=f"{orchestrator.session_id}:{index}",
            software_provenance=orchestrator.services.build_identity.commit_sha,
        )
        planned = len(executor.plan.probes)
        executor.max_total_probes = 1 if planned else 0
        executor.start()
        executed = 0
        while executor.next_probe is not None:
            orchestrator.watchdog_tick()
            if orchestrator.snapshot().state.value in {"aborted", "failed_safe"}:
                break
            audit = executor.run_next()
            if audit is not None:
                executed += 1
        if executor.state == "running":
            if orchestrator.snapshot().state.value in {"aborted","failed_safe"}:
                executor.abort()
            else:
                executor.run_next()
        rows.append({
            "fixture_id": patch.stable_instance_id,
            "profile": patch.profile,
            "planned_probes": planned,
            "executed_probes": executed,
            "state": executor.state,
            "simulation_output": True,
        })
    return {
        "status": "simulated",
        "runner": "shared_autonomous_learning_executor",
        "fixtures": rows,
    }

