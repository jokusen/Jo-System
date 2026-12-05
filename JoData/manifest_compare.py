"""Compare two in-memory checksum manifests. No file or drive access."""
import re

_SHA256 = re.compile(r"[0-9a-f]{64}")


def compare(expected: dict[str, str], observed: dict[str, str]) -> dict[str, list[str]]:
    """Return labels grouped by equality, absence, difference or surplus."""
    for manifest in (expected, observed):
        if not isinstance(manifest, dict):
            raise ValueError("manifest must be a mapping")
        for label, digest in manifest.items():
            if not isinstance(label, str) or not label or not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                raise ValueError("invalid label or lowercase SHA-256")
    common = expected.keys() & observed.keys()
    return {
        "matching": sorted(label for label in common if expected[label] == observed[label]),
        "mismatched": sorted(label for label in common if expected[label] != observed[label]),
        "missing": sorted(expected.keys() - observed.keys()),
        "extra": sorted(observed.keys() - expected.keys()),
    }
