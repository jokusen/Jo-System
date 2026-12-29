import numpy as np
from .models import FrequencyResponse, validate_response


def load_frd(path):
    f, mag, phase = [], [], []
    complete_phase = True
    with open(path, "rb") as fh:
        raw = fh.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("Frequenzgangdatei zu groß")
    for number, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith(("*", "#", ";")):
            continue
        parts = s.replace(",", ".").split()
        if len(parts) not in (2, 3):
            raise ValueError(f"Ungültige Datenzeile {number}")
        try:
            row = [float(part) for part in parts]
        except ValueError as exc:
            raise ValueError(f"Ungültige Datenzeile {number}") from exc
        if not np.all(np.isfinite(row)):
            raise ValueError(f"Ungültige Datenzeile {number}")
        f.append(row[0])
        mag.append(row[1])
        if len(row) == 3:
            phase.append(row[2])
        else:
            complete_phase = False
        if len(f) > 12000:
            raise ValueError("Zu viele Frequenzgangpunkte")
    fr = FrequencyResponse(np.array(f), np.array(mag),
                           np.array(phase) if complete_phase else None, "Datei")
    validate_response(fr)
    return fr
