"""Original JoCam stock evaluation, adapted to the public finite serial adapter.

Only two explicitly selected stock cameras, owned by the caller, no discovery,
reconnect, reset, firmware or fixture commands. Captures are private local files.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from .jocam_endpoints import _device_id
from .jocam_pairing import LEFT, RIGHT, ROLES, MODE, summarize_evaluation
from .jocam_protocol import JoCamError
from .jocam_serial import SSCMASerialTransport, StockKiCamTransport, _port
from .kicam_transport import UnifiedFrame
from .lab_camera_capture_preflight import _jpeg_dimensions

MAX_PAIRS = 250


def _write_once(path, payload):
    with path.open("xb") as handle:
        handle.write(payload)


def _json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+"\n").encode("utf-8")


def _validate_pair_count(pairs):
    if type(pairs) is not int or not 1 <= pairs <= MAX_PAIRS:
        raise ValueError("pair count outside supported range")


def _check_camera_pair(left, right):
    if left is right or left.role != LEFT or right.role != RIGHT:
        raise ValueError("distinct fixed left/right roles required")
    identities = (_device_id(left.expected_device_id), _device_id(right.expected_device_id))
    if identities[0] == identities[1]:
        raise ValueError("distinct explicit device identities required")
    return dict(zip(ROLES, identities))


def _validate_frame(frame, role, identity, previous_receive):
    if not isinstance(frame, UnifiedFrame) or frame.role != role or frame.device_id != identity:
        raise ValueError("unexpected frame identity or role")
    if frame.backend != "sscma_stock" or frame.transport != "serial":
        raise ValueError("not a stock serial frame")
    request, receive = frame.request_monotonic_ns, frame.receive_monotonic_ns
    if (type(request) is not int or type(receive) is not int
            or not 0 <= request <= receive < 2**63
            or (previous_receive is not None and request < previous_receive)):
        raise ValueError("overlapping or invalid host timing")
    if (type(frame.attempts) is not int or frame.attempts != 1
            or type(frame.timeout_count) is not int or frame.timeout_count != 0
            or frame.recovered is not False):
        raise ValueError("unexpected retry metadata for finite stock adapter")
    size = _jpeg_dimensions(frame.jpeg)
    if size is None or size != (frame.width, frame.height):
        raise ValueError("unverified JPEG dimensions")
    return receive


def _frame_row(frame, filename):
    # The original report retained provenance and inference/performance metadata.
    return {"role":frame.role,"device_id":frame.device_id,"file":filename,
            "sha256":frame.sha256,"width":frame.width,"height":frame.height,
            "request_monotonic_ns":frame.request_monotonic_ns,
            "receive_monotonic_ns":frame.receive_monotonic_ns,
            "boxes":list(frame.inference),"perf":list(frame.perf),
            "attempts":frame.attempts,"timeout_count":frame.timeout_count,
            "recovered":frame.recovered,"recovery_health_state":frame.recovery_health_state,
            "retry_delays":list(frame.retry_delays)}


def capture_timed_pair(cameras, identities, pair_index, root, previous_receive, progress):
    """Preserve the original alternating serial order without overlapping INVOKEs.

    Record a validated frame immediately. A failure propagates to the report
    writer; never continue on a potentially retired serial connection.
    """
    order = ROLES if pair_index % 2 == 0 else ROLES[::-1]
    row = {"pair_id":pair_index + 1,"acquisition_mode":MODE,
           "order":list(order),"hardware_synchronized":False,
           "overlapping_invoke":False,"pair_success":False,"errors":{},"frames":[]}
    progress["row"] = row
    for role in order:
        progress["role"] = role
        frame = cameras[role].inference()
        previous_receive = _validate_frame(frame,role,identities[role],previous_receive)
        filename = f"pair-{pair_index+1:03d}-{role}.jpg"
        data = _frame_row(frame,filename)
        # Reject malformed or impractically large metadata before saving the frame.
        if len(_json_bytes(data)) > 16000:
            raise ValueError("frame metadata too large")
        _write_once(root/filename,frame.jpeg)
        row["frames"].append(data)
    first, second = row["frames"]
    row.update(pair_success=True,
               request_skew_ms=abs(first["request_monotonic_ns"]-second["request_monotonic_ns"])/1e6,
               receive_skew_ms=abs(first["receive_monotonic_ns"]-second["receive_monotonic_ns"])/1e6)
    return row, previous_receive


def _device_statistics(identities, pairs):
    # Only complete successful runs receive the original cumulative INVOKE fields.
    return [{"role":role,"device_id":identity,"invoke_attempts_total":pairs,
             "invoke_timeouts_total":0,"logical_invokes_total":pairs,
             "successful_invokes":pairs,"recovered_invokes":0,"unrecovered_invokes":0,
             "recovery_opportunities":0,"recovery_rate":0.0}
            for role,identity in identities.items()]


def write_evaluation_report(output_dir, left, right, pairs=5):
    """Run on two selected adapters; caller owns and closes them.

    The output directory must be new, inside a trusted private parent. A
    partially captured run is written with a distinct incomplete schema and
    filename. It is not accepted as a completed stock evaluation or calibration.
    """
    _validate_pair_count(pairs)
    identities = _check_camera_pair(left,right)
    root = Path(output_dir)
    root.mkdir(mode=0o700,parents=False,exist_ok=False)
    cameras = {LEFT:left,RIGHT:right}
    devices = [{"role":role,"device_id":identity} for role,identity in identities.items()]
    rows = []
    progress = {"role":None,"row":None}
    previous_receive = None
    try:
        # Validate both bindings before the first image, using the existing adapter.
        for role in ROLES:
            progress["role"] = role
            observed = cameras[role].identify()
            if (not isinstance(observed,dict) or observed.get("device_id") != identities[role]
                    or observed.get("role") != role or observed.get("transport") != "serial"):
                raise ValueError("invalid initial stock identity")
        for i in range(pairs):
            row, previous_receive = capture_timed_pair(cameras,identities,i,root,previous_receive,progress)
            rows.append(row)
        report = {"schema":"jocam-stock-evaluation-v2","created_at":datetime.now(timezone.utc).isoformat(),
                  "hardware_action":"NONE","camera_capture_performed":True,
                  "devices":devices,"health":[],"snapshots":[],"pairs":rows,
                  "device_statistics":_device_statistics(identities,pairs),
                  "statistics":{"successful_pairs":pairs,"failed_pairs":0,"pair_success_rate":1.0,
                                "acquisition_mode":MODE},
                  "timing":{"not_hardware_synchronized":True,"hardware_synchronized":False,
                            "overlapping_invoke":False}}
        summarize_evaluation(report)
        payload = _json_bytes(report)
        if len(payload) > 2_000_000:  # Existing offline checker report limit.
            raise ValueError("report exceeds calibration reader bound")
    except (JoCamError, ValueError, TypeError, OSError) as exc:
        # No guesses about physical INVOKE/retry counts when an adapter error
        # can occur before or after a transaction. Preserve already verified data.
        partial = {"schema":"jocam-stock-incomplete-v1","requested_pairs":pairs,
                   "completed_pairs":len(rows),"pairs":rows,
                   "interrupted_pair":{"role":progress["role"],
                       "frames":progress["row"]["frames"] if progress["row"] is not None
                                and progress["row"] not in rows else [],
                       "error_type":type(exc).__name__},
                   "hardware_synchronized":False,"hardware_control":False}
        target = root/"jocam-partial.json"
        _write_once(target,_json_bytes(partial))
        return target
    target = root/"jocam-report.json"
    _write_once(target,payload)
    return target


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture",action="store_true",help="explicit local camera-capture opt-in")
    parser.add_argument("--left-port",required=True)
    parser.add_argument("--right-port",required=True)
    parser.add_argument("--left-id",required=True)
    parser.add_argument("--right-id",required=True)
    parser.add_argument("--output",type=Path,required=True,help="new private directory")
    parser.add_argument("--pairs",type=int,default=5)
    args=parser.parse_args(argv)
    if not args.capture:
        print("No capture: explicit --capture required.",file=sys.stderr)
        return 2
    try:
        _validate_pair_count(args.pairs)
        ports = [_port(p) for p in (args.left_port,args.right_port)]
        # Linux by-id links may name the same character device as a tty path.
        normalized = [str(Path(p).resolve()) if p.startswith("/") else p.casefold() for p in ports]
        if normalized[0] == normalized[1] or _device_id(args.left_id) == _device_id(args.right_id):
            raise ValueError("distinct camera ports and identities required")
        if args.output.exists() or args.output.is_symlink() or not args.output.parent.is_dir():
            raise ValueError("new output directory required")
        with ExitStack() as stack:
            left_transport = SSCMASerialTransport(ports[0])
            stack.callback(left_transport.close)
            right_transport = SSCMASerialTransport(ports[1])
            stack.callback(right_transport.close)
            out = write_evaluation_report(args.output,
                StockKiCamTransport(left_transport,args.left_id,LEFT),
                StockKiCamTransport(right_transport,args.right_id,RIGHT),args.pairs)
        print(out.name)
        return 0 if out.name == "jocam-report.json" else 2
    except (OSError, JoCamError, ValueError):
        print("Stock evaluation unavailable or incomplete; check private local output.",file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
