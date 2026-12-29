"""JoControl planning primitives. Read-only, fail-closed, standard library only.

No jobs are executed, no credentials are accessed, and no cloud API is called.
A suggested external route is NOT authorization or an actual submission.
"""
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re


@dataclass(frozen=True)
class HostSnapshot:
    cores: int
    available_ram_mib: int
    load_1m: float
    stable: bool = False
    rescue_state: str = "unknown"  # verified: inactive, active, unknown
    gpu_usable: bool = False  # never infer support from merely finding a GPU


@dataclass(frozen=True)
class JobSpec:
    kind: str
    cpu_threads: int = 1
    ram_mib: int = 256
    expected_local_seconds: int = 60
    io_heavy: bool = False
    gpu_required: bool = False
    external_ok: bool = False
    data_class: str = "private"  # only explicitly sanitized data may be exported
    estimated_external_eur: float | None = None


@dataclass(frozen=True)
class ExternalBudget:
    enabled: bool = False
    provider: str = ""  # registered, verified interface only
    remaining_eur: float | None = None
    max_per_job_eur: float = 0.0


@dataclass(frozen=True)
class Decision:
    route: str  # local, defer, external_candidate, blocked
    reason: str


KINDS = frozenset({"diagnostic", "test", "analysis", "development"})
PROVIDERS = frozenset({"codex_api", "openai_api"})


def snapshot_from_proc(meminfo: str, loadavg: str, cores: int, *,
                       stable: bool = False, rescue_state: str = "unknown",
                       gpu_usable: bool = False) -> HostSnapshot:
    """Interpret small /proc snapshots; do not inspect disks or services."""
    match = re.search(r"(?m)^MemAvailable:\s+(\d+)\s+kB\s*$", meminfo)
    if not match:
        raise ValueError("MemAvailable unavailable")
    parts = loadavg.split()
    if not parts:
        raise ValueError("load average unavailable")
    load = float(parts[0])
    ram = int(match.group(1)) // 1024
    if (type(cores) is not int or cores < 1 or ram < 0
            or not math.isfinite(load) or load < 0):
        raise ValueError("invalid host measurements")
    if rescue_state not in {"inactive", "active", "unknown"}:
        raise ValueError("unverified rescue state")
    return HostSnapshot(cores, ram, load, stable, rescue_state, gpu_usable)


def read_linux_snapshot(*, stable: bool = False, rescue_state: str = "unknown",
                        gpu_usable: bool = False) -> HostSnapshot:
    """Only read kernel virtual files. State flags require separate verification."""
    return snapshot_from_proc(Path("/proc/meminfo").read_text(),
                              Path("/proc/loadavg").read_text(),
                              os.cpu_count() or 0, stable=stable,
                              rescue_state=rescue_state, gpu_usable=gpu_usable)


def _external_possible(job: JobSpec, budget: ExternalBudget) -> bool:
    cost = job.estimated_external_eur
    return (job.external_ok and job.data_class == "sanitized"
            and budget.enabled and budget.provider in PROVIDERS
            and type(cost) in (float, int) and math.isfinite(cost) and cost > 0
            and type(budget.remaining_eur) in (float, int)
            and math.isfinite(budget.remaining_eur)
            and type(budget.max_per_job_eur) in (float, int)
            and math.isfinite(budget.max_per_job_eur)
            and cost <= budget.remaining_eur and cost <= budget.max_per_job_eur)


def decide(job: JobSpec, host: HostSnapshot, budget: ExternalBudget = ExternalBudget(),
           *, max_local_seconds: int = 1800) -> Decision:
    """Deterministic advice only. No service, shell, network or hardware actions."""
    if job.kind not in KINDS or job.data_class not in {"private", "sanitized"}:
        return Decision("blocked", "Aufgabentyp oder Datenfreigabe unbekannt")
    if (type(job.cpu_threads) is not int or job.cpu_threads < 1
            or type(job.ram_mib) is not int or job.ram_mib < 1
            or type(job.expected_local_seconds) is not int or job.expected_local_seconds < 0
            or type(max_local_seconds) is not int or max_local_seconds < 1):
        return Decision("blocked", "Ungueltige Ressourcenanforderung")
    if (type(host.cores) is not int or host.cores < 1
            or type(host.available_ram_mib) is not int or host.available_ram_mib < 0
            or not math.isfinite(host.load_1m) or host.load_1m < 0
            or host.rescue_state not in {"active", "inactive", "unknown"}):
        return Decision("defer", "Systemmesswerte nicht belastbar")
    if type(host.stable) is not bool or type(host.gpu_usable) is not bool or not host.stable:
        return Decision("defer", "Host nicht als stabil freigegeben")
    if job.io_heavy and host.rescue_state != "inactive":
        return Decision("defer", "Datenrettung aktiv oder Status unbekannt")
    gpu_ok = not job.gpu_required or host.gpu_usable
    resources_ok = (job.cpu_threads <= max(1, host.cores - 1)
                    and job.ram_mib <= max(0, host.available_ram_mib - 2048)
                    and host.load_1m <= max(0.5, 0.75 * host.cores)
                    and gpu_ok)
    if resources_ok and job.expected_local_seconds <= max_local_seconds:
        return Decision("local", "Kapazitaet ausreichend; lokaler Vorrang")
    if _external_possible(job, budget):
        return Decision("external_candidate", "Nur Vorschlag; separater Adapter und Freigabe erforderlich")
    return Decision("defer", "Zu teuer/langsam oder externe Freigabe/Kontingent nicht belegbar")
