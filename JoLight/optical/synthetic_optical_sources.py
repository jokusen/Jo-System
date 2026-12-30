# SPDX-License-Identifier: EUPL-1.2
"""Deterministic OFF/ON source-label benchmark for VisionLab, no hardware access.

All labels are SYNTHETIC ORACLE provenance. Region detection is not fixture
identification; physical ownership cannot be inferred from a single frame.
Generated PNGs and JSON must stay in a separate private dataset directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import struct
from pathlib import Path
import re

import numpy as np
try:
    import cv2
except ImportError:  # OpenCV is optional in the main app on some CI systems.
    cv2 = None

from JoLight.optical_regions import OpticalRegionLocator as FixtureLocator


def require_opencv() -> None:
    if cv2 is None:
        raise RuntimeError("The offline PNG benchmark requires OpenCV")

SIZE = (200, 320)  # height, width
STATES = ("off", "control", "a_only", "b_only", "both")
SCENES = (
    ("single", (("a", "direct", 75, 75, 12, 215),)),
    ("single_reflection", (
        ("a", "direct", 75, 75, 12, 215),
        ("a", "reflection", 239, 112, 13, 122))),
    ("two_sources", (
        ("a", "direct", 70, 75, 12, 215),
        ("b", "direct", 241, 115, 12, 215))),
    ("two_plus_reflection", (
        ("a", "direct", 70, 75, 12, 215),
        ("a", "reflection", 156, 151, 10, 130),
        ("b", "direct", 250, 92, 12, 225))),
    ("overlap_two", (
        ("a", "direct", 135, 80, 18, 215),
        ("b", "direct", 153, 80, 18, 225))),
    ("small_aperture", (("a", "direct", 83, 130, 6, 238),)),
    ("exposure_only", ()),
    ("hot_pixel_only", ()),
)


def canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def background() -> np.ndarray:
    """A bright static table and textured background to foil absolute thresholding."""
    h, w = SIZE
    y, x = np.indices((h, w))
    grad = ((x * 7 + y * 3) % 11 - 5).astype(np.int16)
    base = np.empty((h, w, 3), dtype=np.uint8)
    for channel, offset in enumerate((45, 51, 58)):
        base[..., channel] = np.clip(offset + grad, 0, 255).astype(np.uint8)
    base[135:190, 225:315] = (174, 176, 180)
    return base


def frame_for(name: str, blobs: tuple, state: str) -> tuple[np.ndarray, list[dict]]:
    if state not in STATES:
        raise ValueError("unknown fixture activation state")
    image = background()
    if state == "off":
        return image, []
    # A global exposure shift can happen without any source activating.
    image = np.clip(image.astype(np.int16) - 4, 0, 255).astype(np.uint8)
    activated = {
        "control": set(),
        "a_only": {"a"},
        "b_only": {"b"},
        "both": {"a", "b"},
    }[state]
    annotations: list[dict] = []
    for index, (source, kind, cx, cy, radius, strength) in enumerate(blobs):
        if source not in activated:
            continue
        mask = np.zeros(SIZE, np.uint8)
        cv2.circle(mask, (cx, cy), radius, 255, -1)
        active = mask.astype(bool)
        tint = (strength, min(255, strength + 8), min(255, strength + 13))
        image[active] = np.maximum(image[active], np.asarray(tint, dtype=np.uint8))
        annotations.append({
            "region_id": f"{name}_{index}",
            "source_id": source,
            "optical_role": kind,
            "center_xy": [cx, cy],
            "radius_px": radius,
            "note": "synthetic oracle label, not a real fixture identity",
        })
    if name == "hot_pixel_only" and state == "control":
        image[37, 289] = (255, 255, 255)
    return image, annotations


def _verify_outside_repository(directory: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    target = directory.resolve()
    if target == root or root in target.parents:
        raise ValueError("generated datasets belong outside the source repository")
    if directory.exists():
        raise FileExistsError("refuse to overwrite an existing dataset directory")


def build_dataset(directory: Path, source_commit: str) -> dict:
    """Generate exact reproducible local images; never guess real labels."""
    if not re.fullmatch(r"[a-f0-9]{40}", source_commit):
        raise ValueError("source_commit must be exact 40-character Git SHA")
    require_opencv()
    directory = Path(directory)
    _verify_outside_repository(directory)
    directory.mkdir(parents=True, mode=0o700)
    images = directory / "images"
    images.mkdir(mode=0o700)
    scenes = []
    for name, blobs in SCENES:
        frames = []
        for state in STATES:
            array, regions = frame_for(name, blobs, state)
            file_name = f"{name}__{state}.png"
            file_path = images / file_name
            if not cv2.imwrite(str(file_path), array):
                raise RuntimeError(f"unable to write {file_path}")
            frames.append({
                "state": state,
                "file": f"images/{file_name}",
                "sha256": hashlib.sha256(file_path.read_bytes()).hexdigest(),
                "active_source_ids": sorted({r["source_id"] for r in regions}),
                "optical_region_labels": regions,
            })
        scenes.append({
            "scene_id": name,
            "physical_source_ids_oracle": sorted({b[0] for b in blobs}),
            "source_count_oracle": len({b[0] for b in blobs}),
            "frames": frames,
        })
    labels = {
        "schema": "jolight.synthetic-optical-provenance-v1",
        "source_commit": source_commit,
        "synthetic": True,
        "calcam_or_real_device": False,
        "camera_metadata_verified": False,
        "fixture_knowledge_eligible": False,
        "purpose": "offline diagnostics and component benchmark, never training truth for physical fixtures",
        "image_width": SIZE[1], "image_height": SIZE[0],
        "scenes": scenes,
    }
    (directory / "labels.json").write_text(canonical_json(labels), encoding="utf-8")
    return labels


def _regions(off: np.ndarray, on: np.ndarray) -> tuple:
    detector = FixtureLocator()
    for _ in range(3):
        detector.add_off(off)
        detector.add_on(on)
    return detector.response_regions()


def _matches(found: tuple, truth: list[dict], width: int, height: int) -> tuple[int, int, int]:
    """Greedy spatial matching is only an offline metric; no source attribution."""
    distances = []
    for i, predicted in enumerate(found):
        for j, expected in enumerate(truth):
            cx, cy = expected["center_xy"]
            dx = predicted.centroid_x - cx / (width - 1)
            dy = predicted.centroid_y - cy / (height - 1)
            distance = (dx * dx + dy * dy) ** 0.5
            if distance <= 0.055:
                distances.append((distance, i, j))
    used_found, used_truth = set(), set()
    for _, i, j in sorted(distances):
        if i not in used_found and j not in used_truth:
            used_found.add(i)
            used_truth.add(j)
    return len(used_found), len(found) - len(used_found), len(truth) - len(used_truth)


def candidate_probe_associations(both_regions: tuple, a_regions: tuple,
                                 b_regions: tuple, max_distance: float = .055) -> list[dict]:
    """Classify *optical* co-response against two separate offline probe frames.

    This uses only measured region centroids, NEVER synthetic oracle source
    labels. Multiple probes matching one visual component are ambiguous,
    not evidence for the identity of a physical fixture.
    """
    def near(region, candidates):
        return any(((region.centroid_x - candidate.centroid_x) ** 2
                    + (region.centroid_y - candidate.centroid_y) ** 2) ** .5
                   <= max_distance for candidate in candidates)

    rows = []
    for region in both_regions:
        a_match = near(region, a_regions)
        b_match = near(region, b_regions)
        if a_match and b_match:
            decision = "ambiguous_overlap"
        elif a_match:
            decision = "responds_to_probe_a"
        elif b_match:
            decision = "responds_to_probe_b"
        else:
            decision = "unattributed"
        rows.append({
            "centroid_xy": [region.centroid_x, region.centroid_y],
            "candidate_relation": decision,
            "real_fixture_identity_verified": False,
        })
    return rows


def _bounded_file(path: Path, maximum: int) -> bytes:
    # Reject symlinks and special files before reading bounded local input.
    if path.is_symlink():
        raise ValueError("synthetic archive symlink refused")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
            raise ValueError("synthetic archive file exceeds bound or is not regular")
        raw = stream.read(maximum + 1)
        if len(raw) > maximum or len(raw) != info.st_size:
            raise ValueError("synthetic archive changed during read")
        return raw


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate synthetic label key")
    return obj


def load_verified_frames(directory: Path) -> tuple[dict, list[tuple[dict, dict]]]:
    """Both benchmark modes verify exact generator pixels and oracle labels.

    Hashes alone cannot establish synthetic provenance: a relabeled photograph
    or modified oracle with a recomputed hash must never be scored as this data.
    """
    require_opencv()
    root = Path(directory).resolve(strict=True)
    if not root.is_dir() or (root / "images").is_symlink():
        raise ValueError("unsafe synthetic archive directory")
    labels = json.loads(_bounded_file(root / "labels.json", 128 * 1024), object_pairs_hook=_unique)
    if (type(labels) is not dict or labels.get("schema") != "jolight.synthetic-optical-provenance-v1"
            or labels.get("synthetic") is not True or labels.get("fixture_knowledge_eligible") is not False
            or labels.get("camera_metadata_verified") is not False or labels.get("calcam_or_real_device") is not False):
        raise ValueError("refuse non-synthetic / fixture-knowledge-eligible data")
    commit = labels.get("source_commit")
    if type(commit) is not str or re.fullmatch(r"[a-f0-9]{40}", commit) is None:
        raise ValueError("invalid dataset source-commit identity")
    if (labels.get("image_width") != SIZE[1] or labels.get("image_height") != SIZE[0]
            or type(labels.get("scenes")) is not list or len(labels["scenes"]) != len(SCENES)):
        raise ValueError("unexpected synthetic dataset geometry or scene count")
    result = []
    for (name, blobs), scene in zip(SCENES, labels["scenes"]):
        source_ids = sorted({b[0] for b in blobs})
        if (type(scene) is not dict or scene.get("scene_id") != name
                or scene.get("physical_source_ids_oracle") != source_ids
                or type(scene.get("source_count_oracle")) is not int or scene["source_count_oracle"] != len(source_ids)
                or type(scene.get("frames")) is not list or len(scene["frames"]) != len(STATES)):
            raise ValueError("unexpected or duplicate synthetic scene")
        frames = {}
        for state, record in zip(STATES, scene["frames"]):
            canonical = f"images/{name}__{state}.png"
            if type(record) is not dict or record.get("state") != state or record.get("file") != canonical:
                raise ValueError("dataset image path escapes canonical sequence or has wrong state")
            path = root / canonical
            if root not in path.resolve().parents:
                raise ValueError("dataset image path escapes its archive root")
            raw = _bounded_file(path, 512 * 1024)
            if hashlib.sha256(raw).hexdigest() != record.get("sha256"):
                raise ValueError("image checksum mismatch: missing or tampered")
            # Bound image geometry before handing bytes to the decoder.
            if (len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR"
                    or struct.unpack(">II", raw[16:24]) != (SIZE[1], SIZE[0])):
                raise ValueError("invalid synthetic PNG geometry")
            pixels = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
            expected, regions = frame_for(name, blobs, state)
            if (pixels is None or pixels.shape != (*SIZE, 3) or not np.array_equal(expected, pixels)
                    or canonical_json(record.get("optical_region_labels")) != canonical_json(regions)
                    or record.get("active_source_ids") != sorted({x["source_id"] for x in regions})):
                raise ValueError("pixels or oracle labels differ from the synthetic generator")
            frames[state] = (pixels, record)
        result.append((scene, frames))
    return labels, result


def benchmark_dataset(directory: Path) -> dict:
    """Check known provenance against existing OpenCV regions, never confirm fixtures."""
    require_opencv()
    labels, scenes = load_verified_frames(directory)
    rows = []
    totals = {"true_positive_regions": 0, "false_positive_regions": 0,
              "missed_regions": 0, "false_positives_in_control": 0,
              "naive_simultaneous_count_mismatches": 0,
              "independent_probe_count_mismatches": 0,
              "ambiguous_simultaneous_regions": 0}
    for scene, frames in scenes:
        off = frames["off"][0]
        results = {}
        observed_regions = {}
        for state in ("control", "a_only", "b_only", "both"):
            image, annotated = frames[state]
            regions = _regions(off, image)
            observed_regions[state] = regions
            tp, fp, fn = _matches(regions, annotated["optical_region_labels"], SIZE[1], SIZE[0])
            totals["true_positive_regions"] += tp
            totals["false_positive_regions"] += fp
            totals["missed_regions"] += fn
            if state == "control":
                totals["false_positives_in_control"] += fp
            results[state] = {
                "regions_found": len(regions),
                "labeled_regions": len(annotated["optical_region_labels"]),
                "matched": tp, "false_positive": fp, "missed": fn,
            }
        oracle_count = scene["source_count_oracle"]
        naive_count = results["both"]["regions_found"]
        if naive_count != oracle_count:
            totals["naive_simultaneous_count_mismatches"] += 1
        # Independently tagged synthetic phases provide *oracle causal
        # interventions*. They cannot identify real devices from unverified DMX.
        activation_response_count = sum(results[k]["regions_found"] > 0 for k in ("a_only", "b_only"))
        if activation_response_count != oracle_count:
            totals["independent_probe_count_mismatches"] += 1
        associations = candidate_probe_associations(
            observed_regions["both"], observed_regions["a_only"],
            observed_regions["b_only"])
        totals["ambiguous_simultaneous_regions"] += sum(
            a["candidate_relation"] == "ambiguous_overlap" for a in associations)
        rows.append({
            "scene": scene["scene_id"],
            "oracle_source_count": oracle_count,
            "naive_simultaneous_regions": naive_count,
            "synthetic_independent_probe_responses": activation_response_count,
            "candidate_region_associations": associations,
            "states": results,
        })
    report = {
        "schema": "jolight.synthetic-region-benchmark-v1",
        "source_commit": labels["source_commit"],
        "synthetic_only": True,
        "physical_fixture_attribution_verified": False,
        "fixture_knowledge_eligible": False,
        "note": ("Independent labeled probes are synthetic oracle interventions, "
                 "not a real-device classifier. Association reflects co-response "
                 "to simulated probes, not direct-vs-reflection identification."),
        "totals": totals,
        "scenes": rows,
    }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    args = parser.parse_args()
    data = build_dataset(args.output, args.source_commit)
    result = benchmark_dataset(args.output)
    with (args.output / "benchmark.json").open("x", encoding="utf-8") as report_file:
        report_file.write(canonical_json(result))
    print(canonical_json({
        "dataset_id": "synthetic-optical-causal-v1",
        "generated_images": sum(len(s["frames"]) for s in data["scenes"]),
        "scene_count": len(data["scenes"]),
        "totals": result["totals"],
        "warning": "SYNTHETIC ONLY; NO REAL FIXTURE IDENTIFICATION",
    }))


if __name__ == "__main__":
    main()
