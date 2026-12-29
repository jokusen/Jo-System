from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import json
import os
import platform
import re
import sys
import time
import stat
import tempfile
import uuid
import zipfile

from .runtime_diagnostics import analyze_runtime_text
from .research_archive import _regular, MAX_JSON, MAX_SAMPLES
from .fixture_knowledge import _advisory_file_lock


SUPPORT_FORMAT_VERSION = 1
MAX_IMAGE_LIMIT_BYTES = 200 * 1024 * 1024
DEFAULT_IMAGE_LIMIT_BYTES = 0
REPORTS_FOLDER_PARTS = ("JoLightAI", "Testberichte")
_SECRET_KEY = re.compile(
    r"(?:password|passwd|secret|token|api[_-]?key|authorization|credential|wifi[_-]?key|"
    r"username|app[_-]?key|client[_-]?key|hue[_-]?key)",
    re.IGNORECASE,
)
_URL_USERINFO = re.compile(r"([a-z][a-z0-9+.-]*://)([^/@\s]+)@", re.IGNORECASE)
_QUERY_SECRET = re.compile(
    r"([?&](?:password|passwd|token|api[_-]?key|secret)=)[^&#\s]+",
    re.IGNORECASE,
)
_HUE_API_PATH = re.compile(r"(/api/)[A-Za-z0-9_-]{8,}",re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SupportBundleResult:
    path: str
    included_images: int
    skipped_images: int
    explicit_errors: int


def _windows_documents_from_registry() -> Path | None:
    try:
        import winreg  # type: ignore
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, "Personal")
        expanded = os.path.expandvars(str(value)).strip()
        return Path(expanded) if expanded else None
    except Exception:
        return None


def documents_directory() -> Path:
    """Return the user's real Documents folder, including OneDrive redirection."""
    override = os.environ.get("JOLIGHT_DOCUMENTS_DIR", "").strip()
    if override:
        path = Path(os.path.expandvars(os.path.expanduser(override)))
    else:
        path = _windows_documents_from_registry() if os.name == "nt" else None
        if path is None:
            path = Path.home() / "Documents"
    path.mkdir(parents=True, exist_ok=True)
    return path


def support_reports_directory() -> Path:
    """Return JoLight's dedicated upload-report folder below Documents."""
    path = documents_directory().joinpath(*REPORTS_FOLDER_PARTS)
    path.mkdir(parents=True, exist_ok=True)
    return path


_NUMBERED_REPORT = re.compile(r"^\d{4}__(.+)$")
_REPORT_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}__JoLightAI_Testbericht_[A-Za-z0-9_.-]+\.zip$")


def _report_remainder(path: Path) -> str | None:
    """Return the stable part of a JoLight report name, excluding its rank."""
    if path.suffix.lower() != ".zip" or path.is_symlink() or not path.is_file():
        return None
    name = path.name
    match = _NUMBERED_REPORT.match(name)
    remainder = match.group(1) if match else name
    return remainder if _REPORT_NAME.fullmatch(remainder) else None


def _install_newest_first_report(temp_path: Path, destination: Path, remainder: str) -> Path:
    """Install a report as 0001 and move older JoLight reports down safely.

    Windows Explorer's normal ascending name sort therefore always shows the
    latest ZIP first.  Only JoLight-owned report ZIPs in the dedicated folder
    are renamed; unrelated user files are never touched.
    """
    # Verify atomic no-clobber installation is supported before moving
    # any existing report (e.g. some removable filesystems lack hard links).
    probe=destination/f".jolight-link-probe-{uuid.uuid4().hex}.tmp"
    os.link(temp_path,probe)
    probe.unlink()
    existing: list[tuple[Path, str]] = []
    for path in destination.iterdir():
        old_remainder = _report_remainder(path)
        if old_remainder is not None:
            existing.append((path, old_remainder))
    existing.sort(key=lambda item: (-item[0].stat().st_mtime_ns, item[0].name.casefold()))

    staged: list[tuple[Path, Path, str]] = []
    moved_to_targets: list[tuple[Path, Path]] = []
    try:
        for index, (old_path, old_remainder) in enumerate(existing, 1):
            fd, stage_name = tempfile.mkstemp(prefix=".jolight-report-rotate-",suffix=".tmp",dir=destination)
            os.close(fd)
            stage = Path(stage_name)
            try:
                os.replace(old_path, stage)
            except BaseException:
                stage.unlink(missing_ok=True)
                raise
            staged.append((stage, old_path, old_remainder))
        for rank, (stage, _old_path, old_remainder) in enumerate(staged, 2):
            target=destination / f"{rank:04d}__{old_remainder}"
            os.link(stage,target); moved_to_targets.append((target,stage)); stage.unlink()
        final_path = destination / f"0001__{remainder}"
        os.link(temp_path, final_path)
        temp_path.unlink()
        return final_path
    except Exception:
        # Best-effort rollback keeps existing reports available if a cloud-sync
        # client or virus scanner briefly locks one of the files.
        for target,stage in reversed(moved_to_targets):
            if target.exists() and not stage.exists():
                try:
                    os.link(target,stage); target.unlink()
                except OSError:
                    pass
        for stage, old_path, _old_remainder in reversed(staged):
            if stage.exists() and not old_path.exists():
                try:
                    os.link(stage, old_path); stage.unlink()
                except OSError:
                    pass
        raise


