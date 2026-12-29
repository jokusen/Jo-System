"""Existing one-shot read-only JoControl preflight, without raw output export.

Only the existing owner supplies a diagnostic callback. The fixed command
table is shared with the durable workflow; no shell or process spawn here.
"""
import json
from dataclasses import dataclass
from .jocontrol_workflow import STEPS,_proof,_checked_summary

SCHEMA="jocontrol-autopilot-preflight-v1"
OUTPUT_LIMIT=12000


class PreflightFailure(RuntimeError):
    """The existing owner must record failure, not a successful check."""


@dataclass(frozen=True)
class Check:
    name:str
    argv:tuple[str,...]
    timeout:int=6


CHECKS=tuple(Check(name,argv) for name,argv in zip(
    ("uptime","memory","kernel","joenergy","johome","jotasks","listening_ports"),
    (argv for _,commands in STEPS[:2] for argv in commands)))


def run_preflight(cmd_fn):
    """Seven original fixed checks; result is minimal and no raw host data."""
    if not callable(cmd_fn):
        raise ValueError("Existing owner diagnostic callback required")
    results=[]
    for check in CHECKS:
        try:
            raw=cmd_fn(list(check.argv),timeout=check.timeout,required_success=True)
            output=_checked_summary(check.argv,_proof(raw,check.argv))
        except Exception:
            raise PreflightFailure("Autopilot gestoppt: "+check.name+"; "+
                str(len(results))+"/"+str(len(CHECKS))+" Schritte verifiziert.") from None
        results.append({"check":check.name,"verified":True,"output":output})
    report={"schema":SCHEMA,"mode":"read_only_fixed_preflight",
            "summary":{"verified":len(results),"total":len(CHECKS)},
            "checks":results,"hardware_action":"NONE"}
    value=json.dumps(report,ensure_ascii=False,separators=(",",":"))
    if len(value)>OUTPUT_LIMIT:
        raise PreflightFailure("Autopilot gestoppt: Bericht zu gross")
    return value
