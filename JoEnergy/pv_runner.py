# SPDX-License-Identifier: EUPL-1.2
"""One acquisition per admitted period. Host authorization and transport are injected."""
from datetime import datetime, timezone
import time
from .pv_slot import admission
from .pv_tick import capture_once

class StartDenied(RuntimeError):
    pass

async def run_tick(state, *, boot, authorize, healthy, read, sink,
                   wall=time.time, mono=time.monotonic,
                   clock=lambda:datetime.now(timezone.utc)):
    async def check():
        return (await authorize() is True) and (await healthy() is True)
    if not await check():
        raise StartDenied("PV_RUNNER_NOT_APPROVED_OR_HEALTHY")
    with admission(state,boot=boot,wall=wall,mono=mono):
        return await capture_once(read,check,sink,clock=clock)
