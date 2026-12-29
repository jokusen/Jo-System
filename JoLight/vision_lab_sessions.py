"""Original VisionLab persistence actions using the existing private stores.

An explicitly supplied store and the actual in-process plan/writer own each
run. These actions record observations and candidates; they do not activate
outputs, mutate installed profiles, or reopen a previous process's session.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from threading import RLock
import time

from . import locator_candidate_store as locator_store
from . import locator_history
from .recognition_dataset import MAX_LINE
from .research_writer import _json_bytes
from .vision_autonomy import LongLearningPlan, MODE_DATASET
from .vision_store import VisionStore


@dataclass(frozen=True, slots=True)
class CalibrationResult:
    status: str
    dataset_only: bool
    sample_id: str | None = None
    candidate_run_id: str | None = None
    candidate_error: str | None = None
    candidate_path: Path | None = None


@dataclass(frozen=True, slots=True)
class LocatorResult:
    sample_id: str
    candidate_status: str
    image_paths: tuple = ()
    image_status: str = "not_requested"
    candidate_error: str | None = None
    image_error: str | None = None


@dataclass(frozen=True, slots=True)
class ResearchResume:
    folder: Path
    state: dict
    observations: tuple
    fresh_validation_required: bool = True
    hardware_control: bool = False


@dataclass(frozen=True, slots=True)
class Unfinished:
    directory: Path
    status: str = "unfinished"


class VisionLabSessions:
    """One caller-owned active run; no persistent queue or implicit resume."""
    def __init__(self, store: VisionStore):
        if not isinstance(store, VisionStore):
            raise TypeError("explicit VisionStore required")
        self.store = store
        self._lock = RLock()
        self._plan = self._dataset = self._research = self._camera = None
        self._paused = self._unconfirmed = False
        self._calibrations = {}
        self._locator_results = {}

    def _idle(self):
        self.store._check()
        if self._dataset is not None or self._research is not None:
            raise RuntimeError("another session is already owned")

    def _owned_plan(self, plan, *, running=True):
        self.store._check()
        if self._dataset is None or plan is not self._plan:
            raise ValueError("not the owned learning plan")
        if running and not plan.is_running:
            raise ValueError("plan is terminal")
        return self._dataset

    def start_autonomy_session(self, plan, camera_index, now, **options):
        with self._lock:
            self._idle()
            if not isinstance(plan, LongLearningPlan) or not plan.is_running:
                raise ValueError("running learning plan required")
            locator_history._camera(camera_index)
            writer = self.store.start_autonomy_session(plan.snapshot(now), camera_index, **options)
            self._plan, self._dataset, self._camera = plan, writer, camera_index
            return writer.directory

    def checkpoint_autonomy_session(self, plan, now):
        with self._lock:
            return self._owned_plan(plan, running=False).checkpoint(plan.snapshot(now))

    def append_detection_sample(self, session_id, kind, fixture, payload):
        with self._lock:
            writer = self._owned_plan(self._plan)
            if session_id != self._plan.session_id or kind in ("calibration", "locator"):
                raise ValueError("invalid diagnostic sample or session")
            if fixture and fixture not in self._plan.settings.fixtures:
                raise ValueError("fixture not in plan")
            return writer.append(kind, fixture, payload)

    def persist_calibration_result(self, plan, result, now):
        with self._lock:
            self.store._check()
            if plan is None:
                self._idle()
                return CalibrationResult("candidate_recorded", False,
                                         candidate_path=self.store.save_fixture_result(result))
            writer = self._owned_plan(plan)
            row = json.loads(_json_bytes(result, limit=MAX_LINE))
            identity = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False,
                                                  allow_nan=False).encode()).hexdigest()
            if (row.get("fixture") != plan.active_fixture or
                    ("cycle" in row and (type(row["cycle"]) is not int or row["cycle"] != plan.cycle))):
                raise ValueError("calibration does not match active fixture or cycle")
            identity = (plan.cycle, identity)
            if identity in self._calibrations:
                return self._calibrations[identity]
            if self._unconfirmed:
                raise RuntimeError("prior candidate unconfirmed; inspect or end run")
            writer.checkpoint(plan.snapshot(now))
            dataset_only = plan.settings.mode == MODE_DATASET
            receipt = writer.record_calibration(row, candidate_root=None if dataset_only else self.store.root)
            result = CalibrationResult(receipt.candidate_status, dataset_only, receipt.sample_id,
                                       receipt.candidate_run_id, receipt.candidate_error)
            self._calibrations[identity] = result
            self._unconfirmed = result.status == "candidate_unconfirmed"
            return result

    def record_locator(self, plan, observation, now, *, source_roi, images=None):
        with self._lock:
            writer = self._owned_plan(plan)
            fixture = plan.active_fixture
            if fixture is None:
                raise ValueError("active fixture required")
            if images is not None and (plan.settings.mode != MODE_DATASET or
                                       plan.settings.save_detection_images is not True):
                raise ValueError("private detection images not enabled")
            row = json.loads(_json_bytes(observation, limit=MAX_LINE))
            if ("camera_index" in row and
                    (type(row["camera_index"]) is not type(self._camera) or row["camera_index"] != self._camera)):
                raise ValueError("locator camera mismatch")
            roi = locator_history._roi(source_roi)
            if roi is None or ("source_roi" in row and locator_history._roi(row["source_roi"]) != roi):
                raise ValueError("locator source ROI mismatch")
            if row.get("coordinate_space") != "full_frame_v2":
                raise ValueError("full-frame locator coordinates required")
            row.update(camera_index=self._camera, source_roi=list(roi))
            row.setdefault("created_at", time.time())
            locator_store._validate({"version":1,"kind":locator_store._kind("locator"),
                                      "fixtures":{fixture:{"observations":[row]}}}, "locator")
            # A supplied capture timestamp is the identity of this observation.
            # Do not silently repeat a partially recorded callback or associate
            # a different payload with an already recorded capture.
            key = (fixture, row["created_at"])
            signature = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False,
                                                  allow_nan=False).encode()).hexdigest()
            if key in self._locator_results:
                previous, receipt = self._locator_results[key]
                if previous != (signature, images is not None):
                    raise ValueError("conflicting locator callback")
                return receipt
            writer.checkpoint(plan.snapshot(now))
            _, sample_id = writer.append("locator", fixture, row)
            candidate_status, candidate_error = "recorded", None
            try:
                self.store.save_locator_observation(fixture, row)
            except (OSError, ValueError, TypeError, RecursionError, RuntimeError) as exc:
                candidate_status, candidate_error = "candidate_unconfirmed", type(exc).__name__
            paths, image_status, image_error = (), "not_requested", None
            if images is not None:
                try:
                    paths = tuple(writer.save_detection_images(sample_id, images))
                    image_status = "recorded" if paths else "limit_reached"
                except (OSError, ValueError, TypeError, RuntimeError) as exc:
                    image_status, image_error = "image_unconfirmed", type(exc).__name__
            result = LocatorResult(sample_id, candidate_status, paths, image_status, candidate_error, image_error)
            self._locator_results[key] = ((signature, images is not None), result)
            return result

    def recognition_hint(self, fixture, camera_index):
        with self._lock:
            candidate = self.store.locator_candidate(fixture, camera_index)
            if candidate and candidate["historical_candidate_available"] and candidate.get("suggested_roi"):
                return candidate
            return None

    def _clear_plan(self):
        self._plan = self._dataset = self._camera = None
        self._calibrations.clear()
        self._locator_results.clear()
        self._unconfirmed = False

    def finish_autonomy_session(self, plan, reason, now):
        with self._lock:
            result = self._owned_plan(plan, running=False).finish(plan.snapshot(now), reason)
            self._clear_plan()
            return result

    def abandon_autonomy_session(self, plan):
        with self._lock:
            if self._dataset is None or plan is not self._plan:
                raise ValueError("not the owned learning plan")
            receipt = Unfinished(self._dataset.directory)
            self._clear_plan()
            return receipt

    def start_fixture_research_session(self, fixture, profile, channels, camera_index, plan):
        with self._lock:
            self._idle()
            self._research = self.store.start_fixture_research_session(fixture, profile, channels, camera_index, plan)
            return self._research.directory

    def _owned_research(self, folder, *, paused=False, check=True):
        if check:
            self.store._check()
        if self._research is None or Path(folder) != self._research.directory:
            raise ValueError("not the owned research session")
        if check and self._paused != paused:
            raise ValueError("research session state mismatch")
        return self._research

    def append_fixture_research_observation(self, folder, record):
        with self._lock:
            return self._owned_research(folder).append(record)

    def checkpoint_fixture_research(self, folder, state):
        with self._lock:
            return self._owned_research(folder).checkpoint(state)

    def pause_fixture_research(self, folder, state):
        with self._lock:
            result = self._owned_research(folder).checkpoint(state)
            self._paused = True
            return result

    def load_fixture_research_checkpoint(self):
        with self._lock:
            if self._research is None or not self._paused:
                return None
            self.store._check()
            return self._research.checkpoint_snapshot() | {"folder":str(self._research.directory)}

    def load_fixture_research_observations(self, folder):
        with self._lock:
            return self._owned_research(folder, paused=True).recorded_observations()

    def resume_fixture_research(self, folder):
        with self._lock:
            writer = self._owned_research(folder, paused=True)
            checkpoint = writer.checkpoint_snapshot()
            observations = writer.recorded_observations()
            self._paused = False
            return ResearchResume(writer.directory, checkpoint["state"], observations)

    def finish_fixture_research(self, folder, state, candidate, reason="completed"):
        with self._lock:
            result = self._owned_research(folder).finish(state, candidate, reason)
            self._research = None
            return result

    def abandon_fixture_research(self, folder):
        with self._lock:
            writer = self._owned_research(folder, check=False)
            self._research = None
            self._paused = False
            return Unfinished(writer.directory)
