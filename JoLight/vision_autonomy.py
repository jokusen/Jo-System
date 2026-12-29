"""Virtual-only adaptation of the existing Vision-Lab long-learning planner.

Explicit timestamps, simulated results, no camera, DMX, scheduler or storage.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any
import time
import argparse
import json
import math
from pathlib import Path
import sys


MODE_SINGLE = "single_long"
MODE_RIG = "rig_long"
MODE_DATASET = "recognition_dataset"
VALID_MODES = frozenset({MODE_SINGLE, MODE_RIG, MODE_DATASET})


_DURATION_LABELS: dict[str, float | None] = {
    "30 Minuten (Test)": 30.0 * 60.0,
    "1 Stunde": 60.0 * 60.0,
    "2 Stunden": 2.0 * 60.0 * 60.0,
    "4 Stunden": 4.0 * 60.0 * 60.0,
    "8 Stunden": 8.0 * 60.0 * 60.0,
    "Bis Stop": None,
}


def duration_label_to_seconds(label: str) -> float | None:
    """Translate the UI label without accepting ambiguous free-form values."""
    value=(label or "").strip()
    if value not in _DURATION_LABELS:
        raise ValueError(f"Unbekannte Lerndauer: {value or 'leer'}")
    return _DURATION_LABELS[value]


@dataclass(frozen=True, slots=True)
class LongLearningSettings:
    mode: str
    fixtures: tuple[str, ...]
    duration_s: float | None
    fixture_cooldown_s: float = 0.0
    inter_fixture_pause_s: float = 0.0
    cycle_pause_s: float = 0.0
    max_quality_attempts: int = 3
    save_detection_images: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.mode, str) or self.mode not in VALID_MODES:
            raise ValueError("Invalid learning mode")
        if not isinstance(self.fixtures, (tuple, list)) or not 1 <= len(self.fixtures) <= 256:
            raise ValueError("Expected 1..256 fixture names")
        if any(not isinstance(x, str) or not x.strip() or len(x) > 256 for x in self.fixtures):
            raise ValueError("Invalid fixture name")
        clean = tuple(x.strip() for x in self.fixtures)
        if len(set(clean)) != len(clean):
            raise ValueError("Duplicate fixture name")
        object.__setattr__(self, "fixtures", clean)
        if self.duration_s is not None and _number(self.duration_s) == 0:
            raise ValueError("Duration must be positive")
        if type(self.max_quality_attempts) is not int or not 1 <= self.max_quality_attempts <= 1000:
            raise ValueError("Invalid quality attempt count")
        if type(self.save_detection_images) is not bool:
            raise ValueError("Image setting must be boolean")
        for value in (self.fixture_cooldown_s, self.inter_fixture_pause_s, self.cycle_pause_s):
            _number(value)


def _number(value: Any) -> float:
    if type(value) not in (int, float) or not 0 <= value <= 10**12 or not math.isfinite(value):
        raise ValueError("Expected a finite nonnegative numeric time")
    return float(value)


@dataclass(slots=True)
class LongLearningPlan:
    """Deterministic virtual timeline for multi-hour camera learning.

    It selects virtual fixture names only; never use its snapshot as output authority.
    """

    settings: LongLearningSettings
    session_id: str
    started_at: float
    deadline_at: float | None
    status: str = "running"
    cycle: int = 1
    cursor: int = 0
    active_fixture: str | None = None
    next_action_at: float = 0.0
    completed_runs: int = 0
    accepted_runs: int = 0
    diagnostic_runs: int = 0
    locator_failures: int = 0
    last_run_at: dict[str,float] = field(default_factory=dict)
    last_message: str = ""
    _last_seen: float = field(default=0.0, repr=False)

    @classmethod
    def create(cls, settings: LongLearningSettings, now: float) -> "LongLearningPlan":
        ts=_number(now)
        if ts > 253402300799:
            raise ValueError("Start time out of range")
        duration=None if settings.duration_s is None else float(settings.duration_s)
        deadline = None if duration is None else _number(ts + duration)
        if deadline is not None and deadline <= ts:
            raise ValueError("Duration is below time precision")
        stamp=time.strftime("%Y%m%d_%H%M%S",time.gmtime(ts))
        return cls(settings=settings,session_id=f"{settings.mode}_{stamp}_{int((ts%1)*1000):03d}",
                   started_at=ts,deadline_at=deadline,
                   next_action_at=ts,_last_seen=ts)

    def _time(self, now: float, *, advance: bool = False) -> float:
        ts = _number(now)
        if ts < self._last_seen:
            raise ValueError("Virtual time went backwards")
        if advance:
            self._last_seen = ts
        return ts

    @property
    def is_running(self) -> bool:
        return self.status=="running"

    def _deadline_reached(self, now: float) -> bool:
        return self.deadline_at is not None and float(now)>=float(self.deadline_at)

    def remaining_s(self, now: float) -> float | None:
        ts=self._time(now)
        if self.deadline_at is None:
            return None
        return max(0.0,float(self.deadline_at)-ts)

    def seconds_until_ready(self, now: float) -> float:
        ts=self._time(now)
        if not self.is_running or self.active_fixture is not None:
            return 0.0
        if self._deadline_reached(ts):
            return 0.0
        fixture=self.settings.fixtures[self.cursor % len(self.settings.fixtures)]
        due=float(self.last_run_at.get(fixture,-1e30))+float(self.settings.fixture_cooldown_s)
        ready=max(float(self.next_action_at),due)
        if self.deadline_at is not None:
            ready=min(ready,self.deadline_at)
        return max(0.0,ready-ts)

    def next_fixture(self, now: float) -> str | None:
        ts=self._time(now, advance=True)
        if not self.is_running:
            return None
        if self.active_fixture is not None:
            return None
        if self._deadline_reached(ts):
            self.status="completed"; self.last_message="Gewählte Lerndauer erreicht"
            return None
        if self.seconds_until_ready(ts)>0:
            return None
        fixture=self.settings.fixtures[self.cursor % len(self.settings.fixtures)]
        self.active_fixture=fixture
        self.last_message=f"Zyklus {self.cycle}: {fixture}"
        return fixture

    def complete_current(self, *, accepted: bool, locator_found: bool=True,
                         reason: str="", now: float) -> None:
        if type(accepted) is not bool or type(locator_found) is not bool or not isinstance(reason, str):
            raise ValueError("Invalid simulated result")
        if not self.is_running or self.active_fixture is None:
            raise RuntimeError("No current simulated fixture")
        ts=self._time(now)
        fixture=self.active_fixture
        wrapped=self.cursor+1>=len(self.settings.fixtures)
        pause=float(self.settings.cycle_pause_s if wrapped else self.settings.inter_fixture_pause_s)
        next_at=_number(ts+pause)
        self._last_seen=ts
        self.completed_runs+=1
        if accepted:self.accepted_runs+=1
        else:self.diagnostic_runs+=1
        if not locator_found:self.locator_failures+=1
        self.last_run_at[fixture]=ts
        self.last_message=reason or ("Qualitätslauf akzeptiert" if accepted else "Diagnoselauf gespeichert")
        self.active_fixture=None
        self.cursor+=1
        if wrapped:
            self.cursor=0; self.cycle+=1
        self.next_action_at=next_at
        if self._deadline_reached(ts):
            self.status="completed"; self.last_message="Gewählte Lerndauer erreicht"

    def defer_current(self, reason: str, delay_s: float, now: float) -> None:
        """Retry an interrupted fixture later without counting a bogus sample."""
        if not self.is_running or self.active_fixture is None:
            raise RuntimeError("No current simulated fixture")
        delay = _number(delay_s)
        if not isinstance(reason, str):
            raise ValueError("Invalid defer reason")
        ts=self._time(now)
        next_at=_number(ts+delay)
        self._last_seen=ts
        self.active_fixture=None
        self.next_action_at=max(self.next_action_at,next_at)
        self.last_message=reason

    def stop(self, reason: str="Vom Benutzer beendet") -> None:
        if not isinstance(reason, str):
            raise ValueError("Invalid stop reason")
        if self.is_running:
            self.status="stopped"; self.active_fixture=None; self.last_message=reason

    def fail(self, reason: str) -> None:
        if self.is_running:
            self.status="failed"; self.active_fixture=None; self.last_message=reason

    def snapshot(self, now: float) -> dict[str,Any]:
        ts=self._time(now)
        return {
            "version":1,
            "session_id":self.session_id,
            "settings":asdict(self.settings),
            "started_at":self.started_at,
            "deadline_at":self.deadline_at,
            "status":self.status,
            "cycle":self.cycle,
            "cursor":self.cursor,
            "active_fixture":self.active_fixture,
            "next_action_at":self.next_action_at,
            "completed_runs":self.completed_runs,
            "accepted_runs":self.accepted_runs,
            "diagnostic_runs":self.diagnostic_runs,
            "locator_failures":self.locator_failures,
            "last_run_at":dict(self.last_run_at),
            "last_message":self.last_message,
            "updated_at":ts,
            "remaining_s":self.remaining_s(ts),
        }

    @classmethod
    def from_snapshot(cls, raw: dict[str,Any]) -> "LongLearningPlan":
        required = {"version","session_id","settings","started_at","deadline_at","status",
                    "cycle","cursor","active_fixture","next_action_at","completed_runs",
                    "accepted_runs","diagnostic_runs","locator_failures","last_run_at",
                    "last_message","updated_at","remaining_s"}
        if not isinstance(raw, dict) or set(raw) != required or type(raw["version"]) is not int or raw["version"] != 1:
            raise ValueError("Invalid snapshot schema")
        settings = _settings(raw["settings"])
        started, updated = _number(raw["started_at"]), _number(raw["updated_at"])
        plan = cls.create(settings, now=started)
        if updated < started or raw["deadline_at"] != plan.deadline_at:
            raise ValueError("Conflicting snapshot times")
        if raw["deadline_at"] is not None:
            _number(raw["deadline_at"])
        if not isinstance(raw["session_id"], str) or not raw["session_id"] or len(raw["session_id"]) > 256:
            raise ValueError("Invalid session identifier")
        if raw["status"] not in ("running", "completed", "stopped", "failed") or not isinstance(raw["last_message"], str):
            raise ValueError("Invalid plan state")
        plan.session_id = raw["session_id"]
        plan.status = raw["status"]
        plan.last_message = raw["last_message"]
        for key in ("cycle","cursor","completed_runs","accepted_runs","diagnostic_runs","locator_failures"):
            value = raw[key]
            if type(value) is not int or not 0 <= value <= 10**12:
                raise ValueError("Invalid counters")
            setattr(plan,key,value)
        if (plan.cycle < 1 or plan.cursor >= len(settings.fixtures)
                or plan.completed_runs != (plan.cycle-1)*len(settings.fixtures)+plan.cursor
                or plan.completed_runs != plan.accepted_runs+plan.diagnostic_runs
                or plan.locator_failures > plan.completed_runs):
            raise ValueError("Contradictory counters")
        active = raw["active_fixture"]
        if active is not None and (active != settings.fixtures[plan.cursor] or not plan.is_running):
            raise ValueError("Invalid active fixture")
        plan.active_fixture = active
        plan.next_action_at = _number(raw["next_action_at"])
        if plan.next_action_at < started or (active is not None and plan.next_action_at > updated):
            raise ValueError("Invalid next action time")
        last = raw["last_run_at"]
        expected_names = set(settings.fixtures[:min(plan.completed_runs,len(settings.fixtures))])
        if not isinstance(last,dict) or set(last) != expected_names:
            raise ValueError("Invalid run history")
        plan.last_run_at = {k:_number(v) for k,v in last.items()}
        if any(not started <= v <= updated for v in plan.last_run_at.values()):
            raise ValueError("Invalid last-run time")
        if plan.status == "completed" and not plan._deadline_reached(updated):
            raise ValueError("Completion before deadline")
        remaining = raw["remaining_s"]
        if remaining is not None:
            _number(remaining)
        if remaining != plan.remaining_s(updated):
            raise ValueError("Invalid remaining time")
        plan._last_seen = updated
        return plan


def _settings(raw: Any) -> LongLearningSettings:
    if not isinstance(raw, dict):
        raise ValueError("Settings must be an object")
    try:
        return LongLearningSettings(**raw)
    except TypeError as exc:
        raise ValueError("Invalid settings fields") from exc


def persist_calibration_result(sessions, plan, result, now):
    """Route the original calibration callback through an explicit owned store."""
    from .vision_lab_sessions import VisionLabSessions
    if not isinstance(sessions, VisionLabSessions):
        raise TypeError("explicit VisionLabSessions required")
    return sessions.persist_calibration_result(plan, result, now)


def format_duration(seconds: float | None) -> str:
    if seconds is None:return "bis Stop"
    value=max(0,int(round(seconds)))
    hours,rem=divmod(value,3600); minutes,_=divmod(rem,60)
    return f"{hours:d} h {minutes:02d} min" if hours else f"{minutes:d} min"




def simulate(raw: Any) -> dict[str, Any]:
    """Replay explicit synthetic events, no generated measurements or real starts."""
    if not isinstance(raw, dict) or set(raw) != {"settings", "started_at", "events"}:
        raise ValueError("Invalid simulation object")
    plan = LongLearningPlan.create(_settings(raw["settings"]), now=raw["started_at"])
    events = raw["events"]
    if not isinstance(events, list) or len(events) > 1000:
        raise ValueError("Expected at most 1000 virtual events")
    observations = []
    at = plan.started_at
    for event in events:
        if not isinstance(event, dict) or not {"at","action"} <= set(event):
            raise ValueError("Invalid event")
        at = _number(event["at"])
        action = event["action"]
        selected = None
        if action == "select" and set(event) == {"at","action"}:
            selected = plan.next_fixture(at)
        elif action == "complete" and {"at","action","accepted"} <= set(event) <= {
                "at","action","accepted","locator_found"}:
            plan.complete_current(accepted=event["accepted"],
                                  locator_found=event.get("locator_found",True),now=at)
        elif action == "defer" and set(event) == {"at","action","delay_s"}:
            plan.defer_current("Simulated interruption",event["delay_s"],at)
        elif action in ("stop","fail") and set(event) == {"at","action"}:
            plan._time(at, advance=True)
            plan.stop() if action == "stop" else plan.fail("Simulierter Fehler")
        else:
            raise ValueError("Unknown event or unexpected fields")
        observations.append({"at":at,"action":action,"selected":selected,
                             "active":plan.active_fixture,"status":plan.status})
    return {"physical_execution":False,"simulation":True,"observations":observations,
            "snapshot":plan.snapshot(now=at)}


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario",type=Path)
    args = parser.parse_args(argv)
    try:
        with args.scenario.open("rb") as stream:
            data = stream.read(262145)
        if len(data) > 262144:
            raise ValueError("Scenario exceeds 256 KiB")
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_pairs)
        print(json.dumps(simulate(raw),ensure_ascii=False,allow_nan=False,indent=2))
    except (OSError,ValueError,TypeError,RuntimeError,RecursionError,OverflowError):
        print("Ungültiges virtuelles Testszenario.",file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
