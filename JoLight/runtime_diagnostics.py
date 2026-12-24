"""Read-only analysis of a local camera diagnostic text file."""
from __future__ import annotations

import re
from typing import Any

_JPEG_WARNING = re.compile(r"Corrupt JPEG data:\s*(\d+)\s+extraneous bytes", re.IGNORECASE)
_MSMF_WARNING = re.compile(r"VIDEOIO\(MSMF\).*can't be used to capture by index", re.IGNORECASE)


def analyze_runtime_text(text: str) -> dict[str,Any]:
    jpeg=[int(match.group(1)) for match in _JPEG_WARNING.finditer(str(text))]
    return {
        "native_jpeg_warnings":len(jpeg),
        "native_jpeg_extraneous_bytes_total":sum(jpeg),
        "native_jpeg_extraneous_bytes_max":max(jpeg,default=0),
        "msmf_camera_index_warnings":len(_MSMF_WARNING.findall(str(text))),
    }


def main() -> None:
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Count known native camera warnings in an existing local log.")
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    limit = 2 * 1024 * 1024
    try:
        if not args.log.is_file():
            raise ValueError("a regular log file is required")
        with args.log.open("rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("log exceeds 2 MiB; provide a smaller local copy")
        summary = analyze_runtime_text(raw.decode("utf-8", "replace"))
    except (OSError, ValueError):
        parser.error("could not analyze log: use a readable regular file of at most 2 MiB with valid warning counts")
    summary["input_bytes"] = len(raw)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
