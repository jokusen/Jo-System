"""Public entry point for the original VisionStore persistence operations.

Existing public candidate, research, dataset and session stores own the file
formats. This interface is local and explicit: it does not migrate or update
an installed JoLightAI profile, authorize hardware, or resume a stopped run.
"""
from __future__ import annotations

from pathlib import Path
import time

from . import visual_candidate_store as candidates
from . import visual_learning_summary as learning
from . import locator_candidate_store as observations
from . import locator_history
from .research_writer import ResearchArchiveWriter, _identity
from .recognition_dataset import RecognitionDatasetWriter
from .vision_session_store import VisionSessionStore

MOTION_ARCHIVE = "motion_probe_candidates.json"
_COUNTERS = {"observations", "visible_successes", "failures", "selected", "timeouts"}
_MOTION_KIND = "jolight-motion-probe-candidates-v1"


def _motion_document(value):
    if (not isinstance(value, dict) or set(value) != {"version", "kind", "updated_at", "profiles"}
            or type(value["version"]) is not int or value["version"] != 1
            or value["kind"] != _MOTION_KIND):
        raise ValueError("Invalid motion candidate archive")
    learning._number(value["updated_at"], 0, 1e12)
    profiles = learning._object(value["profiles"])
    if len(profiles) > 512:
        raise ValueError("Too many motion candidate profiles")
    for profile, strategies in profiles.items():
        learning._text(profile)
        strategies = learning._object(strategies)
        if len(strategies) > 128:
            raise ValueError("Too many motion candidate strategies")
        for strategy, stats in strategies.items():
            learning._text(strategy)
            stats = learning._object(stats)
            if set(stats) - (_COUNTERS | {"span_sum_px"}):
                raise ValueError("Unknown motion statistic")
            for key in _COUNTERS & stats.keys():
                if type(stats[key]) is not int or not 0 <= stats[key] <= 1_000_000_000:
                    raise ValueError("Invalid motion counter")
            if "span_sum_px" in stats:
                learning._number(stats["span_sum_px"], 0, 1e15)
            count = stats.get("observations", 0)
            if (stats.get("visible_successes", 0) + stats.get("failures", 0) > count
                    or stats.get("selected", 0) > count
                    or (not count and stats.get("span_sum_px", 0) != 0)):
                raise ValueError("Inconsistent motion statistics")
    return value


def _profile(row):
    return row.get("profile") or row["fixture"]


