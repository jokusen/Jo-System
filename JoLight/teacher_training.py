"""Offline port of JoLight's train_teacher.py coordinate grid search.

Candidates remain in memory. The output is a comparison, not active configuration.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
from statistics import fmean

from .brain import _load_teacher_tuning
from .simulator import SCENARIOS, example_setup, run_simulation, validate_teacher_tuning

# Original Dinner/Rock/Party grids, in their original search order.
GRIDS = {
    "Dinner": {"activity_scale": (.90, 1., 1.10), "accent_seconds": (.02, .04, .06),
               "strobe_scale": (1.,)},
    "Rock": {"activity_scale": (.90, 1., 1.10), "accent_seconds": (.045, .060, .075),
             "strobe_scale": (.80, 1.)},
    "Party": {"activity_scale": (.90, 1., 1.10), "accent_seconds": (.055, .070, .085),
              "strobe_scale": (.80, 1.)},
}


def _evaluate(mode, tuning):
    return run_simulation(*example_setup(), fps=30.,
                          scenarios=[s for s in SCENARIOS if s.mode == mode],
                          tuning=tuning)["results"]


def _metrics(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("nonempty scenario comparison required")
    result = {}
    for row in rows:
        name = row["scenario"]["name"]
        score = row["teacher_score"]
        checks = row["checks"]
        if (not isinstance(name, str) or not name or name in result
                or type(score) not in (int, float) or not math.isfinite(score)
                or not 0 <= score <= 100 or not isinstance(checks, list) or not checks):
            raise ValueError("invalid scenario comparison")
        flags = {}
        for check in checks:
            key, ok = check["name"], check["ok"]
            if not isinstance(key, str) or not key or key in flags or type(ok) is not bool:
                raise ValueError("invalid scenario check")
            flags[key] = ok
        result[name] = (float(score), flags)
    return result


def _compare(reference, trial):
    if reference.keys() != trial.keys() or any(
        reference[name][1].keys() != trial[name][1].keys() for name in reference
    ):
        raise ValueError("scenario/check identities changed during comparison")
    return all(not passed or trial[name][1][check] for name, (_, flags) in reference.items()
               for check, passed in flags.items())


def _average(metrics):
    return fmean(score for score, _ in metrics.values())


def train_teacher(*, initial=None, evaluate=None):
    """Run the original 23 grid trials; keep the incumbent on equal scores.

    The default evaluator renders the existing virtual scenarios, never DMX
    or audio hardware. The injectable evaluator is useful for testing selection.
    """
    evaluate = _evaluate if evaluate is None else evaluate
    tuning = validate_teacher_tuning(_load_teacher_tuning(None) if initial is None else initial)
    baseline = {mode: _metrics(evaluate(mode, deepcopy(tuning))) for mode in GRIDS}
    final = {}
    history = []
    for mode, fields in GRIDS.items():
        current = _metrics(evaluate(mode, deepcopy(tuning)))
        if not _compare(baseline[mode], current) or _average(current) < _average(baseline[mode]):
            raise ValueError("previous mode tuning regressed; no candidate report")
        for field, candidates in fields.items():
            for value in candidates:
                trial = deepcopy(tuning)
                trial[mode][field] = value
                result = _metrics(evaluate(mode, deepcopy(trial)))
                score = _average(result)
                preserves_checks = _compare(current, result)
                accepted = preserves_checks and score > _average(current)
                history.append({"mode": mode, "field": field, "value": value,
                                "score": score, "preserves_checks": preserves_checks,
                                "accepted": accepted})
                if accepted:
                    tuning, current = trial, result
        final[mode] = current
    # Re-evaluate the exact combined tuning, rather than extrapolating from
    # intermediate trials. An unexpected cross-mode regression is not accepted.
    for mode in GRIDS:
        result = _metrics(evaluate(mode, deepcopy(tuning)))
        if not _compare(final[mode], result) or _average(result) < _average(final[mode]):
            raise ValueError("combined tuning regressed; no candidate report")
        final[mode] = result
    return {"version": "offline-teacher-training-v1",
            "tuning": tuning,
            "baseline_average": fmean(score for rows in baseline.values() for score, _ in rows.values()),
            "teacher_average": fmean(score for rows in final.values() for score, _ in rows.values()),
            "overall_ok": all(ok for rows in final.values() for _, flags in rows.values() for ok in flags.values()),
            "baseline": baseline, "final": final, "history": history}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path,
                        help="New comparison JSON; never an existing configuration file")
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error("output already exists")
    report = train_teacher()
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2, allow_nan=False)
    print(f"Virtual baseline {report['baseline_average']:.1f}, candidate {report['teacher_average']:.1f}")
    return 0 if report["overall_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
