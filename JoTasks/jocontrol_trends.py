"""Current JoTasks snapshot adapter for the existing JoControl trend logic.

Use the same comparison and outcome implementation as JoControl, with the
current recorded test-kind/identity schema checked before comparison.
"""
import re
from JoControl.trends import summarize as _summary, _outcome

_SHA40=re.compile(r"[0-9a-f]{40}\Z")
_SHA64=re.compile(r"[0-9a-f]{64}\Z")
_FIELDS={"passed","failed","errors","skipped"}


def _valid(run):
    if (type(run) is not dict or type(run.get("id")) is not int or run["id"]<1
            or run.get("kind")!="jolight_cpu_smoke" or run.get("provenance")!="measured"
            or run.get("status") not in ("done","failed") or not _FIELDS<=run.keys()
            or type(run.get("git_revision")) is not str or not _SHA40.fullmatch(run["git_revision"])
            or type(run.get("suite_signature")) is not str or not _SHA64.fullmatch(run["suite_signature"])):
        return False
    # A done label alone is insufficient: at least one test must truly pass,
    # and failed or error counts cannot be disguised as a successful run.
    return _outcome(run)==run["status"]


def summarize(runs):
    if not isinstance(runs,list) or len(runs)>12 or any(type(r) is not dict for r in runs):
        return {"state":"incomparable","detail":"Testverlauf nicht verifizierbar."}
    if not runs:
        return _summary(runs)
    latest=runs[0]
    if latest.get("provenance")=="legacy_last":
        return _summary(runs)
    if not _valid(latest):
        return {"state":"incomparable","detail":"Aktueller Testnachweis nicht verifizierbar."}
    measured=[r for r in runs if r.get("provenance")=="measured"]
    if len(measured)>=2:
        previous=measured[1]
        if not _valid(previous) or latest["id"]==previous["id"]:
            return {"state":"incomparable","detail":"Vorheriger unabhängiger Testnachweis nicht verifizierbar."}
    return _summary(runs)