def _sanitize_text(value: str) -> str:
    text = _URL_USERINFO.sub(r"\1***@", str(value))
    text = _QUERY_SECRET.sub(r"\1***", text)
    text = _HUE_API_PATH.sub(r"\1<REDACTED>", text)
    try:
        home = str(Path.home())
        if home and len(home) > 3:
            text = text.replace(home, "<HOME>")
            text = text.replace(home.replace("\\", "/"), "<HOME>")
    except Exception:
        pass
    return text


def sanitize_for_support(value: Any) -> Any:
    """Remove credentials and personal home paths from exported diagnostics."""
    if isinstance(value, dict):
        clean: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            clean[name] = "<REDACTED>" if _SECRET_KEY.search(name) else sanitize_for_support(item)
        return clean
    if isinstance(value, (list, tuple)):
        return [sanitize_for_support(item) for item in value]
    if isinstance(value, str):
        return _sanitize_text(value)
    return value


def bounded_local_bytes(path: Path, limit: int) -> bytes:
    """Read only one bounded regular file; reject symlink or replacement."""
    before=path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_size>limit:
        raise ValueError("unsupported local report member")
    fd=os.open(path,os.O_RDONLY|getattr(os,"O_BINARY",0)|getattr(os,"O_NOFOLLOW",0))
    with os.fdopen(fd,"rb") as stream:
        opened=os.fstat(stream.fileno())
        if (opened.st_dev,opened.st_ino)!=(before.st_dev,before.st_ino) or not stat.S_ISREG(opened.st_mode):
            raise ValueError("report member changed before reading")
        raw=stream.read(limit+1)
        after=os.fstat(stream.fileno())
    if len(raw)>limit or (opened.st_size,opened.st_mtime_ns)!=(after.st_size,after.st_mtime_ns) or len(raw)!=after.st_size:
        raise ValueError("report member changed or exceeds limit")
    return raw

def _load_manifest(path: Path) -> dict[str, Any]:
    if not _regular(path, MAX_JSON):
        raise ValueError("manifest.json fehlt")
    try:
        raw = json.loads(bounded_local_bytes(path,MAX_JSON).decode("utf-8"))
    except (OSError,ValueError,UnicodeError) as exc:
        raise ValueError("manifest.json konnte nicht dekodiert werden") from exc
    if not isinstance(raw,dict):
        raise ValueError("manifest.json muss ein JSON-Objekt sein")
    return raw


