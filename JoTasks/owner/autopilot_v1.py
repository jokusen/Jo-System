"""Bounded local read-only JoControl Autopilot V1 preflight.

Only static diagnostic commands, invoked by the EXISTING JoTasks worker.
This module neither schedules tasks nor creates additional workers, modifies
services, reads user files or probes physical disk sectors. It cannot accept
remote commands, paths, extra checks, or shell strings.
"""
import json
from dataclasses import dataclass

SCHEMA = "jocontrol-autopilot-preflight-v1"
OUTPUT_LIMIT = 12000
STEP_OUTPUT_LIMIT = 1050


class PreflightFailure(RuntimeError):
    """A safety-gated check did not succeed; JoTasks must mark the job failed."""


@dataclass(frozen=True)
class Check:
    name: str
    argv: tuple[str, ...]
    timeout: int = 6


CHECKS = (
    Check("uptime", ("uptime", "-p")),
    Check("memory", ("free", "-h")),
    Check("kernel", ("uname", "-r")),
    Check("joenergy", ("systemctl", "--user", "is-active", "joenergy-dashboard.service")),
    Check("johome", ("systemctl", "--user", "is-active", "johome-app.service")),
    Check("jotasks", ("systemctl", "--user", "is-active", "jotasks.service")),
    Check("listening_ports", ("ss", "-lnt")),
)


def _parse_result(raw, check):
    """Verify the existing JoTasks cmd() proof format and bound data emission."""
    if not isinstance(raw, str) or len(raw) > OUTPUT_LIMIT:
        raise PreflightFailure(check.name + ": ungueltiges Ergebnis")
    lines = raw.split("\n", 2)
    expected = "$ " + " ".join(check.argv)
    if len(lines) < 3 or lines[0] != expected or lines[1] != "Exit 0":
        raise PreflightFailure(check.name + ": Befehl fehlgeschlagen oder Ergebnis nicht verifizierbar")
    # Commands are fixed and return only bounded system/service metadata.
    # Replace nonprintable escape sequences; never echo raw exception text.
    data = "".join(ch if ch.isprintable() or ch == "\n" else "?" for ch in lines[2])
    return data[:STEP_OUTPUT_LIMIT]


def run_preflight(cmd_fn):
    """Run at most seven built-in low-cost checks sequentially; no custom input.

    cmd_fn must be the existing JoTasks cmd(args, timeout, required_success).
    A failure raises so the existing JoTasks worker records status='failed'.
    No writes beyond JoTasks' existing job history/status accounting.
    """
    results = []
    for check in CHECKS:
        try:
            raw = cmd_fn(list(check.argv), timeout=check.timeout, required_success=True)
            output = _parse_result(raw, check)
        except Exception as exc:
            # Do not copy arbitrary process stderr / exception strings into GitHub.
            raise PreflightFailure(
                "Autopilot gestoppt: " + check.name + "; "
                + str(len(results)) + "/" + str(len(CHECKS))
                + " Schritte verifiziert. Keine automatischen Wiederholungen."
            ) from None
        results.append({"check": check.name, "verified": True, "output": output})
    report = {"schema": SCHEMA, "mode": "read_only_fixed_preflight",
              "summary": {"verified": len(results), "total": len(CHECKS)},
              "checks": results, "hardware_action": "NONE"}
    value = json.dumps(report, ensure_ascii=False, separators=(",", ":"))
    if len(value) > OUTPUT_LIMIT:
        raise PreflightFailure("Autopilot gestoppt: Bericht zu gross")
    return value
