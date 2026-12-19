"""Run the JoData manifest comparison with invented labels and values."""

import json
from hashlib import sha256

from .manifest_compare import compare


def main() -> None:
    original = sha256(b"synthetic original").hexdigest()
    changed = sha256(b"synthetic changed").hexdigest()
    expected = {
        "beispiel-identisch": original,
        "beispiel-geaendert": original,
        "beispiel-fehlt": original,
    }
    observed = {
        "beispiel-identisch": original,
        "beispiel-geaendert": changed,
        "beispiel-zusaetzlich": changed,
    }
    print(json.dumps(compare(expected, observed), indent=2))


if __name__ == "__main__":
    main()
