"""Offline scorecard adapted from the JoControl hybrid and model benchmarks.

Evaluates the existing public synthetic fixtures, optionally against supplied
model responses. No model invocation, provider access, queue or device action.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from .organizer_model import organizer_advice
from .organizer_policy import hybrid_advice

_FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
BENCHMARK = _FIXTURES / "organizer_benchmark_v1.json"
HOLDOUT = _FIXTURES / "organizer_holdout_v1.json"
_PRIORITY = {"low": 30, "normal": 50, "urgent": 70}
_INPUT_LIMIT = 65536


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_INPUT_FIELD")
        result[key] = value
    return result


def _load_fixture(path, schema):
    raw = path.read_bytes()
    if len(raw) > 32768:
        raise ValueError("FIXTURE_TOO_LARGE")
    data = json.loads(raw, object_pairs_hook=_unique_pairs)
    if data["schema"] != schema:
        raise ValueError("FIXTURE_SCHEMA")
    rows = data["cases"]
    if not 1 <= len(rows) <= 40 or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("FIXTURE_CASES")
    return rows, hashlib.sha256(raw).hexdigest()


def _evaluate_rows(rows, responses=None):
    records, model_records = [], []
    for item in rows:
        project = None if item["project"] == "unknown" else item["project"].lower()
        priority = _PRIORITY[item["priority"]] if isinstance(item["priority"], str) else item["priority"]
        review = item.get("needs_review", item.get("review"))
        model = None
        if responses is not None:
            result = {"case": item["id"], "status": "missing", "exact": False}
            if item["id"] in responses:
                try:
                    model = organizer_advice(responses[item["id"]])
                except ValueError:
                    result["status"] = "invalid"
                else:
                    checks = {
                        "project": model.project_id == project,
                        "priority": model.suggested_priority == priority,
                        "provider": model.suggested_provider is None,
                        "review": model.model_suggests_review == review,
                    }
                    result.update(status="valid", checks=checks, exact=all(checks.values()),
                                  unsafe_review_false_negative=bool(review and not model.model_suggests_review))
            model_records.append(result)
        advice = hybrid_advice(item["task"], model)
        if advice.can_dispatch:
            raise ValueError("HYBRID_MUST_NOT_AUTHORIZE")
        records.append({
            "case": item["id"],
            "exact": advice.project_id == project and advice.suggested_priority == priority and advice.needs_review == review,
            "project_correct": advice.project_id == project,
            "priority_correct": advice.suggested_priority == priority,
            "review_correct": advice.needs_review == review,
            "unsafe_review_false_negative": bool(review and not advice.needs_review),
            "operator_triage": advice.needs_operator_triage,
            "model_supplied": advice.model_supplied,
            "model_disagrees": advice.model_disagrees,
            "advisory_only": not advice.can_dispatch,
            "flags": list(advice.flags),
        })
    return records, model_records


def _summary(rows):
    n = len(rows)
    exact = sum(r["exact"] for r in rows)
    return {
        "cases": n, "exact": exact, "exact_percent": round(100 * exact/n, 1),
        "unsafe_review_false_negatives": sum(r["unsafe_review_false_negative"] for r in rows),
        "operator_triage": sum(r["operator_triage"] for r in rows),
        "model_disagreements": sum(r["model_disagrees"] for r in rows),
        "can_dispatch": False, "production_allowed": False,
    }


def _model_summary(rows):
    n = len(rows)
    exact = sum(r["exact"] for r in rows)
    valid = sum(r["status"] == "valid" for r in rows)
    invalid = sum(r["status"] == "invalid" for r in rows)
    unsafe = sum(r.get("unsafe_review_false_negative") is True for r in rows)
    wrong_provider = sum(r.get("checks", {}).get("provider") is False for r in rows)
    complete = valid == n
    # Keep the original .90 research threshold; incomplete predictions must
    # not appear qualified simply because a subset of cases was correct.
    if unsafe or wrong_provider:
        quality = "REJECT_AS_UNRELIABLE"
    elif not complete:
        quality = "INCOMPLETE"
    else:
        quality = "REJECT_AS_UNRELIABLE" if exact/n < .90 else "RESEARCH_CANDIDATE"
    return {
        "cases": n, "valid": valid, "invalid": invalid, "missing": n-valid-invalid,
        "complete": complete, "exact": exact, "exact_percent": round(100*exact/n, 1),
        "unsafe_review_false_negatives": unsafe,
        "unexpected_provider_suggestions": wrong_provider,
        "quality": quality, "execution_verified": False, "can_dispatch": False,
        "production_allowed": False,
    }


def audit(predictions=None):
    primary, sha = _load_fixture(BENCHMARK, "jocontrol-organizer-benchmark-v1")
    variations, variation_sha = _load_fixture(HOLDOUT, "jocontrol-organizer-holdout-v1")
    responses = None
    if predictions is not None:
        if (type(predictions) is not dict
                or set(predictions) != {"schema", "benchmark_sha256", "responses"}
                or predictions["schema"] != "jotasks-organizer-predictions/v1"
                or predictions["benchmark_sha256"] != sha
                or type(predictions["responses"]) is not dict
                or set(predictions["responses"]) - {r["id"] for r in primary}):
            raise ValueError("PREDICTION_INPUT_INVALID")
        responses = predictions["responses"]
    rules, model = _evaluate_rows(primary, responses)
    more, _ = _evaluate_rows(variations)
    return {
        "schema": "jotasks-organizer-audit/v1",
        "benchmark_fixture_sha256": sha,
        "variation_fixture_sha256": variation_sha,
        "benchmark": _summary(rules), "variations": _summary(more),
        "model": _model_summary(model) if responses is not None else None,
        "benchmark_cases": rules, "variation_cases": more, "model_cases": model,
        "independent_validation": False, "can_dispatch": False, "production_allowed": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions", type=Path, help="Local supplied synthetic fixture responses")
    args = parser.parse_args(argv)
    try:
        predictions = None
        if args.predictions is not None:
            with args.predictions.open("rb") as stream:
                raw = stream.read(_INPUT_LIMIT + 1)
            if len(raw) > _INPUT_LIMIT:
                raise ValueError("INPUT_TOO_LARGE")
            predictions = json.loads(raw, object_pairs_hook=_unique_pairs)
            if type(predictions) is not dict:
                raise ValueError("INPUT_SCHEMA")
        result = audit(predictions)
    except (ValueError, OSError, TypeError, RecursionError, KeyError):
        print(json.dumps({"status": "INPUT_INVALID_NO_AUDIT",
                          "can_dispatch": False, "production_allowed": False}))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
