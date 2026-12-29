from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping

from .support_bundle import sanitize_for_support, bounded_local_bytes
from .setup_model import _unique_pairs, _reject_constant


REPORT_SCHEMA = "jolight.test-report/v1"
FINAL_REPORT_NAMES = (
    "session.json", "run-config.json", "summary.txt", "events.jsonl", "fixtures.json",
    "cameras.json", "patch_check.json", "groups.json", "learning.json", "errors.json",
)


MAX_REPORT_BYTES = 128 * 1024 * 1024
_LOCAL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_LEARNING_NAME = re.compile(r"learning-artifacts/[0-9]+-(?:knowledge|latest-audit)\.json")

def safe_identifier(value: str) -> str:
    if not isinstance(value,str) or not _LOCAL_NAME.fullmatch(value) or value.endswith("."):
        raise ValueError("invalid local identifier")
    return value

def report_member(folder: Path, name: str) -> Path:
    """Only original report artifacts and known one-level learning outputs."""
    if name not in FINAL_REPORT_NAMES and name != "manifest.json" and not _LEARNING_NAME.fullmatch(name):
        raise ValueError(f"ARTIFACT_NAME_INVALID:{name}")
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("invalid session directory")
    path=folder/name
    if path.parent!=folder and (path.parent.is_symlink() or not path.parent.is_dir()):
        raise ValueError("invalid learning artifact directory")
    if path.is_symlink():
        raise ValueError(f"ARTIFACT_LINK_NOT_ALLOWED:{name}")
    return path

def read_report_bytes(path: Path) -> bytes:
    try:
        return bounded_local_bytes(path,MAX_REPORT_BYTES)
    except FileNotFoundError as exc:
        raise ValueError(f"ARTIFACT_MISSING:{path.name}") from exc


def decode_report_json(raw: bytes):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)

def default_test_reports_root() -> Path:
    override = os.environ.get("JOLIGHT_TEST_REPORT_DIR", "").strip()
    if override:
        return Path(os.path.expandvars(os.path.expanduser(override)))
    return Path.home() / "Documents" / "JoLightAI" / "Testberichte"


class TestReportStore:
    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else default_test_reports_root()
        if self.root.is_symlink():
            raise ValueError("report root must not be a symbolic link")
        self.root.mkdir(parents=True, exist_ok=True)

    def _session_dir(self, session_id: str) -> Path:
        name=safe_identifier(session_id)
        if self.root.is_symlink() or not self.root.is_dir():
            raise ValueError("invalid report root")
        folder=self.root/name
        if folder.is_symlink():
            raise ValueError("invalid session directory")
        return folder

    def _atomic_text(self, path: Path, text: str) -> Path:
        if path.is_symlink() or path.parent.is_symlink() or not path.parent.is_dir():
            raise ValueError("invalid report destination")
        fd, temp_name = tempfile.mkstemp(prefix=".jolight-test-", dir=path.parent, text=True)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            for attempt in range(7):
                try:
                    os.replace(temp_path, path)
                    return path
                except PermissionError:
                    if attempt == 6:
                        raise
                    time.sleep(0.01 * (2 ** attempt))
            raise RuntimeError("unreachable atomic replace state")
        except BaseException:
            try:
                if temp_path.exists():
                    temp_path.unlink()
            except OSError:
                pass
            raise

    def create(self, session_id: str, metadata: Mapping[str, Any]) -> Path:
        folder = self._session_dir(session_id)
        payload=dict(metadata)
        if payload.get("session_id",session_id)!=session_id:
            raise ValueError("session identity mismatch")
        payload["session_id"]=session_id
        folder.mkdir(parents=True, exist_ok=False)
        self.write_json(session_id, "session.json", payload)
        events = folder / "events.jsonl"
        with events.open("w", encoding="utf-8", newline="\n") as stream:
            stream.flush(); os.fsync(stream.fileno())
        return folder

    def append_event(self, session_id: str, event: Mapping[str, Any]) -> None:
        folder = self._session_dir(session_id)
        payload = sanitize_for_support(dict(event))
        line = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"
        path=report_member(folder,"events.jsonl")
        if path.exists() and not path.is_file():
            raise ValueError("invalid event report")
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line); stream.flush(); os.fsync(stream.fileno())

    def write_json(self, session_id: str, name: str, payload: Any) -> Path:
        if not isinstance(name,str) or not _LOCAL_NAME.fullmatch(name) or not name.endswith(".json"):
            raise ValueError("report JSON name must be a local .json file")
        clean = sanitize_for_support(payload)
        text = json.dumps(clean, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
        return self._atomic_text(self._session_dir(session_id) / name, text)

    def write_summary(self, session_id: str, text: str) -> Path:
        clean = sanitize_for_support(str(text))
        return self._atomic_text(self._session_dir(session_id) / "summary.txt", clean + "\n")

    def read_session(self, session_id: str) -> dict[str, Any]:
        path = report_member(self._session_dir(session_id),"session.json")
        raw = decode_report_json(read_report_bytes(path))
        return raw if isinstance(raw, dict) else {}

    def unfinished_sessions(self) -> tuple[str, ...]:
        if not self.root.exists():
            return ()
        result = []
        for folder in sorted(self.root.iterdir(), key=lambda item: item.name):
            if (not folder.is_symlink() and folder.is_dir() and _LOCAL_NAME.fullmatch(folder.name)
                    and (folder / "session.json").is_file() and not (folder / "session.json").is_symlink()
                    and not (folder / "manifest.json").exists()):
                result.append(folder.name)
        return tuple(result)

    def finalize(self, session_id: str, terminal_payload: Mapping[str, Any]) -> Path:
        folder = self._session_dir(session_id)
        current = self.read_session(session_id)
        current.update(dict(terminal_payload))
        if current.get("session_id")!=session_id:
            raise ValueError("session identity mismatch")
        self.write_json(session_id, "session.json", current)
        files: dict[str, str] = {}
        names=list(FINAL_REPORT_NAMES)
        learning=folder/"learning-artifacts"
        if learning.is_symlink():
            raise ValueError("invalid learning artifact directory")
        if learning.is_dir():
            names.extend(f"learning-artifacts/{path.name}" for path in sorted(learning.iterdir())
                         if _LEARNING_NAME.fullmatch(f"learning-artifacts/{path.name}"))
        for name in names:
            path=report_member(folder,name)
            if path.exists():
                files[name]=hashlib.sha256(read_report_bytes(path)).hexdigest()
        manifest = {"schema": REPORT_SCHEMA, "session_id": session_id, "files": files}
        return self.write_json(session_id, "manifest.json", manifest)
