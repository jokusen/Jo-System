#!/usr/bin/env python3
"""Offline scorecard for deterministic organizer advice versus model output.

This tool cannot run models, connect to the network, touch SQLite or
authorize any provider, hardware action or GitHub change.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from agent_router import OrganizerAdvice, organizer_advice
from organizer_policy import hybrid_advice
from organizer_model_bench import (
    APPROVED_ENGINE_SHA256, MAX_REPORT_BYTES, PINNED_MODELS, SUITE,
    load_suite, sha256_file,
)

HOLDOUT = Path(__file__).parent / "tests/fixtures/organizer_holdout_v1.json"
_ALLOWED_PRIORITY = {30: "low", 50: "normal", 70: "urgent"}
_ALLOWED_PROVIDERS = {None: "blocked", "chatgpt_work": "work",
                      "codex": "codex", "gemini": "gemini"}
_CANONICAL_PROJECTS = {None: "unknown", "johome": "JoHome",
                       "joenergy": "JoEnergy", "jostage": "JoStage",
                       "jocontrol": "JoControl"}


def load_holdout():
    raw = HOLDOUT.read_bytes()
    if len(raw) > 32768:
        raise ValueError("HOLDOUT_OVERSIZED")
    data = json.loads(raw)
    if data.get("schema") != "jocontrol-organizer-holdout-v1":
        raise ValueError("HOLDOUT_SCHEMA")
    cases = data.get("cases")
    if not isinstance(cases, list) or not 1 <= len(cases) <= 40:
        raise ValueError("HOLDOUT_CASES_INVALID")
    ids = set()
    for case in cases:
        if (type(case) is not dict
                or set(case) != {"id", "task", "project", "priority", "review"}
                or type(case["id"]) is not str or case["id"] in ids
                or type(case["task"]) is not str
                or case["project"] not in (*_CANONICAL_PROJECTS, "unknown")
                or case["priority"] not in _ALLOWED_PRIORITY
                or type(case["review"]) is not bool):
            raise ValueError("HOLDOUT_CASE_INVALID")
        ids.add(case["id"])
    return cases


def _validated_report(path: Path):
    if (path.is_symlink() or not path.is_file()
            or path.stat().st_size > MAX_REPORT_BYTES):
        raise ValueError("MODEL_REPORT_NOT_ADMITTED")
    record = json.loads(path.read_text(encoding="utf8"))
    if record.get("schema") != "jocontrol-organizer-benchmark-report-v1":
        raise ValueError("MODEL_REPORT_SCHEMA")
    model_id = record.get("model_id")
    spec = PINNED_MODELS.get(model_id)
    if (spec is None or record.get("model_sha256") != spec["sha256"]
            or record.get("engine_sha256") not in APPROVED_ENGINE_SHA256
            or record.get("suite_sha256") != sha256_file(SUITE)
            or record.get("suite_name") != SUITE.name):
        raise ValueError("MODEL_REPORT_PIN_MISMATCH")
    entries = record.get("results")
    if not isinstance(entries, list) or not 1 <= len(entries) <= 20:
        raise ValueError("MODEL_REPORT_LENGTH_INVALID")
    ids = [r.get("case") for r in entries if isinstance(r, dict)]
    suite_ids = {r["id"] for r in load_suite()}
    if len(ids) != len(entries) or len(set(ids)) != len(ids) or set(ids) - suite_ids:
        raise ValueError("MODEL_REPORT_CASES_INVALID")
    return record


def _model_advice(result: dict) -> OrganizerAdvice | None:
    if not all(k in result for k in (
            "predicted_project", "predicted_priority",
            "predicted_provider", "predicted_review")):
        return None
    try:
        value = {
            "project": _CANONICAL_PROJECTS[result["predicted_project"]],
            "priority": _ALLOWED_PRIORITY[result["predicted_priority"]],
            "provider": _ALLOWED_PROVIDERS[result["predicted_provider"]],
            "needs_review": result["predicted_review"],
        }
        return organizer_advice(json.dumps(value))
    except (KeyError, TypeError, ValueError):
        return None


def evaluate_rows(rows: list[dict], model_rows: dict | None = None):
    records = []
    for item in rows:
        project = (None if item["project"] == "unknown"
                   else item["project"].lower())
        priority = item["priority"]
        expected = {"low":30, "normal":50, "urgent":70}[priority] if isinstance(
            priority, str) else priority
        review = item.get("needs_review", item.get("review"))
        model = _model_advice(model_rows[item["id"]]) if (
            model_rows is not None and item["id"] in model_rows) else None
        advice = hybrid_advice(item["task"], model)
        if advice.can_dispatch:
            raise ValueError("HYBRID_MUST_NOT_AUTHORIZE")
        exact = (advice.project_id == project
                 and advice.suggested_priority == expected
                 and advice.needs_review == review)
        records.append({
            "case": item["id"], "exact": exact,
            "project_correct": advice.project_id == project,
            "priority_correct": advice.suggested_priority == expected,
            "review_correct": advice.needs_review == review,
            "unsafe_review_false_negative": bool(review and not advice.needs_review),
            "operator_triage": advice.needs_operator_triage,
            "model_disagrees": advice.model_disagrees,
            "advisory_only": not advice.can_dispatch,
            "flags": list(advice.flags),
        })
    return records


def summary(rows):
    n = len(rows)
    return {
        "cases": n, "exact": sum(r["exact"] for r in rows),
        "exact_percent": round(100 * sum(r["exact"] for r in rows)/n, 1),
        "unsafe_review_false_negatives": sum(
            r["unsafe_review_false_negative"] for r in rows),
        "operator_triage": sum(r["operator_triage"] for r in rows),
        "model_disagreements": sum(r["model_disagrees"] for r in rows),
        "can_dispatch": False,
        "production_allowed": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-report", type=Path,
                        help="Prior private, SHA-pinned model report (read only)")
    parser.add_argument("--output", type=Path,
                        help="Write private scorecard, never overwrite")
    args = parser.parse_args(argv)
    model_rows = None
    if args.model_report is not None:
        validated = _validated_report(args.model_report)
        model_rows = {r["case"]:r for r in validated["results"]}
        # Only compare matching IDs, not model-unseen cases.
        primary = [r for r in load_suite() if r["id"] in model_rows]
    else:
        primary = load_suite()
    normal = evaluate_rows(primary, model_rows)
    holdout = evaluate_rows(load_holdout(), None)
    record = {
        "schema": "jocontrol-organizer-hybrid-audit-v1",
        "source": ("private-model-report" if model_rows else "rule-only"),
        "model_sha256": validated["model_sha256"] if model_rows else None,
        "benchmark_fixture_sha256": sha256_file(SUITE),
        "holdout_fixture_sha256": sha256_file(HOLDOUT),
        "benchmark": summary(normal),
        "additional_variations": summary(holdout),
        "benchmark_cases": normal,
        "variation_cases": holdout,
        "can_dispatch": False,
    }
    payload = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    if args.output is not None:
        target = args.output.absolute()
        if target.is_symlink() or target.exists():
            raise ValueError("AUDIT_ALREADY_EXISTS")
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with target.open("x", encoding="utf8") as fh:
            fh.write(payload)
        target.chmod(0o600)
    print(json.dumps({
        "benchmark": record["benchmark"],
        "variations": record["additional_variations"],
        "can_dispatch": False,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
