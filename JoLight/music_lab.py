"""Existing Music Lab scoring, separated from audio files and DMX rendering.

Consumes explicitly supplied offline analysis summaries. No audio, network,
device access, learned overrides, or automatic training. Metrics and their
provenance are the caller's responsibility; a score is not a hardware test.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import statistics

from .teacher import TeacherLibrary

_METRICS = {"duration", "analysis_blocks", "detected_bpm", "movement_mean",
            "intensity_mean", "accent_duty_pct", "strobe_request_duty_pct",
            "look_changes_per_min", "sections", "unsafe_hits"}
_REFERENCE = {"expected_mode", "expected_bpm", "expected_sections", "use_for_training"}


def _number(value, name, maximum):
    if (type(value) not in (int, float) or not 0 <= value <= maximum
            or not math.isfinite(value)):
        raise ValueError(f"invalid {name}")
    return float(value)


def _count(value, name):
    if type(value) is not int or not 0 <= value <= 100_000_000:
        raise ValueError(f"invalid {name}")
    return value


def _reference(reference):
    if type(reference) is not dict or set(reference) != _REFERENCE:
        raise ValueError("invalid reference fields")
    mode = reference["expected_mode"]
    if mode not in ("Auto", "Dinner", "Rock", "Party", "Arbeitslicht"):
        raise ValueError("unknown expected mode")
    if type(reference["use_for_training"]) is not bool:
        raise ValueError("training flag must be boolean")
    bpm = reference["expected_bpm"]
    if bpm is not None and _number(bpm, "expected_bpm", 1000) <= 0:
        raise ValueError("expected_bpm must be positive or null")
    sections = reference["expected_sections"]
    if (type(sections) is not list or len(sections) > 256
            or any(type(s) is not str or not s.strip() or len(s) > 128 for s in sections)):
        raise ValueError("invalid expected sections")
    return mode, bpm, set(sections)


def _tempo_comparison(detected, expected):
    """Report raw and folded errors in reference BPM, preferring direct ties."""
    if expected is None or not detected:
        return {"bpm_error": None, "bpm_folded_error": None,
                "bpm_match": None, "bpm_plausible": None if expected is None else False}
    direct = abs(detected - expected)
    folded, match = min(((direct, "direct"),
                         (abs(detected * 2 - expected), "half"),
                         (abs(detected / 2 - expected), "double")),
                        key=lambda candidate: candidate[0])
    # The match describes the detected tempo relative to the reference.
    # Only an unadjusted zero error is an exact tempo match.
    plausible = folded <= 12.0
    if direct == 0:
        match = "exact"
    elif not plausible:
        match = "mismatch"
    return {"bpm_error": direct, "bpm_folded_error": folded,
            "bpm_match": match, "bpm_plausible": plausible}


def evaluate_track(metrics, reference):
    """Apply the original Music Lab checks and scoring to one complete summary."""
    mode, expected_bpm, expected_sections = _reference(reference)
    if type(metrics) is not dict or set(metrics) != _METRICS:
        raise ValueError("invalid analysis fields")
    duration = _number(metrics["duration"], "duration", 86400)
    blocks = _count(metrics["analysis_blocks"], "analysis_blocks")
    median_bpm = _number(metrics["detected_bpm"], "detected_bpm", 1000)
    movement_mean = _number(metrics["movement_mean"], "movement_mean", 1)
    intensity_mean = _number(metrics["intensity_mean"], "intensity_mean", 1)
    accent_duty = _number(metrics["accent_duty_pct"], "accent_duty_pct", 100)
    strobe_duty = _number(metrics["strobe_request_duty_pct"], "strobe_request_duty_pct", 100)
    look_changes = _number(metrics["look_changes_per_min"], "look_changes_per_min", 100_000_000)
    unsafe_hits = _count(metrics["unsafe_hits"], "unsafe_hits")
    sections = metrics["sections"]
    if (type(sections) is not dict or len(sections) > 256
            or any(type(k) is not str or not k.strip() or len(k) > 128
                   for k in sections)):
        raise ValueError("invalid section counts")
    if sum(_count(v, "section count") for v in sections.values()) != blocks:
        raise ValueError("section counts must sum to analysis blocks")
    if any(v == 0 for v in sections.values()):
        raise ValueError("observed section counts must be positive")

    prof = TeacherLibrary().profile(mode if mode != "Auto" else "Party")
    checks = []

    def ck(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    ck("Audio analysiert", duration > 1.0 and blocks > 20,
       f"{duration:.1f}s / {blocks} Analyseblöcke")
    result = {"hardware_verified": False, "input_provenance_verified": False,
              "score": None, "checks": checks, "safety_ok": None,
              "criteria_ok": False, "section_coverage": None,
              **_tempo_comparison(median_bpm, expected_bpm)}
    if not checks[0]["ok"]:
        return result

    # Original analyze_track() thresholds and score. These are semantic
    # software checks, not physical DMX or strobe qualification.
    ck("Sicherheitskanäle", unsafe_hits == 0, f"{unsafe_hits} unerlaubte Reset/Auto/Sound-Hits")
    folded = result["bpm_folded_error"]
    if expected_bpm:
        detail = f"erkannt {median_bpm:.1f}, Referenz {expected_bpm:.1f}"
        if folded is None:
            detail += ", kein Tempo erkannt"
        else:
            label = {"exact": "exakt", "direct": "direkt", "half": "Halbtempo",
                     "double": "Doppeltempo", "mismatch": "nicht plausibel"}
            detail += (f", {label[result['bpm_match']]}, Fehler direkt {result['bpm_error']:.1f}"
                       f" BPM, gefaltet {folded:.1f} BPM")
        ck("BPM plausibel", result["bpm_plausible"], detail)
    strobe_max = float(prof.data.get("strobe_duty_max_pct", 8.0))
    look_max = float((prof.data.get("color_changes_per_min") or [0.0,12.0])[1])
    ck("Strobe begrenzt", strobe_duty <= strobe_max + 1.0, f"{strobe_duty:.2f}% angefordert")
    ck("Lookwechsel begrenzt", look_changes <= look_max * 1.5, f"{look_changes:.1f}/min")
    mlo,mhi = [float(x) for x in prof.data.get("real_music_movement_range",prof.data.get("movement_mean_range",[0.0,1.0]))]
    ilo,ihi = [float(x) for x in prof.data.get("real_music_intensity_range",prof.data.get("intensity_mean_range",[0.0,1.0]))]
    ck("Bewegungsniveau", mlo-.08 <= movement_mean <= mhi+.08, f"Mittel {movement_mean:.3f} · Ziel {mlo:.2f}–{mhi:.2f}")
    ck("Helligkeitsniveau", ilo-.10 <= intensity_mean <= ihi+.10, f"Mittel {intensity_mean:.3f} · Ziel {ilo:.2f}–{ihi:.2f}")

    score = 100.0
    if unsafe_hits:
        score -= 45.0
    score -= max(0.0, strobe_duty - strobe_max) * 2.0
    score -= max(0.0, look_changes - look_max) * 1.2
    mtarget = (mlo+mhi)/2.0
    itarget = (ilo+ihi)/2.0
    score -= abs(movement_mean-mtarget)*7.0
    score -= abs(intensity_mean-itarget)*5.0
    accent_max = float(prof.data.get("accent_duty_max_pct",18.0))
    accent_target = 0.0 if accent_max <= 0.1 else accent_max*0.45
    score -= abs(accent_duty-accent_target)*0.055
    if folded is not None:
        score -= max(0.0, folded-5.0) * .8
    elif not median_bpm:
        score -= 6.0
    coverage = None
    if expected_sections:
        coverage = len(expected_sections.intersection(sections)) / len(expected_sections)
        ck("Strukturvielfalt", coverage >= .45, f"{coverage*100:.0f}% der erwarteten Abschnittstypen erkannt")
        score -= max(0.0, .55-coverage) * 12.0
    result.update(score=round(max(0.0,min(100.0,score)),1),
                  section_coverage=round(coverage,3) if coverage is not None else None,
                  safety_ok=unsafe_hits==0 and strobe_duty<=strobe_max+1.0,
                  criteria_ok=all(c["ok"] for c in checks))
    return result


def evaluate_batch(rows, *, training_only):
    """Score only the explicitly selected split; absent inputs never pass."""
    if type(rows) is not list or len(rows) > 10000 or type(training_only) is not bool:
        raise ValueError("invalid batch")
    results = []
    for row in rows:
        if type(row) is not dict or set(row) != {"reference", "metrics"}:
            raise ValueError("invalid batch row")
        _reference(row["reference"])
        if row["reference"]["use_for_training"] is not training_only:
            continue
        result = (evaluate_track(row["metrics"],row["reference"])
                  if row["metrics"] is not None else
                  {"score":None,"checks":[],"safety_ok":None,"criteria_ok":False})
        results.append(result)
    scores = [r["score"] for r in results if r["score"] is not None]
    complete = bool(results) and len(scores)==len(results)
    return {"training_only": training_only, "listed":len(results),
            "scored":len(scores),"complete":complete,
            "average_score":round(statistics.fmean(scores),1) if scores else None,
            "overall_ok":complete and all(r["safety_ok"] is True for r in results),
            "artistic_ok":complete and all(r["criteria_ok"] for r in results),
            "independent_validation":False,"hardware_verified":False,
            "input_provenance_verified":False,"tracks":results}


def _unique_pairs(pairs):
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key]=value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="Local JSON containing tracks and training_only")
    args = parser.parse_args()
    try:
        with args.summary.open("rb") as stream:
            raw=stream.read(4*1024*1024+1)
        if len(raw)>4*1024*1024:
            raise ValueError("summary too large")
        data=json.loads(raw,object_pairs_hook=_unique_pairs)
        if type(data) is not dict or set(data)!={"tracks","training_only"}:
            raise ValueError("invalid batch fields")
        result=evaluate_batch(data["tracks"],training_only=data["training_only"])
        print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))
    except (OSError,ValueError,TypeError,RecursionError) as exc:
        parser.exit(2, f"Music Lab summary rejected: {exc}\n")


if __name__ == "__main__":
    main()
