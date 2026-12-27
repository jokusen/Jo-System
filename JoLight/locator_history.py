"""JoLight saved locator and beam-target observations, for offline inspection.

Recompute historical summaries, not active rig maps or executable poses.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median
import sys
from typing import Any

from .visual_learning_summary import _number, _text, _object, _bool, _pairs, _invalid_constant

MAX_BYTES = 16 * 1024 * 1024
LOCATOR_LIMIT = 240
BEAM_LIMIT = 160


def _history(raw: Any, fixture: str, limit: int):
    doc = _object(raw)
    if type(doc.get("version")) is not int or doc["version"] != 1:
        raise ValueError("Invalid history schema")
    fixtures = _object(doc.get("fixtures"))
    if len(fixtures) > 512:
        raise ValueError("Too many fixture records")
    if _text(fixture) not in fixtures:
        raise ValueError("Requested fixture not found")
    rows = _object(fixtures[fixture]).get("observations")
    if not isinstance(rows,list) or len(rows) > limit:
        raise ValueError("Invalid observation history")
    return [_object(row) for row in rows]


def _camera(value):
    if type(value) is int:
        _number(value, 0, 1000000)
        return value
    return _text(value)


def _roi(value):
    if value is None or value == []:
        return None
    if not isinstance(value,(list,tuple)) or len(value)!=4:
        raise ValueError("Invalid ROI")
    coords = tuple(_number(x,0,1) for x in value)
    if not coords[0]<coords[2] or not coords[1]<coords[3]:
        raise ValueError("Invalid ROI")
    return coords


def _optional(row,key,low=0,high=1):
    return None if row.get(key) is None else _number(row[key],low,high)


def _median_fields(rows, keys):
    result = {}
    counts = {}
    for key in keys:
        values = [row[key] for row in rows if row.get(key) is not None]
        if values:
            result[key] = round(median(values),5)
            counts[key] = len(values)
    result["metric_sample_counts"] = counts
    return result


def summarize_locator(raw: Any, fixture: str, camera_index: int | str) -> dict:
    """Original recognition-only median hints, scoped to one recorded camera."""
    camera_index = _camera(camera_index)
    history = _history(raw, fixture, LOCATOR_LIMIT)
    selected = 0
    legacy = 0
    rejected = 0
    incomplete = 0
    duplicates = 0
    good = []
    by_time = {}
    for row in history:
        if row.get("camera_index") is None:
            continue
        if _camera(row["camera_index"]) != camera_index:
            continue
        selected += 1
        flag = _bool(row["accepted"]) if "accepted" in row else None
        if row.get("coordinate_space") != "full_frame_v2":
            legacy += 1
            continue
        if flag is not True:
            rejected += 1
            continue
        x,y = _optional(row,"screen_x"),_optional(row,"screen_y")
        confidence = _optional(row,"confidence")
        roi = _roi(row.get("suggested_roi"))
        clean = {"screen_x":x,"screen_y":y,"confidence":confidence,
                 "brightness":_optional(row,"brightness"),"coverage":_optional(row,"coverage"),
                 "suggested_roi":roi}
        if x is None or y is None or confidence is None or confidence < .18:
            incomplete += 1
            continue
        stamp = _number(row.get("created_at"),0,1e12)
        if stamp in by_time:
            if by_time[stamp] != clean:
                raise ValueError("Conflicting observation timestamp")
            duplicates += 1
            continue
        by_time[stamp] = clean
        good.append(clean)
    result = {"schema":"jolight-locator-history-v1","total_observations":len(history),
              "selected_camera_observations":selected,"legacy_coordinate_observations":legacy,
              "rejected_or_unmarked_observations":rejected,"incomplete_observations":incomplete,
              "duplicate_observations":duplicates,"coordinate_observations":len(good),
              "historical_candidate_available":False,"physical_location_verified":False,
              "comparable_capture_verified":False,"independent_observations_verified":False,
              "hardware_control":False}
    if good:
        result.update(_median_fields(good,("screen_x","screen_y","brightness","coverage","confidence")))
        rois = [row["suggested_roi"] for row in good if row["suggested_roi"] is not None]
        if rois:
            # Rounded presentation must not turn a tiny region into an invalid box.
            box = [round(median(r[i] for r in rois),5) for i in range(4)]
            if box[0]<box[2] and box[1]<box[3]:
                result["suggested_roi"] = box
        result["historical_candidate_available"] = (
            len(good)>=2 and median(row["confidence"] for row in good)>=.22)
    return result


def summarize_beam_targets(raw: Any, fixture: str) -> dict:
    """Original recent-best ordering of reported accepted beam observations.

    Only historic metric consistency is checked; the recorded pose is not
    a recommendation, validation of clearance, or permission to move a lamp.
    """
    history = _history(raw,fixture,BEAM_LIMIT)
    accepted = []
    by_time = {}
    for row in history:
        if not _bool(row.get("accepted")):
            continue
        clean = {
            "pan":_number(row.get("pan"),0,1),"tilt":_number(row.get("tilt"),0,1),
            "score":_number(row.get("score"),0,1),
            "brightness":_number(row.get("brightness"),0,1),
            "signal_to_noise":_number(row.get("signal_to_noise"),0,1e9),
            "coverage":_number(row.get("coverage"),0,1),
            "overexposed_fraction":_number(row.get("overexposed_fraction"),0,1),
            "centroid_x":_number(row.get("centroid_x"),0,1),
            "centroid_y":_number(row.get("centroid_y"),0,1),
            "suggested_roi":_roi(row.get("suggested_roi")),
            "created_at":_number(row.get("created_at"),0,1e12),
        }
        if not (clean["brightness"]>=.018 and clean["signal_to_noise"]>=3.0
                and clean["coverage"]>=.00015 and clean["overexposed_fraction"]<=.12):
            raise ValueError("Accepted beam record contradicts reported thresholds")
        stamp = clean["created_at"]
        if stamp in by_time:
            if by_time[stamp] != clean:
                raise ValueError("Conflicting beam observation timestamp")
            continue
        by_time[stamp]=clean
        accepted.append(clean)
    result = {"schema":"jolight-beam-target-history-v1","total_observations":len(history),
              "accepted_observations":len(accepted),"considered_recent_accepted":min(40,len(accepted)),
              "best_recorded_pose":None,"physical_target_verified":False,
              "physical_clearance_verified":False,"hardware_control":False,
              "comparable_capture_verified":False,"current_pose_verified":False}
    if accepted:
        best = max(accepted[-40:],key=lambda row:(row["score"],row["created_at"]))
        result["best_recorded_pose"] = {"pan":round(best["pan"],5),"tilt":round(best["tilt"],5),
                                       "score":round(best["score"],4)}
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind",choices=("locator","beam"))
    parser.add_argument("snapshot",type=Path)
    parser.add_argument("--fixture",required=True)
    camera = parser.add_mutually_exclusive_group()
    camera.add_argument("--camera-index",type=int)
    camera.add_argument("--camera-name")
    args = parser.parse_args(argv)
    try:
        selected = args.camera_index if args.camera_index is not None else args.camera_name
        if (args.kind=="locator") != (selected is not None):
            raise ValueError("Camera selection required only for locator")
        if not args.snapshot.is_file():
            raise ValueError("Not a regular file")
        with args.snapshot.open("rb") as stream:
            raw = stream.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:
            raise ValueError("Snapshot too large")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,parse_constant=_invalid_constant)
        result = (summarize_locator(data,args.fixture,selected) if args.kind=="locator"
                  else summarize_beam_targets(data,args.fixture))
        print(json.dumps(result,allow_nan=False,sort_keys=True))
    except (OSError,ValueError,RecursionError):
        print("Invalid or unavailable locator history", file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
