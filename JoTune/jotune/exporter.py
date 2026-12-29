import json
import os
from pathlib import Path


def export_result(path, result, setup_name):
    payload = {
        "format": "JoTune setting proposal",
        "version": 1,
        "setup": setup_name,
        "result": result.to_dict(),
        "pa2_write_enabled": False,
        "note": "V0.1 ist nur lesend. Werte vor dem Übertragen kontrollieren und danach erneut messen."
    }
    encoded = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(encoded + "\n")
