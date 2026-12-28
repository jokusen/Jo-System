"""Existing JoLight recipe tournament adapted to the public offline simulator.

Only the bundled reference recipes and virtual fixture setup are used.
Optionally score explicitly selected local training audio with original weighted
fitness. No personal taste data, hardware, learned overlay reads/writes,
or production output. Comparison scenarios are used for candidate selection,
not independent evidence of generalization or physical safety.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import random
import math

from .recipes import Recipe, RecipeLibrary, RecipeEngine
from .simulator import Scenario, Section, run_simulation, example_setup

REFERENCE_ROOT=Path(__file__).parent/"examples"/"recipe_reference"

NUMERIC_BOUNDS = {
    "intensity_scale": (0.45, 1.15),
    "movement_scale": (0.20, 1.15),
    "speed_scale": (0.30, 1.10),
    "accent_scale": (0.0, 1.10),
    "strobe_scale": (0.0, 0.85),
    "haze_scale": (0.0, 1.10),
}

POSITION_CHOICES = {
    "intro": ("calm_fan", "center", "slow_orbit"),
    "outro": ("calm_fan", "center", "slow_orbit"),
    "verse": ("cross_sweep", "slow_orbit", "calm_fan"),
    "unknown": ("cross_sweep", "slow_orbit", "calm_fan"),
    "chorus": ("wide_fan", "cross_sweep", "cross"),
    "build": ("wide_fan", "cross", "calm_fan"),
    "break": ("center", "calm_fan", "slow_orbit"),
    "drop": ("cross_sweep", "wide_fan", "cross"),
    "*": ("calm_fan", "center", "room_wash"),
}
COLOR_CHOICES = {
    "Dinner": ("warm_gold", "warm_gold_green"),
    "Rock": ("rock_red_amber", "rock_red_blue", "rock_white_red", "deep_blue"),
    "Party": ("party_cyan_magenta", "party_orange_blue", "party_green_blue", "deep_blue"),
    "Arbeitslicht": ("work_white",),
}

# Existing comparison scenarios. They participate in selection, so are not independent validation.
COMPARISON_SCENARIOS = (
    Scenario("Holdout Dinner 78 BPM", "Dinner", 78, 36,
             "Unseen dinner form with a wider energy swing.",
             (Section("intro",0,7,.18,.18,.25,.16), Section("verse",7,29,.38,.32,.40,.24), Section("outro",29,36,.20,.18,.27,.17))),
    Scenario("Holdout Rock 104 BPM", "Rock", 104, 50,
             "Unseen rock form with build before chorus.",
             (Section("intro",0,7,.34,.36,.50,.28), Section("verse",7,20,.58,.46,.72,.34), Section("build",20,28,.72,.58,.80,.42),
              Section("chorus",28,36,.84,.66,.88,.48), Section("break",36,41,.22,.17,.31,.22), Section("drop",41,47,.90,.74,.90,.54), Section("outro",47,50,.45,.38,.58,.30))),
    Scenario("Holdout Party 118 BPM", "Party", 118, 46,
             "Unseen party form with early negative space.",
             (Section("intro",0,6,.38,.44,.36,.42), Section("verse",6,16,.64,.72,.44,.58), Section("break",16,22,.18,.12,.22,.18),
              Section("build",22,32,.78,.74,.52,.72), Section("drop",32,40,.95,.92,.56,.80), Section("outro",40,46,.48,.52,.40,.46))),
    Scenario("Holdout Fast Rock 142 BPM", "Rock", 142, 40,
             "Fast unseen rock stress case.",
             (Section("intro",0,5,.42,.44,.58,.34), Section("verse",5,16,.66,.54,.78,.38), Section("chorus",16,25,.86,.68,.90,.52),
              Section("break",25,30,.24,.18,.32,.22), Section("drop",30,37,.93,.75,.92,.58), Section("outro",37,40,.50,.40,.62,.30))),
)


_MUTATED=("intensity_scale","movement_scale","speed_scale","accent_scale","strobe_scale")
_ALLOWED=(*_MUTATED,"position","color")


def _clamp(v,lo,hi):
    return max(lo,min(hi,v))


def mutate_recipe(current,library,rng):
    """Apply the original bounded mutation to a detached Recipe."""
    fields=list(_MUTATED)
    rng.shuffle(fields)
    count=rng.choice((1,1,1,2))
    sigmas={"intensity_scale":.035,"movement_scale":.050,"speed_scale":.045,
            "accent_scale":.060,"strobe_scale":.055}
    changes={}
    for field in fields[:count]:
        lo,hi=NUMERIC_BOUNDS[field]
        changes[field]=round(_clamp(getattr(current,field)+rng.gauss(0,sigmas[field]),lo,hi),3)
    section=current.sections[0].lower() if current.sections else "*"
    if rng.random()<.20:
        choices=tuple(p for p in POSITION_CHOICES.get(section,POSITION_CHOICES["*"]) if p in library.positions)
        if choices:
            changes["position"]=rng.choice(choices)
    if rng.random()<.12:
        choices=tuple(p for p in COLOR_CHOICES.get(current.scene,()) if p in library.colors)
        if choices:
            changes["color"]=rng.choice(choices)
    return replace(current,**changes)


def diff_from_base(base,full):
    return {key:getattr(full,key) for key in _ALLOWED if getattr(full,key)!=getattr(base,key)}


def _training_snapshot(root):
    # A trusted local directory, not a byte-level or independent recording
    # attestation. Capture both split declarations and file identities, so
    # aliases, changed weights, or replacement files cannot silently change
    # the training set during candidate comparison.
    from .music_corpus import load_manifest, _inspect_tracks, _corpus_directory
    base = _corpus_directory(root)
    manifest = base/"manifest.json"
    def identity(path):
        try:
            st = path.lstat()
        except FileNotFoundError:
            return None
        return st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns
    before=identity(manifest)
    tracks=tuple(load_manifest(root))
    inventory=_inspect_tracks(root,tracks)
    training=[r for t,r in zip(tracks,inventory["tracks"]) if t.use_for_training]
    if not training or any(r["status"]!="present_unverified" for r in training):
        raise ValueError("training corpus is empty, missing or aliases another track")
    files=tuple(identity(base/"audio"/t.filename) for t in tracks)
    if before!=identity(manifest):
        raise ValueError("training corpus manifest changed")
    return tracks,before,identity(base/"audio"),files


def _real_summary(report):
    rows=report["tracks"]
    scored=[r for r in rows if r["status"]=="analyzed" and
            type(r["score"]) in (int,float) and math.isfinite(r["score"])]
    if not scored:
        return dict(average=None,worst=None,listed=len(rows),scored=0,virtual_checks_passed=False,checks_passed=False)
    weights=[r["training_weight"] for r in scored]
    scores=[r["score"] for r in scored]
    avg=round(sum(s*w for s,w in zip(scores,weights))/sum(weights),4)
    worst=min(scores)
    virtual_ok=(report["complete"] is True and len(scored)==len(rows)
                and report["overall_ok"] is True)
    return dict(average=avg,worst=worst,listed=len(rows),scored=len(scores),
                virtual_checks_passed=virtual_ok,checks_passed=virtual_ok and worst>=82.0)


def _fitness(std, comparison, real=None):
    rows=std["results"]+comparison["results"]
    worst=min(r["teacher_score"] for r in rows)
    # Existing private trainer weights: real music is optional, never a
    # substitute for the synthetic checks. An explicitly requested incomplete
    # corpus is rejected before fitness is used for selection.
    if real is None:
        value=.50*std["teacher_average"]+.38*comparison["teacher_average"]+.12*worst
    else:
        value=(.42*std["teacher_average"]+.28*comparison["teacher_average"]
               +.24*real["average"]+.06*min(worst,real["worst"]))
    if not std["overall_ok"]:
        value-=35
    if not comparison["overall_ok"]:
        value-=35
    if real is not None and not real["virtual_checks_passed"]:
        value-=35
    return round(value,4)


def _evaluate(library, training_root=None, snapshot=None):
    engine=RecipeEngine(library)
    std=run_simulation(*example_setup(),fps=30,recipes=engine)
    comparison=run_simulation(*example_setup(),fps=30,scenarios=COMPARISON_SCENARIOS,recipes=engine)
    rows=std["results"]+comparison["results"]
    worst=min(r["teacher_score"] for r in rows)
    real=None
    if training_root is not None:
        from .music_lab_batch import run_music_lab
        if _training_snapshot(training_root)!=snapshot:
            raise ValueError("training corpus changed during tournament")
        real=_real_summary(run_music_lab(training_root,training_only=True,library=library))
        if _training_snapshot(training_root)!=snapshot:
            raise ValueError("training corpus changed during tournament")
        if not real["listed"] or real["listed"]!=real["scored"]:
            raise ValueError("training corpus contains unscored recordings")
        worst=min(worst,real["worst"])
    result={"fitness":_fitness(std,comparison,real),"standard":std["teacher_average"],
            "comparison":comparison["teacher_average"],"worst":worst,
            "scenario_count":len(rows),
            "simulation_checks_passed":std["overall_ok"] and comparison["overall_ok"],
            "scenarios":[{"name":r["scenario"]["name"],"score":r["teacher_score"],
                          "failed_checks":[x["name"] for x in r["checks"] if not x["ok"]]}
                         for r in rows]}
    if real is not None:
        result["real_music"]=real
    return result


def _checks_passed(result):
    return (result["simulation_checks_passed"] is True
            and ("real_music" not in result or result["real_music"]["checks_passed"] is True))


def improves(candidate,baseline):
    return (_checks_passed(candidate)
            and candidate["fitness"]>baseline["fitness"]+.015)


def run_tournament(*,generations=1,candidates_per_generation=2,seed=90421,training_root=None):
    if (type(generations) is not int or not 1<=generations<=3
            or type(candidates_per_generation) is not int or not 1<=candidates_per_generation<=8
            or type(seed) is not int or not 0<=seed<=2**64-1):
        raise ValueError("invalid tournament parameters")
    library=RecipeLibrary.from_root(str(REFERENCE_ROOT),include_overlay=False)
    base={recipe.name:recipe for recipe in library.recipes}
    if len(base)!=len(library.recipes):
        raise ValueError("duplicate recipe names")
    names=[name for name,recipe in base.items() if recipe.scene in ("Dinner","Rock","Party")]
    if not names:
        raise ValueError("no selectable reference recipes")
    rng=random.Random(seed)
    snapshot=_training_snapshot(training_root) if training_root is not None else None
    baseline=_evaluate(library,training_root,snapshot)
    best,recipes=baseline,dict(base)
    evaluated={tuple(base.values()):baseline}
    history=[]
    for generation in range(1,generations+1):
        winner=None
        for candidate in range(1,candidates_per_generation+1):
            name=rng.choice(names)
            mutated=mutate_recipe(recipes[name],library,rng)
            proposal={**recipes,name:mutated}
            key=tuple(proposal.values())
            evaluated_now=key not in evaluated
            if evaluated_now:
                evaluated[key]=_evaluate(RecipeLibrary(library.colors,library.positions,list(key)),training_root,snapshot)
            ev=evaluated[key]
            row={"generation":generation,"candidate":candidate,"recipe":name,
                 "change":diff_from_base(base[name],mutated),"fitness":ev["fitness"],
                 "simulation_checks_passed":ev["simulation_checks_passed"],"selected":False,
                 "evaluated":evaluated_now}
            if training_root is not None:
                row["real_music"]=ev["real_music"]
            history.append(row)
            if improves(ev,best) and (winner is None or ev["fitness"]>winner[0]["fitness"]):
                winner=ev,proposal,row
        if winner is not None:
            best,recipes,row=winner
            row["selected"]=True
    overrides={name:delta for name,rec in recipes.items() if (delta:=diff_from_base(base[name],rec))}
    if training_root is not None and _training_snapshot(training_root)!=snapshot:
        raise ValueError("training corpus changed during tournament")
    return {"schema":"jolight.recipe-tournament/v1","seed":seed,"baseline":baseline,"final":best,
            "suggested_overrides":overrides if _checks_passed(best) else {},"history":history,"evaluated_candidates":len(evaluated)-1,
            "active_overlay_changed":False,
            "hardware_verified":False,"independent_validation":False,
            "real_music_evaluated":training_root is not None,"output_enabled":False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generations",type=int,default=1)
    parser.add_argument("--candidates",type=int,default=2)
    parser.add_argument("--seed",type=int,default=90421)
    parser.add_argument("--training-root",type=Path,help="Explicit local Music Lab training corpus")
    args=parser.parse_args()
    try:
        result=run_tournament(generations=args.generations,candidates_per_generation=args.candidates,seed=args.seed,training_root=args.training_root)
    except (OSError,ValueError,TypeError) as exc:
        parser.error(str(exc) if isinstance(exc,ValueError) else "local training unavailable")
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
    return 0 if _checks_passed(result["final"]) else 2


if __name__=="__main__":
    raise SystemExit(main())
