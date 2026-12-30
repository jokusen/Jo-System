# SPDX-License-Identifier: EUPL-1.2
"""Deterministic, read-only stress audit for synthetic VisionLab fixture regions.

Input must be a verified synthetic optical dataset from the generator. Never
interpret its source IDs as physical fixtures or its scores as field accuracy.
No device, network, model, firmware, or DMX operations are performed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

try:
    import cv2
except ImportError:
    cv2 = None
import numpy as np

from JoLight.optical import synthetic_optical_sources as synth
from JoLight.optical_regions import OpticalRegionLocator as FixtureLocator


CASES = (
    "clean", "sensor_noise_3", "sensor_noise_8", "sensor_noise_16",
    "dim35", "dim35_noise5", "gradient_12", "jitter_1px",
)
CONTROL_STATES = ("control", "a_only", "b_only", "both")


def _require_opencv() -> None:
    if cv2 is None or synth.cv2 is None:
        raise RuntimeError("OpenCV is required for this offline-only benchmark")


def perturb(frame: np.ndarray, case: str, scene: str, state: str,
            *, replicate: int=0) -> np.ndarray:
    """Apply one of several independent, reproducible synthetic disturbances.

    Replicate zero reuses the original seed byte-for-byte.
    Further replicates have a separate versioned SHA256 seed namespace.
    """
    _require_opencv()
    if case not in CASES or state not in synth.STATES:
        raise ValueError("unknown synthetic stress case or frame state")
    if (not isinstance(replicate, int) or isinstance(replicate, bool)
            or not 0 <= replicate <= 15):
        raise ValueError("replicate must be an integer from 0 to 15")
    if (not isinstance(frame, np.ndarray)
            or frame.dtype != np.uint8 or frame.shape != (*synth.SIZE, 3)):
        raise ValueError("expected synthetic uint8 BGR frame")
    out = frame.astype(np.float32)
    seed_identity = (
        f"jolight-optical-stress-v1|{case}|{scene}|{state}" if replicate==0
        else f"jolight-optical-stress-independent-v2|{replicate}|{case}|{scene}|{state}"
    )
    seed = int.from_bytes(hashlib.sha256(seed_identity.encode("utf-8")).digest()[:4], "big")
    rng = np.random.default_rng(seed)
    if case.startswith("dim35"):
        out *= .35
    sigma = {
        "sensor_noise_3": 3, "sensor_noise_8": 8,
        "sensor_noise_16": 16, "dim35_noise5": 5,
    }.get(case, 0)
    if sigma:
        out += rng.normal(0, sigma, size=out.shape)
    if case == "gradient_12" and state != "off":
        yy, xx = np.indices(synth.SIZE)
        out += ((xx / synth.SIZE[1] - .5) * 12
                + (yy / synth.SIZE[0] - .5) * 8)[..., None]
    out = np.clip(np.rint(out), 0, 255).astype(np.uint8)
    if case == "jitter_1px" and state != "off":
        out = cv2.warpAffine(
            out, np.float32([[1, 0, 1], [0, 1, 0]]),
            (synth.SIZE[1], synth.SIZE[0]),
            flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101,
        )
    return out


def load_synthetic_frames(dataset: Path) -> tuple[dict, list[tuple[dict, dict]]]:
    """Hash-check all images and fail closed on non-synthetic/untrusted labels."""
    _require_opencv()
    return synth.load_verified_frames(dataset)


def _regions_for_mode(off: np.ndarray, on: np.ndarray, verify_noise: bool):
    """Reuse the existing diagnostic only; no production/UI/DMX effects."""
    if not verify_noise:
        return synth._regions(off,on)
    detector=FixtureLocator()
    for _ in range(3):
        detector.add_off(off)
        detector.add_on(on)
    return detector.response_regions(verify_noise=True)


def evaluate_dataset(dataset: Path, cases: tuple[str, ...] = CASES, *,
                     replicate: int=0, verify_noise: bool=False) -> dict:
    """Score baseline or optional noise corroboration on synthetic images only."""
    labels, scenes = load_synthetic_frames(dataset)
    if not cases or any(c not in CASES for c in cases) or len(set(cases)) != len(cases):
        raise ValueError("invalid or duplicate requested stress cases")
    if not isinstance(verify_noise,bool):
        raise ValueError("verify_noise must be boolean")
    if not isinstance(replicate,int) or isinstance(replicate,bool) or not 0<=replicate<=15:
        raise ValueError("replicate must be in range 0..15")
    scenario_results = []
    for case in cases:
        totals = {
            "matched_regions": 0, "false_regions": 0,
            "missed_regions": 0, "control_false_regions": 0,
            "naive_source_count_mismatches": 0,
            "ambiguous_simultaneous_regions": 0,
        }
        details = []
        for scene, states in scenes:
            off = perturb(states["off"][0], case, scene["scene_id"], "off",
                          replicate=replicate)
            found_by_state = {}
            results = {}
            for state in CONTROL_STATES:
                frame, evidence = states[state]
                distorted = perturb(frame, case, scene["scene_id"], state,
                                    replicate=replicate)
                found = _regions_for_mode(off, distorted, verify_noise)
                found_by_state[state] = found
                tp, fp, fn = synth._matches(
                    found, evidence["optical_region_labels"],
                    synth.SIZE[1], synth.SIZE[0],
                )
                totals["matched_regions"] += tp
                totals["false_regions"] += fp
                totals["missed_regions"] += fn
                if state == "control":
                    totals["control_false_regions"] += fp
                results[state] = {
                    "observed_region_count": len(found),
                    "matched": tp, "false_regions": fp, "missed": fn,
                }
            associations = synth.candidate_probe_associations(
                found_by_state["both"], found_by_state["a_only"],
                found_by_state["b_only"],
            )
            ambiguous = sum(
                a["candidate_relation"] == "ambiguous_overlap"
                for a in associations
            )
            totals["ambiguous_simultaneous_regions"] += ambiguous
            if (results["both"]["observed_region_count"]
                    != scene["source_count_oracle"]):
                totals["naive_source_count_mismatches"] += 1
            details.append({
                "scene": scene["scene_id"],
                "synthetic_oracle_source_count": scene["source_count_oracle"],
                "states": results,
                "candidate_probe_relations": [
                    a["candidate_relation"] for a in associations
                ],
                "physical_identity_verified": False,
            })
        # This marker is intentionally not a pass/fail gate for real fixtures.
        risk_flags = []
        if totals["false_regions"]:
            risk_flags.append("false_optical_regions")
        if totals["control_false_regions"]:
            risk_flags.append("false_regions_in_no_source_control")
        if totals["missed_regions"]:
            risk_flags.append("missed_optical_regions")
        if totals["naive_source_count_mismatches"]:
            risk_flags.append("region_count_is_not_fixture_count")
        scenario_results.append({
            "case": case, "totals": totals,
            "diagnostic_risk_flags": risk_flags,
            "scenes": details,
        })
    return {
        "schema": "jolight.synthetic-optical-stress-benchmark/v1",
        "benchmark_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "dataset_source_commit": labels["source_commit"],
        "replicate": replicate,
        "noise_verification_enabled": verify_noise,
        "synthetic_only": True,
        "actual_calcam_recording": False,
        "camera_metadata_verified": False,
        "physical_fixture_identity_verified": False,
        "fixture_knowledge_eligible": False,
        "hardware_action": "NONE",
        "scene_count": len(scenes),
        "stress_cases": scenario_results,
    }


def evaluate_replicates(dataset: Path, count: int=5,
                        cases: tuple[str, ...]=CASES) -> dict:
    """Paired baseline/candidate evaluation on multiple independent noise draws.

    The baseline and candidate consume the same disturbed images in each
    replicate. Report failures and regressions; never promote optical regions.
    """
    if not isinstance(count,int) or isinstance(count,bool) or not 2<=count<=8:
        raise ValueError("replicate count must be between 2 and 8")
    paired=[]
    for replica in range(count):
        base=evaluate_dataset(dataset,cases,replicate=replica,verify_noise=False)
        verified=evaluate_dataset(dataset,cases,replicate=replica,verify_noise=True)
        samples=[]
        for b,c in zip(base["stress_cases"],verified["stress_cases"]):
            assert b["case"]==c["case"]
            base_counts=b["totals"]
            candidate=c["totals"]
            samples.append({
                "case":b["case"],
                "baseline":base_counts,
                "noise_verified":candidate,
                "regressions":{
                    "new_misses":max(0,candidate["missed_regions"]-base_counts["missed_regions"]),
                    "new_false_regions":max(0,candidate["false_regions"]-base_counts["false_regions"]),
                    "new_false_controls":max(0,candidate["control_false_regions"]-base_counts["control_false_regions"]),
                },
            })
        paired.append({"replicate":replica,"cases":samples})
    aggregates={}
    for method in ("baseline","noise_verified"):
        totals={"matched_regions":0,"missed_regions":0,"false_regions":0,
                "control_false_regions":0}
        for rep in paired:
            for row in rep["cases"]:
                for key in totals:
                    totals[key]+=row[method][key]
        aggregates[method]=totals
    summary={
        "schema":"jolight.synthetic-optical-multiseed-comparison/v1",
        "dataset_source_commit":base["dataset_source_commit"],
        "benchmark_source_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "replicates":count,
        "development_replicates":[0,1],
        "independent_extra_replicates":list(range(2,count)),
        "synthetic_only":True,
        "real_camera_data":False,
        "physical_fixture_identity_verified":False,
        "fixture_knowledge_eligible":False,
        "hardware_action":"NONE",
        "aggregates":aggregates,
        "paired":paired,
        "no_aggregate_recall_regression":(
            aggregates["noise_verified"]["missed_regions"]
            <= aggregates["baseline"]["missed_regions"]),
        "no_per_case_recall_regression":all(
            not row["regressions"]["new_misses"]
            for rep in paired for row in rep["cases"]),
        "note":"Synthetic repeated noise draws are not calibrated real-camera accuracy",
    }
    return summary


def write_report(report: dict, output_directory: Path, dataset: Path) -> Path:
    output_directory = Path(output_directory)
    repo = Path(__file__).resolve().parents[2]
    destination = output_directory.resolve()
    source = Path(dataset).resolve()
    if (output_directory.exists()
            or destination == repo or repo in destination.parents
            or destination == source or source in destination.parents):
        raise ValueError("report output must be a new private directory outside the repository and dataset")
    output_directory.mkdir(mode=0o700, parents=True)
    report_path = output_directory / "stress_report.json"
    report_path.write_text(synth.canonical_json(report), encoding="utf-8")
    return report_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replicates", type=int, default=1,
                        help="1=original baseline; 2-8=paired multiseed comparison")
    args = parser.parse_args()
    report = (evaluate_dataset(args.dataset) if args.replicates==1
              else evaluate_replicates(args.dataset,count=args.replicates))
    saved = write_report(report, args.output, args.dataset)
    print(synth.canonical_json({
        "report":str(saved),
        "synthetic_only":True,
        "replicates":args.replicates,
        "summary":(report["aggregates"] if args.replicates>1
                   else [{"case":row["case"],"totals":row["totals"]}
                         for row in report["stress_cases"]]),
    }))


if __name__ == "__main__":
    main()
