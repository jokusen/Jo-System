"""JoLight saved visual calibration aggregation and virtual dimmer prediction.

Works with an explicit copy of the VisionStore v3 metrics JSON. Never writes
a learned model, reads camera frames, accesses hardware or promotes a profile.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
from statistics import median
import sys
from typing import Any

MAX_BYTES = 16 * 1024 * 1024
MAX_RUNS = 300

METRIC_RANGES = {
    "brightness_gamma": (.25, 5.0),
    "pan_span_px": (0, 1_000_000),
    "tilt_span_px": (0, 1_000_000),
    "response_time_ms": (0, 1_000_000_000),
    "background_stability": (0, 1),
    "signal_to_noise": (0, 1_000_000_000),
    "color_accuracy": (0, 1),
    "overexposed_fraction": (0, 1),
}
BRIGHTNESS_LABELS = {"20%", "50%", "80%"}
COLOR_LABELS = {"red", "green", "blue", "white50"}
DIRECTIONS = {"unknown", "left", "right", "up", "down"}


def _number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError("Invalid metric")
    return float(value)


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("Invalid run metadata")
    return value


def _object(value):
    if not isinstance(value, dict):
        raise ValueError("Invalid metrics object")
    return value


def _bool(value):
    if type(value) is not bool:
        raise ValueError("Invalid boolean")
    return value


def _vector(value, length, low, high):
    if not isinstance(value, (tuple, list)) or len(value) != length:
        raise ValueError("Invalid vector")
    return tuple(_number(x, low, high) for x in value)


def _rgb(value):
    if not isinstance(value, (tuple, list)) or len(value) != 3 or any(
            type(x) is not int or not 0 <= x <= 255 for x in value):
        raise ValueError("Invalid RGB")
    return tuple(value)


def _view(row):
    camera = row.get("camera_index")
    if type(camera) is int:
        _number(camera, 0, 1000000)
    else:
        _text(camera)
    roi = _vector(row.get("roi"), 4, 0, 1)
    if not roi[0] < roi[2] or not roi[1] < roi[3]:
        raise ValueError("Invalid ROI")
    return camera, roi


def _majority(runs, key):
    counts = Counter(row.get(key) for row in runs if row.get(key) not in (None, "unknown"))
    ranked = counts.most_common(2)
    if not ranked or (len(ranked) == 2 and ranked[0][1] == ranked[1][1]):
        return "unknown"
    return ranked[0][0]


def _aggregate_model(runs):
    # Original VisionStore median/majority model; keep confidence boost labeled
    # as a heuristic, not as calibrated probability or independent evidence.
    views = {_view(row) for row in runs}
    same_view = len(views) == 1
    unit_count = len({row["fixture"] for row in runs})
    position_context = same_view and unit_count == 1
    out = {"same_recorded_view": same_view, "reported_unit_count": unit_count}
    for key in ("reference_used", "brightness_monotonic", "movement_quality_complete"):
        values = [row.get(key) for row in runs]
        out[key] = False if False in values else True if all(v is True for v in values) else None
    locked = [row["camera_locked"] for row in runs if "camera_locked" in row]
    out["camera_locked_fraction"] = round(sum(locked)/len(locked),3) if locked else None
    out["camera_lock_reported_runs"] = len(locked)
    conf = median(row["confidence"] for row in runs)
    out["confidence_median"] = round(conf,3)
    out["confidence_heuristic"] = round(min(1.0,conf+min(.15,.035*math.log2(len(runs)+1))),3)
    for axis in ("pan", "tilt"):
        key = axis + "_screen_direction"
        out[key] = _majority(runs,key) if position_context else "unknown"
        vector_key = axis + "_screen_vector"
        vectors = [row[vector_key] for row in runs if row.get(vector_key) is not None]
        if vectors and position_context:
            out[vector_key] = [round(median(v[i] for v in vectors),5) for i in range(2)]
    metrics = {}
    for key in METRIC_RANGES:
        values = [row[key] for row in runs if row.get(key) is not None]
        if values and (position_context or key not in {"pan_span_px", "tilt_span_px"}):
            out[key] = round(median(values),3)
            metrics[key] = len(values)
    out["metric_sample_counts"] = metrics
    bright = {}
    colors = {}
    for label in sorted(BRIGHTNESS_LABELS):
        vals = [row["brightness_samples"][label] for row in runs if label in row["brightness_samples"]]
        if vals:
            bright[label] = round(median(vals),5)
    for label in sorted(COLOR_LABELS):
        vals = [row["color_samples"][label] for row in runs if label in row["color_samples"]]
        if vals:
            colors[label] = [int(round(median(rgb[i] for rgb in vals))) for i in range(3)]
    out["brightness_samples"] = bright
    out["color_samples"] = colors
    return out


def _accepted(row):
    clean = {"fixture":_text(row.get("fixture")), "confidence":_number(row.get("confidence"),0,1)}
    _number(row.get("created_at"),0,1e12)
    clean["camera_index"], clean["roi"] = _view(row)
    for key in ("reference_used","brightness_monotonic","camera_locked","movement_quality_complete"):
        if key in row:
            clean[key] = _bool(row[key])
    for key,(low,high) in METRIC_RANGES.items():
        if row.get(key) is not None:
            clean[key] = _number(row[key],low,high)
    for axis in ("pan","tilt"):
        key = axis + "_screen_direction"
        if row.get(key) is not None:
            direction = _text(row[key])
            if direction not in DIRECTIONS:
                raise ValueError("Invalid screen direction")
            clean[key] = direction
        key = axis + "_screen_vector"
        if row.get(key) is not None:
            clean[key] = _vector(row[key],2,-1,1)
    bright = _object(row.get("brightness_samples",{}))
    colors = _object(row.get("color_samples",{}))
    if bright.keys() - BRIGHTNESS_LABELS or colors.keys() - COLOR_LABELS:
        raise ValueError("Unsupported sample labels")
    clean["brightness_samples"] = {key:_number(value,0,1) for key,value in bright.items()}
    clean["color_samples"] = {key:_rgb(value) for key,value in colors.items()}
    return clean


def summarize_profile(raw: Any, profile: str) -> dict:
    """Summarize unique stored runs for one explicit profile, not stored model claims."""
    profile = _text(profile)
    doc = _object(raw)
    if type(doc.get("version")) is not int or doc["version"] != 3:
        raise ValueError("Unsupported VisionStore version")
    runs = doc.get("runs")
    if not isinstance(runs,list) or len(runs) > MAX_RUNS:
        raise ValueError("Invalid run history")
    seen = set()
    accepted = []
    total = 0
    for row in runs:
        row = _object(row)
        run_id = _text(row.get("run_id"))
        if run_id in seen:
            raise ValueError("Duplicate run ID")
        seen.add(run_id)
        fixture = _text(row.get("fixture"))
        raw_profile = row.get("profile")
        run_profile = fixture if raw_profile is None or raw_profile == "" else _text(raw_profile)
        flag = _bool(row.get("accepted_for_learning"))
        if run_profile != profile:
            continue
        total += 1
        if flag:
            accepted.append(_accepted(row))
    result = {"schema":"jolight-visual-learning-summary-v1","total_runs":total,
              "accepted_runs":len(accepted),"reported_accepted_only":True,
              "physical_calibration_verified":False,"comparable_capture_verified":False,
              "independent_runs_verified":False,"profile_promotion_authorized":False,
              "hardware_control":False}
    if accepted:
        result.update(_aggregate_model(accepted))
    return result


def apply_visual_brightness(rgb, dimmer, gamma=None):
    """Original empirical gamma formula, solely for virtual brightness prediction."""
    channels = _rgb(rgb)
    dimmer = _number(dimmer,0,1)
    gamma = 1.0 if gamma is None else _number(gamma,.25,5.0)
    k = dimmer ** gamma
    return tuple(max(0,min(255,int(round(c*k)))) for c in channels)


def _pairs(pairs):
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError("Invalid JSON constant")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    parser.add_argument("--profile",required=True)
    parser.add_argument("--rgb",type=int,nargs=3)
    parser.add_argument("--dimmer",type=float)
    args = parser.parse_args(argv)
    try:
        if (args.rgb is None) != (args.dimmer is None):
            raise ValueError("Provide both RGB and dimmer")
        if not args.snapshot.is_file():
            raise ValueError("Not a regular file")
        with args.snapshot.open("rb") as stream:
            raw = stream.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:
            raise ValueError("Snapshot too large")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,parse_constant=_invalid_constant)
        result = summarize_profile(data,args.profile)
        if args.rgb is not None:
            gamma = result.get("brightness_gamma")
            result["virtual_rgb"] = list(apply_visual_brightness(args.rgb,args.dimmer,gamma))
            result["virtual_gamma_source"] = "reported_run_median" if gamma is not None else "linear_fallback"
        print(json.dumps(result,allow_nan=False,sort_keys=True))
    except (OSError,ValueError,RecursionError):
        print("Invalid or unavailable visual learning snapshot",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
