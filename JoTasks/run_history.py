"""Read numeric pytest summaries without returning raw test output."""
import argparse
import json
import math
from pathlib import Path
import re

MAX_LOG = 2 * 1024 * 1024
MAX_LINE = 256
COUNT = re.compile(r"([0-9]+) (passed|failed|errors?|skipped|warnings?)")
DURATION = re.compile(r"([0-9]+(?:\.[0-9]+)?)s(?: \((?:[0-9]+ days?, )?[0-9]+:[0-5][0-9]:[0-5][0-9]\))?")
FIELDS = ("passed", "failed", "errors", "skipped")
SGR = re.compile(r"\x1b\[[0-9;:]*m")


def _last_pytest_summary(result):
    if not isinstance(result, str) or len(result) > MAX_LOG:
        return None
    matched = None
    for line in result.splitlines():
        # Normalize only terminal text styling; never interpret cursor commands.
        candidate = SGR.sub("", line).strip().strip("=").strip()
        head, sep, elapsed = candidate.rpartition(" in ")
        if sep and head == "no tests ran":
            matched = None
        elif sep and re.match(r"[0-9]+ [A-Za-z]+", head):
            # Keep the last summary-shaped record even if unsupported: do not
            # silently fall back to a preceding valid/green summary.
            matched = (head, elapsed) if len(candidate) <= MAX_LINE else None
    return matched


def _summary_values(result):
    m = _last_pytest_summary(result)
    if m is None:
        return None
    head, elapsed = m
    duration = DURATION.fullmatch(elapsed)
    if duration is None:
        return None
    seconds = float(duration.group(1))
    if not math.isfinite(seconds) or not 0 <= seconds <= 86400:
        return None
    counts = dict.fromkeys(FIELDS, 0)
    pieces = []
    seen = set()
    for part in head.split(", "):
        match = COUNT.fullmatch(part)
        if match is None:
            return None
        number, kind = match.groups()
        key = "errors" if kind in ("error", "errors") else "warnings" if kind in ("warning", "warnings") else kind
        if key in seen or len(number) > 7 or int(number) > 1_000_000:
            return None
        seen.add(key)
        if key != "warnings":
            counts[key] = int(number)
            pieces.append(f"{int(number)} {kind}")
    if not sum(counts.values()):
        return None
    return {**counts, "duration_ms": round(seconds * 1000)}, ", ".join(pieces) + " in " + duration.group(1) + "s"


def sanitized_pytest_summary(result):
    """Only numeric pytest outcome counts and duration; never raw output."""
    value = _summary_values(result)
    return value[1] if value is not None else ""


def parse_result(result):
    value = _summary_values(result)
    return value[0] if value is not None else dict.fromkeys((*FIELDS, "duration_ms"))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Extract numeric counts from a saved pytest log")
    parser.add_argument("log", type=Path, help="trusted local text copy from a single test run")
    args = parser.parse_args(argv)
    result = ""
    try:
        if not args.log.is_file():
            raise ValueError("LOG_UNAVAILABLE")
        with args.log.open("rb") as stream:
            raw = stream.read(MAX_LOG + 1)
        if len(raw) > MAX_LOG:
            raise ValueError("LOG_SIZE")
        result = raw.decode("utf-8")
    except (OSError, ValueError):
        pass
    metrics = parse_result(result)
    # This is parsing, not proof of test execution or a successful exit.
    print(json.dumps({"metrics": metrics, "summary": sanitized_pytest_summary(result)}))
    return 0 if metrics["passed"] is not None else 2


if __name__ == "__main__":
    raise SystemExit(main())
