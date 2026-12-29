"""Original minimal status projection from a supplied JoData snapshot.

No HTTP call, automatic lookup, provider dispatch or execution authority.
"""
import math
import re

MAX_AGE=45
STATES=frozenset(("connected","connecting","disabled","errored","unavailable","unknown"))


def unknown():
    return {"state":"unknown","checked":None}


def project_status(raw,*,now):
    if type(raw) is not dict or type(now) not in (int,float) or not 0<=now<=1e12 or not math.isfinite(now):
        return unknown()
    row=raw.get("codex_remote")
    if type(row) is not dict:
        return unknown()
    state,checked=row.get("state"),row.get("checked")
    if (type(state) is not str or state not in STATES or type(checked) is not int
            or not 0<=checked<=1e12 or not 0<=now-checked<=MAX_AGE):
        return unknown()
    result={"state":state,"checked":checked}
    version=row.get("version")
    if type(version) is str and re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}",version):
        result["version"]=version
    return result
