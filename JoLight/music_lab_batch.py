"""Existing Music Lab corpus batch and HTML report, using local audio only.

Select exactly one declared split. Missing or unscored recordings remain
visible; file identity checks do not prove recording independence or rights.
The default reference renderer is fictional; an explicitly selected detached
setup copy is optional. No training or device output occurs.
"""
from __future__ import annotations

import argparse
from collections import Counter
from html import escape
import json
from pathlib import Path
import stat
import statistics
import wave

from .music_corpus import load_manifest, _inspect_tracks
from .music_lab_wav import AUDIO_FORMATS, analyze_local_audio, load_setup_copy, _select_virtual_setup


def run_music_lab(root, *, training_only, library=None, setup=None):
    if type(training_only) is not bool:
        raise ValueError("explicit split required")
    _, _, scope, fixture_counts = _select_virtual_setup(setup)
    tracks=load_manifest(root)
    # Check hardlink aliasing across both splits before decoding either one.
    inventory=_inspect_tracks(root,tracks)
    rows=[]
    for track,item in zip(tracks,inventory["tracks"]):
        if track.use_for_training is not training_only:
            continue
        row=dict(id=track.id,status=item["status"],score=None,analysis=None,
                 training_weight=track.training_weight)
        rows.append(row)
        if item["status"]!="present_unverified":
            continue
        if Path(track.filename).suffix.lower() not in AUDIO_FORMATS:
            row["status"]="unsupported_format"
            continue
        try:
            path=track.local_path(root)
            if not stat.S_ISDIR(path.parent.lstat().st_mode):
                raise ValueError("audio directory changed")
            result=analyze_local_audio(path,track.reference(),library=library,setup=setup)
        except (OSError,ValueError,TypeError,wave.Error,EOFError,RuntimeError,OverflowError):
            # Private paths and decoder messages are intentionally not emitted.
            row["status"]="analysis_error"
            continue
        evaluation=result["evaluation"]
        row.update(status=result["status"],analysis=result,
                   score=evaluation["score"] if evaluation is not None else None)
    scores=[r["score"] for r in rows if r["score"] is not None]
    complete=bool(rows) and len(scores)==len(rows)
    return dict(schema="jolight.music-lab-batch/v1",training_only=training_only,
                listed=len(rows),scored=len(scores),complete=complete,
                statuses=dict(Counter(r["status"] for r in rows)),
                average_score=round(statistics.fmean(scores),1) if scores else None,
                overall_ok=complete and all(r["analysis"]["evaluation"]["safety_ok"] is True for r in rows),
                artistic_ok=complete and all(r["analysis"]["evaluation"]["criteria_ok"] is True for r in rows),
                tracks=rows,setup_scope=scope,fixture_counts=fixture_counts,
                hardware_verified=False,output_enabled=False,
                independent_validation=False,rights_verified=False)


def render_html(report):
    """Render the local batch report without following paths or URLs."""
    rows=[]
    for r in report["tracks"]:
        a=r["analysis"]
        if a is None:
            detail="Keine vollständige Audioanalyse"
        else:
            m=a["metrics"]
            bpm=f'{m["detected_bpm"]:.1f}' if m["detected_bpm"] else "nicht erkannt"
            detail=(f'BPM {bpm} · Beats {a["beats"]} · '
                    f'Lookwechsel {m["look_changes_per_min"]:.1f}/min · '
                    f'Strobe-Anforderungen {m["strobe_request_duty_pct"]:.1f}%')
            evaluation=a["evaluation"]
            if evaluation is not None:
                failed=[c["name"] for c in evaluation["checks"] if not c["ok"]]
                if failed:
                    detail+=" · Kriterien offen: "+", ".join(failed)
        score="—" if r["score"] is None else f'{r["score"]:.1f}'
        rows.append(f'<tr><td>{escape(r["id"])}</td><td>{escape(r["status"])}</td>'
                    f'<td>{score}</td><td>{escape(detail)}</td></tr>')
    avg="—" if report["average_score"] is None else f'{report["average_score"]:.1f}/100'
    split="Training" if report["training_only"] else "Vergleich"
    status="Vollständig bewertet" if report["complete"] else "Unvollständig (kein Gesamtnachweis)"
    check="bestanden" if report["overall_ok"] else "nicht bestätigt"
    artistic="bestanden" if report["artistic_ok"] else "nicht bestätigt"
    setup_label = ("Explizite lokale Aufbaukopie" if report.get("setup_scope") == "local_copy"
                   else "Nur fiktive Referenz-Patchung")
    counts = report.get("fixture_counts")
    labels = (("lights","Leuchten"),("moving","beweglich"),
              ("manual_excluded","manuell ausgeschlossen"),("disabled","deaktiviert"))
    if isinstance(counts,dict) and all(type(counts.get(k)) is int and counts[k]>=0 for k,_ in labels):
        counts_text = " · ".join(f"{counts[k]} {label}" for k,label in labels)
    else:
        counts_text = "Fixture-Anzahlen nicht verfügbar"
    return f'''<!doctype html><html lang="de"><meta charset="utf-8"><title>JoLight Music Lab</title>
<style>body{{font:14px Segoe UI,Arial;background:#111;color:#eee;margin:28px}}section{{background:#1b1b1b;padding:16px;border-radius:12px;margin:14px 0}}table{{border-collapse:collapse;width:100%}}th,td{{padding:9px;border-bottom:1px solid #333;text-align:left;vertical-align:top}}</style>
<body><h1>JoLight – Music Lab</h1><section><b>{split}: {status}</b><p>Bewertet: {report["scored"]}/{report["listed"]} · Durchschnitt der bewerteten Dateien: {avg}</p><p>Virtuelle Softwarekriterien: {check} · Künstlerische Kriterien: {artistic}</p></section>
<section><p>{setup_label}; keine physische Lichtausgabe, keine Rechte- oder unabhängige Validierungsprüfung.</p><p>{counts_text}</p><table><thead><tr><th>Lokale ID</th><th>Status</th><th>Score</th><th>Analyse</th></tr></thead><tbody>{"".join(rows)}</tbody></table></section></body></html>'''


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path,help="Local directory containing training_music")
    parser.add_argument("--split",required=True,choices=("training","comparison"))
    parser.add_argument("--html",action="store_true",help="Render a private static report to stdout")
    parser.add_argument("--setup-copy",type=Path,help="Explicit detached patch/room JSON copy")
    args=parser.parse_args(argv)
    try:
        setup=load_setup_copy(args.setup_copy) if args.setup_copy is not None else None
        result=run_music_lab(args.root,training_only=args.split=="training",setup=setup)
        print(render_html(result) if args.html else
              json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):
        parser.exit(2,"Local corpus manifest rejected or unavailable\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
