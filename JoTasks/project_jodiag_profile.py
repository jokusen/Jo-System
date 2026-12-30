# SPDX-License-Identifier: EUPL-1.2
"""Pinned public JoDiag source-only result review; no production dispatch.

The original plan/receipt validation is preserved. The portable review
policy is intentionally distinct from the protected private owner/launcher.
A matching worker reply is not execution, containment, or authority.
"""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import random
import sys

from . import project_source_tree as regression
from .project_host_evidence import unique
from .work_source_preflight import read_file

PROFILE = "jodiag-offline-development-v1"
SCHEMA = "josystem.offline-handoff.v1"
SOURCE_HEAD = "5011e7216c88fb8cab56f7c2d2cf878d617a80ce"
SOURCE_DIGEST = "f19e79f0a4143a514c8829a023c66979b3cddfc9f84f12f32ba3fd66248d0de4"
SOURCE_FINGERPRINT = "ed9b43e40f384af82f2839078a7d5b1ffb53698a77ebe57fb5f89489d7c260d4"
FILE_COUNT = 253
MAX_SOURCE = 4*1024*1024
MAX_PLAN = 4096
MAX_REPLY = 512*1024
MAX_CASES = 64
LIMITS = (20, 1024*1024*1024, 64, 60)  # CPU%, memory bytes, tasks, seconds
CHECKS = frozenset(("sample_count","extrema","quality_oracle","combined_faults","protocol_rejection"))
AXES = {"protocol":("6","7"),"responders":(2,3),"supply":("normal","low"),
        "temperature":("normal","biased"),"communication":("ok","missing","negative"),
        "reference":("available","missing","conflicting"),"speed":("idle","raised"),"rf":("received","gap")}
MUTATIONS = ("none","wrong_pid","duplicate","truncated","foreign","pending")
PUBLIC_REVIEW = "jodiag-offline-review-public-v1"

def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",",":"), allow_nan=False).encode()

def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()

def hexstr(value, length):
    return type(value) is str and re.fullmatch("[0-9a-f]{"+str(length)+"}", value) is not None

def decode(raw, limit):
    if type(raw) is not bytes or not 0 < len(raw) <= limit:
        raise ValueError("MESSAGE_SIZE")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                      parse_constant=_reject_constant)

def _reject_constant(_):
    raise ValueError("NONFINITE_JSON")

@dataclass(frozen=True)
class Snapshot:
    root: Path
    device: int
    inode: int

    @classmethod
    def inspect(cls, root):
        root = Path(root)
        if not root.is_absolute() or root.resolve(strict=True) != root:
            raise ValueError("SOURCE_PATH")
        info = root.stat()
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError("SOURCE_CUSTODY")
        if regression.tree_digest(root, FILE_COUNT, MAX_SOURCE) != SOURCE_DIGEST:
            raise ValueError("SOURCE_DIGEST")
        if not os.path.samestat(info, root.stat()):
            raise ValueError("SOURCE_CHANGED")
        return cls(root, info.st_dev, info.st_ino)

    def policy(self):
        if self.inspect(self.root) != self:
            raise ValueError("SOURCE_CHANGED")
        return digest([PUBLIC_REVIEW, PROFILE, SOURCE_HEAD, SOURCE_DIGEST, SOURCE_FINGERPRINT,
                       str(self.root), self.device, self.inode,
                       LIMITS, MAX_PLAN, MAX_REPLY, MAX_CASES, list(AXES.items()), MUTATIONS, sorted(CHECKS)])

def plan(raw, request):
    p = decode(raw, MAX_PLAN)
    if (type(p) is not dict or set(p) != {"schema","profile","request","revision","state","seeds"}
            or p["schema"] != SCHEMA or p["profile"] != PROFILE
            or not hexstr(request,32) or p["request"] != request
            or p["revision"] != SOURCE_FINGERPRINT or not hexstr(p["state"],64)
            or type(p["seeds"]) is not list or not 1 <= len(p["seeds"]) <= MAX_CASES
            or any(type(s) is not int or not 128 <= s < 2**32 for s in p["seeds"])
            or len(set(p["seeds"])) != len(p["seeds"])):
        raise ValueError("PLAN_SCOPE")
    return p

