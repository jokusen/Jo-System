# SPDX-License-Identifier: EUPL-1.2
"""Bounded optional tail budget for the existing JoData tick.

Planning and synthetic tests only. No timer, scheduler, network call or
production hook is installed by this module.
"""
from dataclasses import dataclass
import math
import time

TICK_LIMIT=116
MAX_TAIL=20
TICK_RESERVE=12
PRIORITY_RESERVE=10
MIN_TAIL=8
WRITE_RESERVE=8
MIN_CALL=.25


def seconds(x):
    if type(x) not in (int,float) or not math.isfinite(x) or x<0:
        raise ValueError("UNKNOWN_TIME")
    return float(x)


@dataclass(frozen=True)
class Plan:
    reason: str
    seconds: float


def plan(*,elapsed,priority_in,primary_idle,receipt_due,gates_clear):
    """Call only after primary tick completion and lock release.

    No work on busy/unknown ticks, no backfill, and never extend the original
    service timeout. Starvation is permitted; reader must mark stale data.
    """
    if any(type(x) is not bool for x in (primary_idle,receipt_due,gates_clear)):
        return Plan("UNKNOWN",0)
    if not primary_idle:return Plan("PRIMARY_FIRST",0)
    if not receipt_due:return Plan("NOT_DUE",0)
    if not gates_clear:return Plan("GATE_WAIT",0)
    try:
        remaining=min(MAX_TAIL,TICK_LIMIT-seconds(elapsed)-TICK_RESERVE,
                      seconds(priority_in)-PRIORITY_RESERVE)
    except ValueError:return Plan("UNKNOWN",0)
    if remaining<MIN_TAIL:return Plan("BUDGET_WAIT",0)
    return Plan("CANDIDATE",remaining)


class Deadline:
    """One monotonic deadline shared by all optional transport stages."""
    def __init__(self,budget,clock=time.monotonic):
        self.clock=clock
        budget=seconds(budget)
        if not MIN_TAIL<=budget<=MAX_TAIL:raise ValueError("BUDGET")
        self.last=seconds(clock())
        self.end=self.last+budget

    def remaining(self):
        now=seconds(self.clock())
        if now<self.last:raise ValueError("CLOCK_ROLLBACK")
        self.last=now
        return max(0,self.end-now)

    def timeout(self,cap,*,reserve=0):
        value=min(seconds(cap),self.remaining()-seconds(reserve))
        if value<MIN_CALL:raise TimeoutError("TAIL_BUDGET")
        return value

    def before_write(self):
        # Reserve time for independent readback. The receipt may already be
        # pending; denial never authorizes replay.
        return self.timeout(12,reserve=WRITE_RESERVE)
