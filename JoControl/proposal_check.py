"""Validate a locally supplied proposal; never launch or approve anything."""
import argparse
import json
import sys

from .software_change_contract import ContractRejected, MAX_JSON_BYTES, validate_proposal


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, help="independently established owner/repository")
    parser.add_argument("--base-sha", required=True, help="independently established exact base commit")
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.buffer.read(MAX_JSON_BYTES + 1)
        if not 0 < len(raw) <= MAX_JSON_BYTES:
            raise ValueError("input size")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                          parse_constant=_invalid_constant)
        result = validate_proposal(data, expected_repository=args.repository,
                                   expected_base_sha=args.base_sha)
    except ContractRejected as exc:
        print(json.dumps({"decision": "REJECTED", "reason": exc.code}))
        return 2
    except (OSError, ValueError, RecursionError, OverflowError):
        print(json.dumps({"decision": "REJECTED", "reason": "INPUT_INVALID"}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