def expected_case(seed):
    if type(seed) is not int or not 128<=seed<2**32:
        raise ValueError("SEED")
    rng=random.Random(seed)
    c={key:rng.choice(values) for key,values in AXES.items()}
    return {"seed":seed,"config":c,"values":[rng.choice((None,0,1,10,11,20,21,30)) for _ in range(24)],
            "mutation":rng.choice(MUTATIONS)}

def review_reply(snapshot, plan_raw, reply_raw, request, expected_policy):
    """Independent structural/source review. Never an import or launch grant."""
    if (type(snapshot) is not Snapshot or not hexstr(expected_policy,64)
            or snapshot.policy() != expected_policy):
        raise ValueError("POLICY_CHANGED")
    p = plan(plan_raw, request)
    r = decode(reply_raw, MAX_REPLY)
    if (type(r) is not dict or set(r) != {"schema","plan_sha256","request","revision","rows","kind","hardware_access"}
            or r["schema"] != SCHEMA or r["plan_sha256"] != digest(p)
            or r["request"] != request or r["revision"] != SOURCE_FINGERPRINT
            or r["kind"] != "simulation" or r["hardware_access"] is not False
            or type(r["rows"]) is not list or len(r["rows"]) != len(p["seeds"])):
        raise ValueError("REPLY_SCOPE")
    for seed, row in zip(p["seeds"], r["rows"]):
        fields={"scenario","kind","hardware_access","passed","configuration","configuration_sha256","checks"}
        if (type(row) is not dict or set(row) not in (fields,fields|{"error"})
                or row["scenario"] != f"explore_seed_{seed:08d}" or row["kind"] != "simulation"
                or row["hardware_access"] is not False or type(row["passed"]) is not bool
                or type(row["configuration"]) is not dict or encode(row["configuration"]) != encode(expected_case(seed))
                or row["configuration_sha256"] != digest(row["configuration"])
                or type(row["checks"]) is not dict or any(type(v) is not bool for v in row["checks"].values())):
            raise ValueError("CASE_SCOPE")
        if "error" in row:
            if row["passed"] or row["checks"] or type(row["error"]) is not str or not 0<len(row["error"])<=4096:
                raise ValueError("EXCEPTION_SCOPE")
        elif set(row["checks"]) != CHECKS or row["passed"] != all(row["checks"].values()):
            raise ValueError("CHECK_SCOPE")
    if snapshot.policy() != expected_policy:
        raise ValueError("POLICY_CHANGED")
    return {"mode":"review_only","profile":PROFILE,"review_contract":PUBLIC_REVIEW,
            "policy":expected_policy,
            "request":request,"plan_sha256":digest(p),"reply_sha256":digest(r),
            "reported_cases":len(r["rows"]),"reported_passed":sum(x["passed"] for x in r["rows"]),
            "authorizes_execution":False,"import_performed":False,"execution_verified":False,
            "hardware_access_verified":False,"functional_correctness_verified":False}

def main(argv=None):
    """Read an explicit source/plan/reply snapshot, without executing anything."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="verify exact public source and print review policy")
    inspect.add_argument("source", type=Path)
    review = sub.add_parser("review", help="structurally validate a synthetic receipt")
    review.add_argument("source", type=Path)
    review.add_argument("--plan", type=Path, required=True)
    review.add_argument("--reply", type=Path, required=True)
    review.add_argument("--request", required=True)
    review.add_argument("--expected-policy", required=True)
    args = parser.parse_args(argv)
    try:
        snapshot = Snapshot.inspect(args.source)
        if args.command == "inspect":
            result = {"mode":"review_only","review_contract":PUBLIC_REVIEW,
                      "source_head":SOURCE_HEAD,"source_digest":SOURCE_DIGEST,
                      "revision":SOURCE_FINGERPRINT,"policy":snapshot.policy(),
                      "authorizes_execution":False,"execution_verified":False}
        else:
            result = review_reply(snapshot, read_file(args.plan, MAX_PLAN),
                                  read_file(args.reply, MAX_REPLY),
                                  args.request, args.expected_policy)
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        print("Source or receipt review rejected; no action taken.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
