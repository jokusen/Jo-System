"""Operator-authorized, bounded PR44 read-only event classification.

The original and second attempt remain claimed. A separate one-time,
operator-approved classification has a new marker, not a reset.
The unchanged Codex launch still fails closed on forbidden JSONL items.
No credential, raw stdout/stderr, event payload or prompt is retained.
"""
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

import codex_native
import codex_provider
import host_acceptance_pr44 as host

PRIOR_HEAD = "d6b4766148edeaaee34d3d57c4db899e0d0cc450"
DIAGNOSTIC_MARKER = "pr44-tool-event-diagnostic.started"
CLASSIFICATION_MARKER = "pr44-event-classification.started"
AUTH_FLAG = "--authorized-tool-event-diagnostic-once"
CLASSIFICATION_FLAG = "--authorized-third-classification-once"


def claim_diagnostic(*, classification=False):
    state = Path.home()/".local"/"state"/"jotasks-host-acceptance"
    try:
        info = state.lstat()
        host.guard(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                   and stat.S_IMODE(info.st_mode) == 0o700,
                   "UNTRUSTED_MARKER_DIRECTORY")
        prior = state/("pr44-"+PRIOR_HEAD+".started")
        prior_info = prior.lstat()
        host.guard(stat.S_ISREG(prior_info.st_mode)
                   and prior_info.st_uid == os.getuid()
                   and stat.S_IMODE(prior_info.st_mode) == 0o600,
                   "PRIOR_ATTEMPT_MARKER_NOT_VERIFIED")
        if classification:
            # The second host diagnosis has already completed. A new grant
            # must not reuse or delete either earlier one-shot marker.
            second = (state/DIAGNOSTIC_MARKER).lstat()
            host.guard(stat.S_ISREG(second.st_mode)
                       and second.st_uid == os.getuid()
                       and stat.S_IMODE(second.st_mode) == 0o600,
                       "SECOND_ATTEMPT_MARKER_NOT_VERIFIED")
        marker = CLASSIFICATION_MARKER if classification else DIAGNOSTIC_MARKER
        fd = os.open(state/marker,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    except FileExistsError:
        raise host.Stop("DIAGNOSTIC_ALREADY_ATTEMPTED") from None
    except OSError:
        raise host.Stop("DIAGNOSTIC_MARKER_NOT_VERIFIED") from None
    try:
        os.write(fd, b"One authorized bounded read-only event classification claimed.\n")
        os.fsync(fd)
    finally:
        os.close(fd)
    print("CLASSIFICATION_ONE_SHOT_CLAIMED" if classification
          else "DIAGNOSTIC_ONE_SHOT_CLAIMED",flush=True)


def diagnose(argv):
    host.guard(len(argv) == 3 and argv[2] in (AUTH_FLAG, CLASSIFICATION_FLAG),
               "EXPLICIT_DIAGNOSTIC_FLAG_REQUIRED")
    classification = argv[2] == CLASSIFICATION_FLAG
    head = argv[1]
    host.verify_checkout(head)
    # No native chmod, package mutation, service touch or model retry fallback.
    cli = shutil.which("codex")
    host.guard(bool(cli), "CLI_MISSING")
    real = Path(cli).resolve(strict=True)
    target,kind=codex_native.select(real)
    host.guard(kind == "NPM_NATIVE", "NATIVE_SELECTION_REJECTED")
    print("NATIVE_SELECT_OK",flush=True)
    host.check_native_version(target)
    claim_diagnostic(classification=classification)
    with tempfile.TemporaryDirectory(prefix="jotasks-tool-event-diagnostic-") as root:
        os.chmod(root, 0o700)
        receipt=codex_provider.run_readonly_probe(
            cli_path=real,scratch_root=Path(root),timeout_seconds=60)
    safe_fields=("status","reason","launch_kind","child_exit_class",
                 "forbidden_item_class","stdout_bytes","stderr_bytes",
                 "jsonl_events","input_tokens","cached_input_tokens","output_tokens")
    safe={field:getattr(receipt,field) for field in safe_fields}
    print("DIAGNOSTIC_RECEIPT",json.dumps(safe,sort_keys=True),flush=True)
    if receipt.reason == "TOOL_EVENT_FORBIDDEN":
        print("DIAGNOSTIC_GUARD_BLOCKED",flush=True)
    elif receipt.status == "SUCCEEDED":
        print("DIAGNOSTIC_VERIFIED_NO_TOOL_EVENT",flush=True)
    else:
        print("DIAGNOSTIC_INCONCLUSIVE",flush=True)


if __name__ == "__main__":
    try:
        diagnose(sys.argv)
    except (host.Stop,OSError,ValueError,TypeError) as exc:
        if isinstance(exc,host.Stop):
            reason=str(exc)
        else:
            reason=type(exc).__name__
        print("STOP:",reason)
        sys.exit(1)
