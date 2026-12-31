"""One read-only JoMCP request, coordinated with the existing JoData lock.

Private pilot helper, not an MCP command, new queue, permission or service.
The caller must not forward a status call when this helper raises.
"""
from pathlib import Path
import subprocess
import sys
import time

import jomcp_status_refresh as refresh
import project_kernel_review as kernel
import project_resource_gate as resources
import resource_tick_lock as coordination

MAX_WINDOW_SECONDS=8
COLLECT_TIMEOUT=4


class StatusUnavailable(ValueError):
    """No successful status response for this request."""


def _need(condition,reason):
    if not condition:raise StatusUnavailable(reason)


def _gate():
    _need(not resources.reasons(),"RESOURCE_WAIT")
    k=kernel.read()
    _need(type(k) is dict and k.get("qualified_window") is True
          and type(k.get("error_count")) is int and k["error_count"]==0,"KERNEL_WAIT")


def _collect():
    path=Path(__file__).resolve().with_name("jomcp_status_export.py")
    p=subprocess.run([sys.executable,"-B","-I",str(path)],
                     capture_output=True,timeout=COLLECT_TIMEOUT,check=False)
    _need(p.returncode==0 and 0<len(p.stdout)<=refresh.MAX_BYTES,"STATUS_UNAVAILABLE")
    return p.stdout


def _request(directory,collector,window_factory,gate,clock):
    """Fixture seam. No lock is kept by the caller or across idle time."""
    gate()
    with window_factory() as window:
        reason=window.acquire()
        _need(reason is None,"WINDOW_WAIT")
        deadline=clock()+MAX_WINDOW_SECONDS

        def recheck():
            _need(clock()<deadline,"WINDOW_EXPIRED")
            gate()
            _need(window.ready() and clock()<deadline,"WINDOW_CHANGED")

        recheck()

        def guarded_collect():
            recheck()
            raw=collector()
            recheck()
            return raw

        value=refresh.refresh(directory,guarded_collect)
        # Also recheck the cached path, publication and readback. A denial
        # never returns an old value or permits a forwarded tool request.
        recheck()
        _need(0<=int(time.time())-value["observed_at"]<refresh.MAX_AGE,"STALE_RESULT")
        return value


def request_snapshot(directory):
    """Use only the existing fixed collector, host checks and TickWindow."""
    return _request(directory,_collect,coordination.TickWindow,_gate,time.monotonic)
