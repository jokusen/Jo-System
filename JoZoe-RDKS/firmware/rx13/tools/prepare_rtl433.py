#!/usr/bin/env python3
"""Apply the original RX13 observer patch to the exact pinned dependency.

Source-only, no network/device/upload. Refuses unexpected or partly patched
files; rerunning on the exact patched files is a no-op.
"""
import argparse
import hashlib
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/rtl433-9882050-rx11-observers.patch"
PRE = {
    "src/rtl_433_ESP.cpp": "d911692c16eae86642a0a8a79ecf77fa89a863954d21d9e734e07254cbeeb77e",
    "src/signalDecoder.cpp": "01c8ebdd96ef3d28c4e6e2636208f1fdf9c61fb559444648e82bfe70dea4d512",
}
POST = {
    "src/rtl_433_ESP.cpp": "ce38b74923773e6f880a99977a9cc1cfe3e222a06074c094ee32c8e2c391abc7",
    "src/signalDecoder.cpp": "e13548fa94bf527344b064351d23096d22c490d68028f8eb88a8f322c620adc9",
}

def hashes(dependency):
    observed = {}
    for rel in PRE:
        p = dependency / rel
        if p.is_symlink() or p.parent.is_symlink() or not p.is_file():
            raise ValueError("Unexpected dependency source")
        with p.open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Unexpected dependency source size")
        observed[rel] = hashlib.sha256(raw).hexdigest()
    return observed

def prepare(dependency):
    dependency = Path(dependency)
    if dependency.is_symlink() or not dependency.is_dir():
        raise ValueError("Select the pinned dependency directory")
    dependency = dependency.resolve()
    observed = hashes(dependency)
    if observed == POST:
        return "ALREADY_PATCHED"
    if observed != PRE:
        raise ValueError("Expected exact unmodified v0.5.1 source")
    subprocess.run(["git", "apply", "--no-index", "--check", str(PATCH)],
                   cwd=dependency, check=True, timeout=30)
    subprocess.run(["git", "apply", "--no-index", str(PATCH)],
                   cwd=dependency, check=True, timeout=30)
    if hashes(dependency) != POST:
        raise ValueError("Patched source mismatch")
    return "PATCHED"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dependency", type=Path)
    print(prepare(parser.parse_args().dependency))

if __name__ == "__main__":
    main()
