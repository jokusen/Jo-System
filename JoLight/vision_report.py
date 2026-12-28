"""JoLight Vision Lab report from explicit, stable private archive copies.

Port of the original Vision Lab profile/rig/show HTML report. Historical
records are evidence of stored observations, not camera availability,
installation, physical calibration, or authorization to use a model.
"""
from __future__ import annotations

import argparse
from html import escape
import json
from pathlib import Path
import sys

from . import visual_learning_summary as learning
from .visual_candidate_store import ARCHIVE_NAME, read_archive, _read_json
from .vision_session_store import VisionSessionStore, read_show_session
from .recognition_dataset import inspect_dataset
from .research_archive import inspect_archive

MAX_DIRECTORY_ENTRIES = 4096
RECENT_SHOWS = 12
_ERRORS = (OSError, ValueError, UnicodeError, RecursionError, OverflowError)


def _profiles(raw):
    if (not isinstance(raw, dict) or type(raw.get("version")) is not int
            or raw["version"] != 3 or not isinstance(raw.get("runs"), list)
            or len(raw["runs"]) > learning.MAX_RUNS):
        raise ValueError("invalid legacy profile archive")
    names = set()
    for row in raw["runs"]:
        row = learning._object(row)
        fixture = learning._text(row.get("fixture"))
        profile = row.get("profile")
        names.add(fixture if profile in (None, "") else learning._text(profile))
    rows = []
    for name in sorted(names):
        summary = learning.summarize_profile(raw, name)
        rows.append({"profile": name, **{key: summary.get(key) for key in
                    ("total_runs", "accepted_runs", "confidence_median",
                     "brightness_gamma", "response_time_ms")}})
    return {"status": "recorded", "rows": rows}


def _optional_profiles(root, candidate=False):
    path = root / (ARCHIVE_NAME if candidate else "fixture_vision_profiles.json")
    try:
        # Distinguish a missing name from an invalid (including dangling) link.
        path.lstat()
    except FileNotFoundError:
        return {"status": "missing", "rows": []}
    except _ERRORS:
        return {"status": "invalid", "rows": []}
    try:
        return _profiles(read_archive(root) if candidate else _read_json(path))
    except _ERRORS:
        return {"status": "invalid", "rows": []}


def _rig(store):
    try:
        doc = store.load_rig_map()
        if doc is None:
            return {"status": "missing", "rows": []}
        rows = [{key: row.get(key) for key in
                 ("fixture", "screen_x", "screen_y", "confidence")}
                for row in doc["fixtures"]]
        return {"status": "recorded", "rows": rows,
                "located": sum(row["screen_x"] is not None for row in rows)}
    except _ERRORS:
        return {"status": "invalid", "rows": []}


def _shows(root):
    directory = root / "sessions"
    try:
        directory.lstat()
    except FileNotFoundError:
        return {"status": "missing", "rows": []}
    except _ERRORS:
        return {"status": "invalid", "rows": []}
    try:
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("invalid show directory")
        names = []
        for index, path in enumerate(directory.iterdir(), 1):
            if index > MAX_DIRECTORY_ENTRIES:
                raise ValueError("show directory limit exceeded")
            if path.name.startswith("show_") and path.suffix == ".json":
                names.append(path)
    except _ERRORS:
        return {"status": "invalid", "rows": []}
    rows, invalid = [], 0
    # Match the original recent filename window, not a claim about chronological
    # recency for renamed files. Expose both invalid and uninspected members.
    for path in sorted(names, reverse=True)[:RECENT_SHOWS]:
        try:
            doc = read_show_session(path)
            s = doc["summary"]
            rows.append({"created_at": doc["created_at"],
                         **{key: s.get(key) for key in ("frames", "score",
                            "brightness_mean", "motion_mean", "coverage_mean",
                            "overexposed_mean", "beat_alignment")}})
        except _ERRORS:
            invalid += 1
    return {"status": "partial" if invalid else "recorded",
            "rows": rows, "available": len(names), "invalid": invalid,
            "not_inspected": max(0, len(names)-RECENT_SHOWS)}


def _optional_inspection(path, reader):
    if path is None:
        return {"status": "not_selected"}
    try:
        return {"status": "inspected", **reader(path)}
    except _ERRORS:
        return {"status": "invalid"}


def build_report(root, *, dataset=None, research=None):
    """Reuse the established archive readers; never follow stored references."""
    store = VisionSessionStore(root)
    return {
        "schema": "jolight-vision-report-v1",
        "physical_calibration_verified": False, "hardware_control": False,
        "profiles": _optional_profiles(store.root),
        "candidates": _optional_profiles(store.root, candidate=True),
        "rig": _rig(store), "shows": _shows(store.root),
        "dataset": _optional_inspection(dataset, inspect_dataset),
        "research": _optional_inspection(research, inspect_archive),
    }


def _cell(value):
    return escape("—" if value is None else str(value))


def _section(title, data, columns=()):
    details = "".join(f"<dt>{_cell(key)}</dt><dd>{_cell(value)}</dd>"
                      for key, value in data.items() if key != "rows")
    table = ""
    if columns:
        heads = "".join(f"<th>{_cell(key)}</th>" for key in columns)
        rows = "".join("<tr>" + "".join(f"<td>{_cell(row.get(key))}</td>" for key in columns)
                       + "</tr>" for row in data.get("rows", []))
        table = f"<table><thead><tr>{heads}</tr></thead><tbody>{rows}</tbody></table>"
    return f"<section><h2>{_cell(title)}</h2><dl>{details}</dl>{table}</section>"


def render_html(report):
    """An inert local HTML page; all supplied text is escaped."""
    profiles = ("profile", "total_runs", "accepted_runs", "confidence_median",
                "brightness_gamma", "response_time_ms")
    sections = [
        _section("Historische Lampenprofile (aus gespeicherten Läufen)", report["profiles"], profiles),
        _section("Kalibrierungskandidaten (nicht übernommen)", report["candidates"], profiles),
        _section("Rig-Kamerazuordnung", report["rig"],
                 ("fixture", "screen_x", "screen_y", "confidence")),
        _section("Show-Beobachtung (letzte 12 Dateinamen)", report["shows"],
                 ("created_at", "frames", "score", "brightness_mean", "motion_mean",
                  "coverage_mean", "overexposed_mean", "beat_alignment")),
        _section("Erkennungsdataset", report["dataset"]),
        _section("Fixture-Forschung", report["research"]),
    ]
    return ("<!doctype html><html lang='de'><head><meta charset='utf-8'>"
            "<title>JoLight Vision Lab – Archivbericht</title>"
            "<style>body{font:14px system-ui;background:#111;color:#eee;margin:28px}"
            "section{background:#1b1b1b;padding:16px;margin:16px 0;border-radius:12px;overflow:auto}"
            "table{border-collapse:collapse;width:100%}td,th{padding:8px;border-bottom:1px solid #444;text-align:left}"
            "dt{font-weight:bold}dd{margin-bottom:4px}</style></head><body>"
            "<h1>JoLight Vision Lab – Archivbericht</h1>"
            "<p>Nur gespeicherte Beobachtungen. Kein Nachweis einer Installation, physischen Kalibrierung, "
            "aktuellen Kamera oder Freigabe zur Steuerung. Fehlende Werte sind keine Nullwerte.</p>"
            + "".join(sections) + "</body></html>")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--research", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = build_report(args.root, dataset=args.dataset, research=args.research)
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
              if args.json else render_html(report))
    except _ERRORS:
        print("Vision archive could not be inspected", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