class VisionStore:
    """One explicit private root, shared with the existing public writers.

    The original method names are retained where their meaning is safe.
    Fixture/model queries return historical candidate summaries, not active
    profiles. Starts return the actual single-owner writer, not a path that
    could be silently reopened. This is not a drop-in live-controller adapter.
    """
    def __init__(self, root: str | Path):
        root = Path(root)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("Explicit existing private root required")
        self.root = root.resolve(strict=True)
        self._root_id = _identity(self.root, directory=True)[0]
        self._sessions = VisionSessionStore(self.root)

    def _check(self):
        if _identity(self.root, directory=True)[0] != self._root_id:
            raise ValueError("Private root changed")

    def _file(self, name):
        self._check()
        path = self.root / name
        try:
            _identity(path)
        except FileNotFoundError:
            pass
        return path

    def _directory(self, name):
        self._check()
        path = self.root / name
        path.mkdir(mode=0o700, exist_ok=True)
        _identity(path, directory=True)
        return path

    def _runs(self):
        self._file(candidates.ARCHIVE_NAME)
        try:
            return candidates.read_archive(self.root)["runs"]
        except FileNotFoundError:
            return []

    def save_fixture_result(self, result):
        path = self._file(candidates.ARCHIVE_NAME)
        candidates.append_run(self.root, result)
        return path

    def model_result(self, profile):
        learning._text(profile)
        rows = self._runs()
        if not any(_profile(row) == profile for row in rows):
            return None
        return learning.summarize_profile({"version":3,"runs":rows}, profile) | {"profile":profile}

    @staticmethod
    def _fixture_result(rows, fixture):
        selected = [row for row in rows if row["fixture"] == fixture]
        if not selected:
            return None
        # A newer fixture/profile revision is not evidence for the old profile.
        newest = max(enumerate(selected), key=lambda item:(item[1]["created_at"],item[0]))[1]
        profile = _profile(newest)
        result = learning.summarize_profile({"version":3,"runs":selected},profile)
        return result | {"fixture":fixture,"profile":profile}

    def fixture_result(self, fixture):
        learning._text(fixture)
        return self._fixture_result(self._runs(), fixture)

    def all_profiles(self):
        rows = self._runs()
        return {name:self._fixture_result(rows,name) for name in sorted({r["fixture"] for r in rows})}

    def learning_summary(self):
        rows = self._runs()
        accepted = [r for r in rows if r["accepted_for_learning"]]
        return {"runs":len(rows),"accepted_runs":len(accepted),
                "candidate_models":len({_profile(r) for r in accepted}),
                "fixtures":len({r["fixture"] for r in rows}),
                "profile_promotion_authorized":False}

    def preview_brightness(self, fixture, rgb, dimmer):
        result = self.fixture_result(fixture)
        return learning.apply_visual_brightness(rgb,dimmer,(result or {}).get("brightness_gamma"))

    def _history(self, kind):
        self._file(observations.FILENAMES[kind])
        try:
            return observations.read_history(self.root,kind)
        except FileNotFoundError:
            return {"version":1,"fixtures":{}}

    def save_locator_observation(self, fixture, observation):
        self._file(observations.FILENAMES["locator"])
        return observations.append_observation(self.root,"locator",fixture,observation)

    def locator_candidate(self, fixture, camera_index):
        learning._text(fixture)
        locator_history._camera(camera_index)
        raw = self._history("locator")
        if fixture not in raw["fixtures"]:
            return None
        return locator_history.summarize_locator(raw,fixture,camera_index)

    def save_beam_target_observation(self, fixture, observation):
        self._file(observations.FILENAMES["beam"])
        return observations.append_observation(self.root,"beam",fixture,observation)

    def beam_candidate(self, fixture):
        learning._text(fixture)
        raw = self._history("beam")
        if fixture not in raw["fixtures"]:
            return None
        return locator_history.summarize_beam_targets(raw,fixture)

    def load_motion_probe_learning(self):
        path = self._file(MOTION_ARCHIVE)
        try:
            return _motion_document(candidates._read_json(path))["profiles"]
        except FileNotFoundError:
            return {}

    def save_motion_probe_learning(self, profiles):
        """Store an original-format cumulative counter snapshot for preview.

        Do not silently drop older groups or regress a counter. A cooperating
        writer lock protects the read/validate/replace sequence. This is not a
        live movement-policy update or a replay-safe per-run event ledger.
        """
        path = self._file(MOTION_ARCHIVE)
        document = {"version":1,"kind":_MOTION_KIND,"updated_at":time.time(),"profiles":profiles}
        _motion_document(document)
        initial = {"version":1,"kind":_MOTION_KIND,"updated_at":0,"profiles":{}}

        def change(data):
            if document["updated_at"] < data["updated_at"]:
                raise ValueError("Motion snapshot time regressed")
            for profile, strategies in data["profiles"].items():
                if profile not in profiles:
                    raise ValueError("Motion snapshot dropped a profile")
                for strategy, stats in strategies.items():
                    replacement = profiles[profile].get(strategy)
                    if replacement is None or any(
                            key not in replacement or replacement[key] < value
                            for key,value in stats.items()):
                        raise ValueError("Motion snapshot regressed")
            data.clear()
            data.update(document)
            return path

        return candidates._update_archive(path,initial,_motion_document,change)

    def start_fixture_research_session(self, fixture, profile, channels, camera_index, plan):
        return ResearchArchiveWriter(self._directory("fixture_research"),fixture=fixture,
                                     profile=profile,channels=channels,camera_index=camera_index,plan=plan)

    def start_autonomy_session(self, snapshot, camera_index, **options):
        return RecognitionDatasetWriter(self._directory("recognition_datasets"),snapshot,camera_index,**options)

    def save_rig_map(self, entries, camera_index, roi):
        return self._sessions.save_rig_map(entries,camera_index,roi)

    def load_rig_map(self):
        return self._sessions.load_rig_map()

    def save_show_session(self, summary, metadata=None):
        return self._sessions.save_show_session(summary,metadata)