def _load_samples(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    parse_errors: list[str] = []
    if not _regular(path, MAX_SAMPLES):
        return rows, parse_errors
    try:
        lines = bounded_local_bytes(path,MAX_SAMPLES).decode("utf-8").splitlines()
    except Exception as exc:
        return rows, [f"samples.jsonl konnte nicht gelesen werden: {exc}"]
    for line_no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
            else:
                parse_errors.append(f"Zeile {line_no}: kein JSON-Objekt")
        except Exception as exc:
            parse_errors.append(f"Zeile {line_no}: {exc}")
    return rows, parse_errors


def summarize_session(manifest: dict[str, Any], samples: list[dict[str, Any]],
                      extra_errors: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    plan = dict(manifest.get("plan") or {})
    research_state=dict(manifest.get("research_state") or {})
    research_status=str(research_state.get("completion_kind") or
                        ("completed" if manifest.get("finished_at") else "unknown"))
    kinds = Counter(str(row.get("kind") or "unknown") for row in samples)
    reasons: Counter[str] = Counter()
    failed_checks: Counter[str] = Counter()
    strategies: Counter[str] = Counter()
    explicit_errors: list[dict[str, Any]] = []
    pan_spans: list[float] = []
    tilt_spans: list[float] = []
    ambient_maps: dict[str,dict[str,Any]] = {}
    ambient_scenes: Counter[str] = Counter()
    ambient_restore: bool | None = None
    ambient_restore_details: dict[str,Any] = {}
    ambient_separability: dict[str,Any] = {}
    ambient_session: dict[str,Any] = {}
    camera_diagnostics: dict[str,Any] = {}
    beam_targets: list[dict[str,Any]] = []
    gobo_tests: list[dict[str,Any]] = []
    is_fixture_research=str(manifest.get("kind") or "")=="fixture_research"
    research_values: dict[int,set[int]] = {}
    research_phases: Counter[str] = Counter()

    for row in samples:
        if is_fixture_research:
            try:
                channel=int(row.get("channel",0)); value=int(row.get("value",-1))
                if channel>0 and str(row.get("phase"))=="scan" and 0<=value<=255:
                    research_values.setdefault(channel,set()).add(value)
                research_phases[str(row.get("phase") or "unknown")]+=1
            except (TypeError,ValueError):pass
        payload = dict(row.get("payload") or {})
        if row.get("kind") == "ambient_session":
            ambient_session=payload
        elif row.get("kind") == "ambient_map" and payload.get("light_id"):
            ambient_maps[str(payload["light_id"])]=payload
        elif row.get("kind") == "ambient_map_complete":
            ambient_separability=dict(payload.get("spatial_separability") or {})
        elif row.get("kind") == "ambient_scene":
            ambient_scenes[str(payload.get("name") or "unbekannt")]+=1
        elif row.get("kind") == "ambient_restore":
            ambient_restore=bool(payload.get("success"))
            ambient_restore_details=payload
        elif row.get("kind") == "camera_diagnostics":
            camera_diagnostics=payload
        elif row.get("kind") == "beam_target":
            beam_targets.append(payload)
        if row.get("kind") == "calibration":
            gobo=dict(dict(payload.get("capability_tests") or {}).get("gobo") or {})
            if gobo.get("tested"):gobo_tests.append({"fixture":str(row.get("fixture") or ""),**gobo})
        if row.get("kind") == "error":
            explicit_errors.append(payload)
        for reason in payload.get("rejection_reasons") or []:
            reasons[str(reason)] += 1
        for key, passed in dict(payload.get("quality_checks") or {}).items():
            if passed is False:
                failed_checks[str(key)] += 1
        for key in ("pan_probe_strategy", "tilt_probe_strategy"):
            if payload.get(key):
                strategies[str(payload[key])] += 1
        for key, target in (("pan_span_px", pan_spans), ("tilt_span_px", tilt_spans)):
            try:
                target.append(float(payload[key]))
            except (KeyError, TypeError, ValueError):
                pass
    explicit_errors.extend(dict(item) for item in (extra_errors or []) if isinstance(item, dict))
    unique_errors=[]; seen_errors=set()
    for item in explicit_errors:
        try:stamp=round(float(item.get("created_at",0) or 0),3)
        except (TypeError,ValueError):stamp=0.0
        key=(str(item.get("stage") or ""),str(item.get("message") or ""),stamp)
        if key in seen_errors:continue
        seen_errors.add(key); unique_errors.append(item)
    explicit_errors=unique_errors

    def span_stats(values: list[float]) -> dict[str, float] | None:
        if not values:
            return None
        return {
            "minimum": round(min(values), 2),
            "maximum": round(max(values), 2),
            "average": round(sum(values) / len(values), 2),
        }

    return {
        "format_version": SUPPORT_FORMAT_VERSION,
        "session_id": str(manifest.get("session_id") or plan.get("session_id") or "unknown"),
        "status": str(
            research_status if is_fixture_research
            else plan.get("status") or ("completed" if manifest.get("finished_at") else "unknown")
        ),
        "finish_reason": str(manifest.get("finish_reason") or plan.get("last_message") or ""),
        "mode": str(dict(plan.get("settings") or {}).get("mode") or plan.get("mode") or manifest.get("kind") or "unknown"),
        "fixtures": list(dict(plan.get("settings") or {}).get("fixtures") or ([manifest.get("fixture")] if manifest.get("fixture") else [])),
        "completed_runs": int(plan.get("completed_runs", 0) or 0),
        "accepted_runs": int(plan.get("accepted_runs", 0) or 0),
        "diagnostic_runs": int(plan.get("diagnostic_runs", 0) or 0),
        "locator_failures": int(plan.get("locator_failures", 0) or 0),
        "sample_kinds": dict(sorted(kinds.items())),
        "rejection_reasons": dict(reasons.most_common()),
        "failed_quality_checks": dict(failed_checks.most_common()),
        "selected_motion_strategies": dict(strategies.most_common()),
        "pan_span_px": span_stats(pan_spans),
        "tilt_span_px": span_stats(tilt_spans),
        "ambient_light": {
            "room_name":str(ambient_session.get("room_name") or ""),
            "selected_lights":len(ambient_session.get("selected_light_ids") or ()),
            "reachable_selected_lights":int(ambient_session.get("reachable_lights",0) or 0),
            "mapped_lights":len(ambient_maps),
            "camera_visible_lights":sum(bool(item.get("visible")) for item in ambient_maps.values()),
            "safe_levels_percent":{
                light_id:int(item.get("recommended_percent",0) or 0)
                for light_id,item in sorted(ambient_maps.items())
            },
            "scenarios":dict(ambient_scenes.most_common()),
            "final_state_reached":ambient_restore,
            "original_state_restored":bool(ambient_restore_details.get("original_state_restored",ambient_restore)),
            "restore_policy":str(ambient_restore_details.get("restore_policy") or "original_state"),
            "forced_full_brightness":bool(ambient_restore_details.get("forced_full_brightness",False)),
            "target_state_summary":dict(ambient_restore_details.get("target_state_summary") or {}),
            "restore_attempts":int(ambient_restore_details.get("attempts",0) or 0),
            "restore_verified":bool(ambient_restore_details.get("verified",False)),
            "restore_failed_lights":dict(ambient_restore_details.get("failed_lights") or {}),
            "restore_verification_reads":int(ambient_restore_details.get("verification_reads",0) or 0),
            "restore_staged":bool(ambient_restore_details.get("staged_restore",False)),
            "original_state_summary":dict(ambient_session.get("original_state_summary") or {}),
            "spatial_separability":ambient_separability,
        },
        "beam_target_search":{
            "positions_tested":sum(int(item.get("positions_tested",1) or 0) for item in beam_targets),
            "accepted_positions":sum(bool(item.get("accepted")) for item in beam_targets),
            "fixtures_with_accepted_target":sorted({str(item.get("fixture") or "") for item in beam_targets
                                                     if item.get("accepted") and item.get("fixture")}),
        },
        "gobo_tests":gobo_tests,
        "fixture_research":{
            "enabled":is_fixture_research,"fixture":str(manifest.get("fixture") or ""),
            "profile":str(manifest.get("profile") or ""),"channels":int(manifest.get("channels",0) or 0),
            "observations":len(samples),"complete_channels":sum(len(values)==256 for values in research_values.values()),
            "tested_values_per_channel":{str(channel):len(values) for channel,values in sorted(research_values.items())},
            "phases":dict(research_phases),"candidate_file":str(manifest.get("candidate_file") or ""),
            "next_index":int(research_state.get("next_index",0) or 0),
            "plan_steps":int(research_state.get("plan_steps",plan.get("step_count",0)) or 0),
            "completed":bool(research_state.get("completed",False)),
        },
        "camera_diagnostics":camera_diagnostics,
        "errors": explicit_errors,
    }


def _summary_text(summary: dict[str, Any]) -> str:
    lines = [
        "JoLight AI – automatischer Testbericht",
        "=======================================",
        "",
        f"Sitzung: {summary.get('session_id', '—')}",
        f"Modus: {summary.get('mode', '—')}",
        f"Status: {summary.get('status', '—')}",
        f"Abschlussgrund: {summary.get('finish_reason') or '—'}",
        f"Abgeschlossene Läufe: {summary.get('completed_runs', 0)}",
        f"Qualitätsläufe: {summary.get('accepted_runs', 0)}",
        f"Diagnoseläufe: {summary.get('diagnostic_runs', 0)}",
        f"Nicht gefundene Lampenreaktionen: {summary.get('locator_failures', 0)}",
        "",
        "Häufige Ablehnungsgründe:",
    ]
    reasons = dict(summary.get("rejection_reasons") or {})
    lines.extend([f"- {count}× {reason}" for reason, count in reasons.items()] or ["- keine"])
    lines.extend(["", "Fehlgeschlagene Qualitätsprüfungen:"])
    checks = dict(summary.get("failed_quality_checks") or {})
    lines.extend([f"- {count}× {name}" for name, count in checks.items()] or ["- keine"])
    lines.extend(["", "Erfasste Programm-/Sitzungsfehler:"])
    errors = list(summary.get("errors") or [])
    lines.extend(
        [f"- {item.get('stage', 'unbekannt')}: {item.get('message', 'ohne Text')}" for item in errors]
        or ["- keine"]
    )
    ambient=dict(summary.get("ambient_light") or {})
    original_state=dict(ambient.get("original_state_summary") or {})
    spatial=dict(ambient.get("spatial_separability") or {})
    camera=dict(summary.get("camera_diagnostics") or {})
    runtime=dict(summary.get("runtime_diagnostics") or {})
    targets=dict(summary.get("beam_target_search") or {})
    gobos=list(summary.get("gobo_tests") or [])
    research=dict(summary.get("fixture_research") or {})
    if research.get("enabled"):
        lines.extend([
            "","Fixture-Forschung:",
            f"- Fixture: {research.get('fixture') or '—'}",
            f"- Ausgangsprofil: {research.get('profile') or '—'}",
            f"- vollständige Kanäle mit 0–255: {research.get('complete_channels',0)}/{research.get('channels',0)}",
            f"- Kameramessungen: {research.get('observations',0)}",
            f"- Planschritte: {research.get('next_index',0)}/{research.get('plan_steps',0)}",
            f"- vollständiger Durchlauf: {research.get('completed',False)}",
            f"- Testphasen: {research.get('phases') or 'keine'}",
            f"- Kandidatenprofil enthalten: {bool(research.get('candidate_file'))}",
        ])
    lines.extend([
        "",
        "Variable Grundbeleuchtung:",
        f"- Testbereich: {ambient.get('room_name') or 'manuelle Auswahl'}",
        f"- ausgewählte Lampen: {ambient.get('selected_lights',0)}",
        f"- davon beim Start erreichbar: {ambient.get('reachable_selected_lights',0)}",
        f"- kartierte Raumlampen: {ambient.get('mapped_lights',0)}",
        f"- im Kamerabild erkannt: {ambient.get('camera_visible_lights',0)}",
        f"- verwendete Szenen: {ambient.get('scenarios') or 'keine'}",
        f"- Abschlussrichtlinie: {'Testgruppe EIN mit 100 %' if ambient.get('forced_full_brightness') else ambient.get('restore_policy')}",
        f"- gewünschter Abschlusszustand erreicht: {ambient.get('final_state_reached')}",
        f"- ursprünglicher Zustand wiederhergestellt: {ambient.get('original_state_restored')}",
        f"- Abschlusszustand geprüft: {ambient.get('restore_verified')} nach {ambient.get('restore_attempts',0)} Versuch(en)",
        f"- Wiederherstellung geprüft: {ambient.get('restore_verified')} nach {ambient.get('restore_attempts',0)} Versuch(en)",
        f"- verzögerte Prüfabfragen: {ambient.get('restore_verification_reads',0)}",
        f"- gestufte Lampen-Wiederherstellung: {ambient.get('restore_staged')}",
        f"- nicht wiederhergestellte Lampen: {ambient.get('restore_failed_lights') or 'keine'}",
        f"- Zustand vor Test: {original_state.get('lights_on','—')} an / {original_state.get('lights_off','—')} aus; "
        f"Helligkeit der eingeschalteten Lampen {original_state.get('on_brightness_percent_min','—')}–{original_state.get('on_brightness_percent_max','—')} %",
        f"- räumlich getrennte Lampengruppen: {spatial.get('separable')}",
        f"- räumliche Bewertung: {spatial.get('reason') or 'noch keine Messung'}",
        "",
        "Automatische Moving-Head-Zielsuche:",
        f"- geprüfte Pan/Tilt-Zielpositionen: {targets.get('positions_tested',0)}",
        f"- akzeptierte sichtbare Zielpositionen: {targets.get('accepted_positions',0)}",
        f"- Lampen mit akzeptiertem Ziel: {targets.get('fixtures_with_accepted_target') or 'keine'}",
        f"- Gobo-Prüfungen: {len(gobos)}; davon visuell unterscheidbar: {sum(bool(item.get('visible')) for item in gobos)}",
        "",
        "Kamera-Diagnose:",
        f"- gültige Frames: {camera.get('valid_frames','—')}",
        f"- verworfene beschädigte JPEG-Frames: {camera.get('malformed_jpeg_frames','—')}",
        f"- JPEG-Decodierfehler: {camera.get('jpeg_decode_failures','—')}",
        f"- Stream-Wiederverbindungen: {camera.get('stream_reconnects','—')}",
        f"- native JPEG-Warnungen (OpenCV/libjpeg): {runtime.get('native_jpeg_warnings',0)}",
        f"- dabei gemeldete Zusatzbytes gesamt: {runtime.get('native_jpeg_extraneous_bytes_total',0)}",
        f"- Windows-MSMF-Indexwarnungen: {runtime.get('msmf_camera_index_warnings',0)}",
    ])
    lines.extend([
        "",
        "Datenschutz:",
        "- Kein Dauervideo enthalten.",
        "- Bekannte Zugangsdatenmuster werden maskiert; keine Garantie vollständiger Anonymisierung.",
        "- Persönliche Home-Pfade werden durch <HOME> ersetzt.",
    ])
    return "\n".join(lines) + "\n"


def build_support_bundle(session_dir: str | os.PathLike[str], *, app_version: str,
                         output_dir: str | os.PathLike[str] | None = None,
                         extra_errors: list[dict[str, Any]] | None = None,
                         max_image_bytes: int = DEFAULT_IMAGE_LIMIT_BYTES,
                         runtime_log_text: str | None = None) -> SupportBundleResult:
    """Create a local diagnostic ZIP; review its contents before any sharing."""
    selected = Path(session_dir)
    if selected.is_symlink():
        raise ValueError("session directory must not be a symbolic link")
    source = selected.resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"Sitzungsordner nicht gefunden: {source}")
    manifest_path = source / "manifest.json"
    samples_path = source / "samples.jsonl"
    manifest = _load_manifest(manifest_path)
    samples, parse_errors = _load_samples(samples_path)
    errors = list(extra_errors or [])
    errors.extend({"stage": "dataset_parse", "message": msg, "fatal": False} for msg in parse_errors)
    summary = summarize_session(manifest, samples, errors)
    if runtime_log_text is not None and (not isinstance(runtime_log_text,str) or len(runtime_log_text.encode("utf-8")) > 2*1024*1024):
        raise ValueError("runtime diagnostic text must be an explicit bounded local copy")
    summary["runtime_diagnostics"]=analyze_runtime_text(runtime_log_text or "")
    summary = sanitize_for_support(summary)
    safe_manifest = sanitize_for_support(manifest)
    safe_samples = [sanitize_for_support(row) for row in samples]

    destination = Path(output_dir) if output_dir is not None else support_reports_directory()
    if destination.is_symlink():
        raise ValueError("output directory must not be a symbolic link")
    destination.mkdir(parents=True, exist_ok=True)
    if type(max_image_bytes) is not int or not 0 <= max_image_bytes <= MAX_IMAGE_LIMIT_BYTES:
        raise ValueError("image limit must be within 0..200 MiB")
    session_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(summary.get("session_id") or source.name)).strip("._")
    exported_at = time.time()
    date_stamp = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(exported_at))
    remainder = f"{date_stamp}__JoLightAI_Testbericht_{session_id or 'Sitzung'}.zip"
    fd,temp_name=tempfile.mkstemp(prefix=".jolight-report-",suffix=".tmp",dir=destination)
    os.close(fd)
    temp_path=Path(temp_name)

    included_images = 0
    skipped_images = 0
    image_bytes = 0
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("HINWEIS.txt", (
                "Diese ZIP-Datei wurde von JoLight AI automatisch erzeugt.\n"
                "Lokaler Bericht; Inhalt und Bildfreigabe vor dem Teilen selbst prüfen.\n"
                "Sie enthält Messwerte, Qualitätsentscheidungen, Fehler und optional kompakte Testbilder,\n"
                "aber kein Dauervideo und keine absichtlich gespeicherten Zugangsdaten.\n"
            ))
            archive.writestr("diagnose/zusammenfassung.txt", _summary_text(summary))
            archive.writestr("diagnose/zusammenfassung.json", json.dumps(summary, ensure_ascii=False, indent=2))
            archive.writestr("diagnose/system.json", json.dumps(sanitize_for_support({
                "support_format_version": SUPPORT_FORMAT_VERSION,
                "jolight_version": app_version,
                "python_version": platform.python_version(),
                "operating_system": platform.system(),
                "os_release": platform.release(),
                "architecture": platform.machine(),
                "exported_at": exported_at,
                "executable_type": "frozen" if getattr(sys, "frozen", False) else "python",
            }), ensure_ascii=False, indent=2))
            archive.writestr("sitzung/manifest.json", json.dumps(safe_manifest, ensure_ascii=False, indent=2))
            if safe_samples:
                payload = "\n".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in safe_samples) + "\n"
                archive.writestr("sitzung/samples.jsonl", payload)

            # Fixture Researcher adds a candidate profile and a resumable
            # checkpoint. Both are compact JSON diagnostics and are sanitized
            # just like the ordinary manifest before export.
            for filename in ("candidate_fixture.json", "checkpoint.json"):
                extra_path=source / filename
                if not _regular(extra_path, MAX_JSON):
                    continue
                try:
                    extra=json.loads(bounded_local_bytes(extra_path,MAX_JSON).decode("utf-8"))
                    archive.writestr(f"sitzung/{filename}",json.dumps(sanitize_for_support(extra),ensure_ascii=False,indent=2))
                except Exception as exc:
                    archive.writestr(f"diagnose/{filename}.error.txt",_sanitize_text(str(exc)))

            image_dir = source / "images"
            if image_dir.is_dir() and not image_dir.is_symlink():
                for image_path in sorted(image_dir.iterdir()):
                    if (not image_path.is_file()) or image_path.is_symlink():
                        continue
                    if image_path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                        continue
                    size = image_path.stat().st_size
                    if image_bytes + size > max(0, int(max_image_bytes)):
                        skipped_images += 1
                        continue
                    if size == 0 or max_image_bytes == 0:
                        skipped_images += 1
                        continue
                    try:
                        content=bounded_local_bytes(image_path,max_image_bytes-image_bytes)
                    except (OSError,ValueError):
                        skipped_images+=1
                        continue
                    archive.writestr(f"sitzung/images/{image_path.name}",content)
                    image_bytes += len(content)
                    included_images += 1
            archive.writestr("diagnose/bildexport.json", json.dumps({
                "included_images": included_images,
                "skipped_images": skipped_images,
                "included_image_bytes": image_bytes,
                "limit_bytes": max(0, int(max_image_bytes)),
            }, ensure_ascii=False, indent=2))
        lock_target=destination/"jolight-reports"
        if destination.joinpath(".jolight-reports.lock").is_symlink():
            raise ValueError("invalid report rotation lock")
        with _advisory_file_lock(lock_target):
            final_path = _install_newest_first_report(temp_path, destination, remainder)
    except Exception:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise
    return SupportBundleResult(
        path=str(final_path),
        included_images=included_images,
        skipped_images=skipped_images,
        explicit_errors=len(list(summary.get("errors") or [])),
    )
