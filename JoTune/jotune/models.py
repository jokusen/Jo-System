from dataclasses import dataclass, asdict
from typing import Optional

@dataclass
class MeasurementSummary:
    title: str
    uuid: str
    start_freq: float = 0.0
    end_freq: float = 0.0
    sample_rate: float = 0.0
    time_of_ir_peak_seconds: Optional[float] = None
    inverted: bool = False
    notes: str = ""

@dataclass
class FrequencyResponse:
    frequency_hz: object
    magnitude_db: object
    phase_deg: Optional[object] = None
    smoothing: Optional[str] = None

@dataclass
class PEQSuggestion:
    frequency_hz: float
    gain_db: float
    q: float
    reason: str
    confidence: str

@dataclass
class AnalysisResult:
    measurement_title: str
    role: str
    median_level_db: float
    peak_to_peak_db: float
    peq: list
    warnings: list

    def to_dict(self):
        d = asdict(self)
        d["peq"] = [asdict(x) if hasattr(x, "__dataclass_fields__") else x for x in self.peq]
        return d


def validate_response(fr):
    import numpy as np
    f = np.asarray(fr.frequency_hz, dtype=float)
    m = np.asarray(fr.magnitude_db, dtype=float)
    if (f.ndim != 1 or not 2 <= len(f) <= 12000 or m.shape != f.shape
            or not np.all(np.isfinite(f)) or not np.all(np.isfinite(m))
            or not np.all((f > 0) & (f <= 1000000))
            or not np.all(np.diff(f) > 0) or not np.all(np.abs(m) <= 1000)):
        raise ValueError("Ungültige Frequenzgangdaten")
    if fr.phase_deg is not None:
        phase = np.asarray(fr.phase_deg, dtype=float)
        if phase.shape != f.shape or not np.all(np.isfinite(phase)):
            raise ValueError("Ungültige Phasendaten")
    return f, m
