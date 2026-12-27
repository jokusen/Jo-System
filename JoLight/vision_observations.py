"""Deterministic, hardware-independent camera observations for VisionLab 2.

The engine consumes caller-owned RGB frames.  It neither opens a camera nor
controls a fixture.  Results are evidence only and deliberately have no
Fixture Knowledge persistence or promotion hook.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import math
from typing import Any, Iterable, Mapping
from types import MappingProxyType

try:  # Vision observations remain importable without the optional camera stack.
    import cv2  # type: ignore
except Exception:  # pragma: no cover - exercised by subprocess import contract test
    cv2 = None
import numpy as np


SCHEMA_VERSION = 1
ALGORITHM_ID = "jolight.vision-observations.p0/v1"


class ObservationError(ValueError):
    pass


class ObservationStatus(str, Enum):
    OBSERVED = "observed"
    NO_RESPONSE = "no_response"
    UNCLEAR = "unclear"
    INVALID_REFERENCE = "invalid_reference"


class ObservationKind(str, Enum):
    EMITTER = "emitter_on_off"
    BRIGHTNESS = "relative_brightness"
    COLOR = "dominant_color"
    ACTIVE_ROI = "active_roi"
    MOVEMENT = "movement"
    EFFECT = "effect_change"
    TEXTURE = "texture_change"
    ROTATION = "rotation"
    FLICKER = "flicker_strobe"


def _text(value: Any, name: str) -> str:
    result = str(value).strip() if value is not None else ""
    if not result:
        raise ObservationError(f"{name} must not be empty")
    return result


def _frame(value: Any) -> np.ndarray:
    result = np.asarray(value)
    if result.ndim != 3 or result.shape[2] != 3 or min(result.shape[:2]) < 2:
        raise ObservationError("frame must have shape (height, width, 3)")
    if not np.issubdtype(result.dtype, np.number) or not np.isfinite(result).all():
        raise ObservationError("frame must contain finite numeric RGB values")
    if result.dtype == np.uint8:
        scale = 255.0
    elif result.dtype == np.uint16:
        scale = 65535.0
    elif np.issubdtype(result.dtype, np.floating):
        if result.min(initial=0) < 0.0 or result.max(initial=0) > 1.0:
            raise ObservationError("floating-point frames must use the declared 0..1 range")
        scale = 1.0
    else:
        raise ObservationError("frame dtype must be uint8, uint16, or floating-point 0..1 RGB")
    return result.astype(np.float64) / scale


@dataclass(frozen=True, slots=True)
class CameraMetadata:
    exposure: float | None
    gain: float | None
    white_balance: tuple[float, float, float] | None
    mode: str
    measurement_locked: bool = False
    control_fingerprint: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", _text(self.mode, "mode"))
        if type(self.measurement_locked) is not bool:
            raise ObservationError("measurement_locked must be a boolean")
        if self.control_fingerprint is not None:
            object.__setattr__(self, "control_fingerprint",
                               _text(self.control_fingerprint, "control_fingerprint"))
        if self.white_balance is not None:
            if len(self.white_balance) != 3 or any(not math.isfinite(float(v)) or float(v) <= 0 for v in self.white_balance):
                raise ObservationError("white_balance must contain three positive finite values")
            object.__setattr__(self, "white_balance", tuple(float(v) for v in self.white_balance))
        for name in ("exposure", "gain"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(float(value)) or float(value) < 0):
                raise ObservationError(f"{name} must be finite and non-negative")
            if value is not None:
                object.__setattr__(self, name, float(value))

    @property
    def complete(self) -> bool:
        numeric = self.white_balance is not None
        locked = self.measurement_locked and self.control_fingerprint is not None
        return self.exposure is not None and self.gain is not None and (numeric or locked)

    def to_dict(self) -> dict[str, Any]:
        return {"exposure": self.exposure, "gain": self.gain,
                "white_balance": list(self.white_balance) if self.white_balance else None,
                "mode": self.mode, "measurement_locked": self.measurement_locked,
                "control_fingerprint": self.control_fingerprint}


@dataclass(frozen=True, slots=True)
class FrameSample:
    pixels: Any
    source_id: str
    captured_at: str
    camera_id: str
    generation_id: str
    metadata: CameraMetadata

    def __post_init__(self) -> None:
        for name in ("source_id", "captured_at", "camera_id", "generation_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "pixels", _frame(self.pixels))


@dataclass(frozen=True, slots=True)
class VisionReference:
    pixels: Any
    reference_id: str
    source_id: str
    captured_at: str
    camera_id: str
    generation_id: str
    metadata: CameraMetadata
    digest: str

    def __post_init__(self) -> None:
        pixels = _frame(self.pixels)
        # A normal owning ndarray can have writeability re-enabled by callers.
        # A view over immutable bytes cannot, so the digest-bound storage stays
        # immutable even after an attempted ``setflags(write=True)``.
        pixels = np.frombuffer(pixels.tobytes(), dtype=np.float64).reshape(pixels.shape)
        object.__setattr__(self, "pixels", pixels)
        for name in ("reference_id", "source_id", "captured_at", "camera_id", "generation_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if not self.metadata.complete:
            raise ObservationError("reference requires stable numeric or measurement-lock metadata")
        expected = hashlib.sha256(self.pixels.tobytes()).hexdigest()
        if self.digest != expected:
            raise ObservationError("reference digest does not match pixels")


@dataclass(frozen=True, slots=True)
class Observation:
    kind: ObservationKind
    status: ObservationStatus
    confidence: int
    value: Any
    metrics: Mapping[str, Any]
    reason_codes: tuple[str, ...]
    source_ids: tuple[str, ...]
    camera_id: str
    reference_id: str
    generation_id: str
    observed_at: str
    camera_metadata: Mapping[str, Any]
    schema_version: int = SCHEMA_VERSION
    algorithm_id: str = ALGORITHM_ID

    def __post_init__(self) -> None:
        if not 0 <= int(self.confidence) <= 10_000:
            raise ObservationError("confidence must be between 0 and 10000")
        object.__setattr__(self, "value", _freeze(self.value))
        object.__setattr__(self, "metrics", _freeze(self.metrics))
        object.__setattr__(self, "camera_metadata", _freeze(self.camera_metadata))

    def to_dict(self) -> dict[str, Any]:
        result = {field: _thaw(getattr(self, field)) for field in self.__dataclass_fields__}
        result["kind"] = self.kind.value
        result["status"] = self.status.value
        result["reason_codes"] = list(self.reason_codes)
        result["source_ids"] = list(self.source_ids)
        return result

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False)


def _freeze(value: Any) -> Any:
    """Take an immutable recursive snapshot of an evidence payload."""
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, np.generic):
        return value.item()
    return value


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


def prepare_reference(sample: FrameSample, reference_id: str) -> VisionReference:
    """Bind a dark/background image to camera, generation, mode and metadata."""
    if not sample.metadata.complete:
        raise ObservationError("reference requires stable numeric or measurement-lock metadata")
    digest = hashlib.sha256(sample.pixels.tobytes()).hexdigest()
    return VisionReference(sample.pixels.copy(), _text(reference_id, "reference_id"), sample.source_id,
                           sample.captured_at, sample.camera_id, sample.generation_id, sample.metadata, digest)


def _invalid_reason(reference: VisionReference, sample: FrameSample) -> str | None:
    if sample.camera_id != reference.camera_id:
        return "camera_identity_changed"
    if sample.generation_id != reference.generation_id:
        return "reference_generation_changed"
    if sample.pixels.shape != reference.pixels.shape or sample.metadata.mode != reference.metadata.mode:
        return "incompatible_frame_mode"
    if not sample.metadata.complete:
        return "required_camera_metadata_missing"
    if (reference.metadata.measurement_locked or sample.metadata.measurement_locked):
        if not (reference.metadata.measurement_locked and sample.metadata.measurement_locked):
            return "measurement_lock_changed"
        if reference.metadata.control_fingerprint != sample.metadata.control_fingerprint:
            return "measurement_lock_changed"
    return None


def _drift(reference: VisionReference, sample: FrameSample) -> tuple[bool, bool, list[str]]:
    old, new = reference.metadata, sample.metadata
    reasons: list[str] = []
    exposure = abs(float(new.exposure) - float(old.exposure)) > max(1e-9, abs(float(old.exposure)) * .01)
    gain = abs(float(new.gain) - float(old.gain)) > max(1e-9, abs(float(old.gain)) * .01)
    wb = (max(abs(a - b) / a for a, b in zip(old.white_balance, new.white_balance)) > .01
          if old.white_balance is not None and new.white_balance is not None else False)
    if exposure: reasons.append("exposure_drift")
    if gain: reasons.append("gain_drift")
    if wb: reasons.append("white_balance_drift")
    return exposure or gain, wb, reasons


def _luma(rgb: np.ndarray) -> np.ndarray:
    return rgb @ np.array([.2126, .7152, .0722])


def _component_coordinates(mask: np.ndarray) -> list[np.ndarray]:
    active = np.asarray(mask, dtype=bool)
    if not active.any():
        return []
    if cv2 is not None:
        count, labels = cv2.connectedComponents(active.astype(np.uint8), connectivity=8)
        if count <= 1:
            return []
        # Group all active coordinates by component label in one vectorized pass.
        # Avoid one full-frame ``labels == label`` scan per component: real
        # camera noise can contain thousands of tiny components at VGA/SVGA.
        ys, xs = np.nonzero(labels)
        component_labels = labels[ys, xs]
        order = np.argsort(component_labels, kind="stable")
        ordered_labels = component_labels[order]
        ordered_coords = np.column_stack((ys[order], xs[order]))
        split_at = np.flatnonzero(np.diff(ordered_labels)) + 1
        return [part for part in np.split(ordered_coords, split_at) if len(part)]

    # OpenCV is optional at import/runtime. Keep a deterministic 8-connected
    # fallback so dry-run and non-camera installations can still import/use it.
    h, w = active.shape
    seen = np.zeros_like(active, dtype=bool)
    components: list[np.ndarray] = []
    for start_y, start_x in zip(*np.nonzero(active)):
        if seen[start_y, start_x]:
            continue
        seen[start_y, start_x] = True
        stack = [(int(start_y), int(start_x))]
        coords: list[tuple[int, int]] = []
        while stack:
            y, x = stack.pop()
            coords.append((y, x))
            for ny in range(max(0, y-1), min(h, y+2)):
                for nx in range(max(0, x-1), min(w, x+2)):
                    if active[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
        components.append(np.asarray(coords, dtype=int))
    return components


def _largest_component_size(mask: np.ndarray) -> int:
    components = _component_coordinates(mask)
    return max((len(component) for component in components), default=0)


def _coordinate_axis(coords: np.ndarray) -> tuple[float | None, float]:
    if len(coords) < 2:
        return None, 0.0
    xy = coords[:, [1, 0]].astype(float)
    xy -= xy.mean(axis=0)
    covariance = xy.T @ xy / max(1, len(xy))
    values, vectors = np.linalg.eigh(covariance)
    order = np.argsort(values)
    major, minor = float(values[order[-1]]), float(values[order[-2]])
    if major <= 1e-9:
        return None, 0.0
    vector = vectors[:, order[-1]]
    angle = (math.degrees(math.atan2(float(vector[1]), float(vector[0]))) + 180) % 180
    strength = max(0.0, min(1.0, (major - minor) / major))
    return angle, strength


def _signed_fragment_rotation_evidence(positive: np.ndarray, negative: np.ndarray) -> tuple[bool, float | None, int, int, float, bool]:
    deltas: list[float] = []
    translation_vectors: list[np.ndarray] = []
    eligible = 0
    for component in _component_coordinates(positive | negative):
        pos = np.asarray([(y, x) for y, x in component if positive[y, x]], dtype=int)
        neg = np.asarray([(y, x) for y, x in component if negative[y, x]], dtype=int)
        pos_angle, pos_strength = _coordinate_axis(pos)
        neg_angle, neg_strength = _coordinate_axis(neg)
        if pos_angle is None or neg_angle is None or min(pos_strength, neg_strength) < .5:
            continue
        eligible += 1
        delta = min(abs(pos_angle-neg_angle), 180-abs(pos_angle-neg_angle))
        if delta >= 8:
            deltas.append(float(delta))
            pos_center = pos[:, [1, 0]].astype(float).mean(axis=0)
            neg_center = neg[:, [1, 0]].astype(float).mean(axis=0)
            translation_vectors.append(pos_center - neg_center)
    if len(deltas) < 3 or eligible < 3:
        return False, None, len(deltas), eligible, 0.0, False
    median = float(np.median(deltas))
    mad = float(np.median(np.abs(np.asarray(deltas) - median)))
    coherent = len(deltas) / eligible >= .6 and median >= 8 and mad <= 10
    translation_like = False
    if coherent and len(translation_vectors) >= 3:
        vectors = np.asarray(translation_vectors, dtype=float)
        median_vector = np.median(vectors, axis=0)
        residuals = np.linalg.norm(vectors - median_vector, axis=1)
        median_shift = float(np.linalg.norm(median_vector))
        consistent_share = float((residuals <= .5).mean())
        translation_like = (median_shift >= .5 and consistent_share >= .6
                            and float(np.median(residuals)) <= .5)
        if translation_like:
            coherent = False
    return coherent, median if coherent else None, len(deltas), eligible, mad, translation_like



def _common_center_rotation_evidence(reference_mask: np.ndarray, current_mask: np.ndarray,
                                     angle: float | None, *,
                                     reference_changed: np.ndarray | None = None,
                                     current_changed: np.ndarray | None = None) -> tuple[bool, float | None, int, int, float]:
    """Corroborate fragmented rotation with inferred centers and bounded spatial matching."""
    if not reference_mask.any() or not current_mask.any():
        return False, None, 0, 0, 0.0
    reference_components = _component_coordinates(reference_mask)
    current_components = _component_coordinates(current_mask)

    def changed_support(components: list[np.ndarray], changed: np.ndarray | None) -> list[np.ndarray]:
        if changed is None:
            return components
        selected_mask = np.zeros_like(changed, dtype=bool)
        for part in components:
            selected = part[changed[part[:, 0], part[:, 1]]]
            if len(selected):
                selected_mask[selected[:, 0], selected[:, 1]] = True
        # Removing stationary connector pixels can split one visible component
        # back into several genuinely changed islands.  Re-label that support
        # before center fitting so an unchanged bridge cannot synthesize one
        # giant moving fragment.
        return _component_coordinates(selected_mask)

    reference_components = changed_support(reference_components, reference_changed)
    current_components = changed_support(current_components, current_changed)
    # Coherence is judged against every changed island, including singleton
    # fragments.  Singletons are too small for reliable transform fitting but
    # they are still unmatched evidence and must count in the denominator.
    eligible = max(len(reference_components), len(current_components))

    def centers(components: list[np.ndarray]) -> np.ndarray:
        return np.asarray([[float(part[:, 1].mean()), float(part[:, 0].mean())]
                           for part in components], dtype=float)

    # Every changed island has a meaningful positional center and therefore
    # participates in transform matching.  Components with at least two pixels
    # remain the robust subset used to infer the common center, so unrelated
    # singleton noise cannot bias the transform fit while genuine singleton
    # fragments can still corroborate it.
    reference_fit = [part for part in reference_components if len(part) >= 2]
    current_fit = [part for part in current_components if len(part) >= 2]
    if min(len(reference_fit), len(current_fit)) < 3:
        return False, None, 0, eligible, 0.0

    reference_centers = centers(reference_components)
    current_centers = centers(current_components)
    reference_singletons = np.asarray([len(part) == 1 for part in reference_components], dtype=bool)
    current_singletons = np.asarray([len(part) == 1 for part in current_components], dtype=bool)
    reference_fit_centers = centers(reference_fit)
    current_fit_centers = centers(current_fit)
    diagonal = math.hypot(reference_mask.shape[0], reference_mask.shape[1])
    tolerance = max(2.5, min(8.0, diagonal * .02))
    cell_size = tolerance
    grid: dict[tuple[int, int], list[int]] = {}
    for index, point in enumerate(current_centers):
        key = (int(math.floor(point[0] / cell_size)), int(math.floor(point[1] / cell_size)))
        grid.setdefault(key, []).append(index)

    def match_for(signed_angle: float) -> tuple[int, list[float], int, int]:
        radians = math.radians(signed_angle)
        rotation = np.asarray([[math.cos(radians), -math.sin(radians)],
                               [math.sin(radians), math.cos(radians)]], dtype=float)
        system = np.eye(2) - rotation
        if abs(float(np.linalg.det(system))) < 1e-8:
            return 0, [], 0, 0
        translation = (current_fit_centers.mean(axis=0)
                       - reference_fit_centers.mean(axis=0) @ rotation.T)
        center = np.linalg.solve(system, translation)
        targets = (reference_centers - center) @ rotation.T + center
        available = np.ones(len(current_centers), dtype=bool)
        errors: list[float] = []
        singleton_matches = 0
        robust_matches = 0
        tolerance_sq = tolerance * tolerance
        for reference_index, target in enumerate(targets):
            cell_x = int(math.floor(target[0] / cell_size))
            cell_y = int(math.floor(target[1] / cell_size))
            best_index = -1
            best_sq = tolerance_sq
            for gx in range(cell_x - 1, cell_x + 2):
                for gy in range(cell_y - 1, cell_y + 2):
                    for index in grid.get((gx, gy), ()):
                        if not available[index]:
                            continue
                        delta = current_centers[index] - target
                        distance_sq = float(delta @ delta)
                        if distance_sq <= best_sq:
                            best_index, best_sq = index, distance_sq
            if best_index >= 0:
                available[best_index] = False
                errors.append(math.sqrt(best_sq))
                if reference_singletons[reference_index] and current_singletons[best_index]:
                    singleton_matches += 1
                elif not reference_singletons[reference_index] and not current_singletons[best_index]:
                    robust_matches += 1
        return len(errors), errors, singleton_matches, robust_matches

    singleton_eligible = max(int(reference_singletons.sum()), int(current_singletons.sum()))
    current_singleton_count = int(current_singletons.sum())
    frame_area = reference_mask.shape[0] * reference_mask.shape[1]
    singleton_clouds: list[np.ndarray] = []
    if reference_singletons.any():
        singleton_clouds.append(reference_centers[reference_singletons])
    if current_singletons.any():
        singleton_clouds.append(current_centers[current_singletons])
    if singleton_clouds:
        singleton_points = np.vstack(singleton_clouds)
        occupied_width = max(
            2.0 * tolerance,
            float(singleton_points[:, 0].max() - singleton_points[:, 0].min()) + 2.0 * tolerance,
        )
        occupied_height = max(
            2.0 * tolerance,
            float(singleton_points[:, 1].max() - singleton_points[:, 1].min()) + 2.0 * tolerance,
        )
        singleton_occupied_area = min(float(frame_area), occupied_width * occupied_height)
    else:
        singleton_occupied_area = float(frame_area)
    random_singleton_rate = (1.0 - math.exp(
        -current_singleton_count * math.pi * tolerance * tolerance / singleton_occupied_area)
        if singleton_eligible and singleton_occupied_area > 0.0 else 0.0)

    def transform_specific(matches: int, singleton_matches: int, robust_matches: int) -> bool:
        if robust_matches >= 3 and robust_matches / eligible >= .6:
            return True
        if singleton_eligible < 3 or singleton_matches < 3:
            return False
        observed_rate = singleton_matches / singleton_eligible
        standard_error = math.sqrt(
            random_singleton_rate * (1.0 - random_singleton_rate) / singleton_eligible)
        return (matches >= 3 and matches / eligible >= .6
                and observed_rate > random_singleton_rate + max(.10, 3.0 * standard_error))

    # Aggregate axial orientation can cancel for mixed-orientation gobos. Keep a
    # bounded deterministic fallback grid, but only pay for it when a supplied
    # aggregate angle fails to establish a coherent transform.
    fallback_candidates = (tuple(float(value) for value in range(10, 181, 5)) +
                           tuple(float(-value) for value in range(10, 181, 5)))
    if angle is not None and angle >= 8:
        candidates = (float(angle), -float(angle))
    else:
        candidates = fallback_candidates

    best_angle: float | None = None
    best_matches = 0
    best_errors: list[float] = []
    best_singleton_matches = 0
    best_robust_matches = 0
    for candidate in candidates:
        matches, errors, singleton_matches, robust_matches = match_for(candidate)
        median_error = float(np.median(errors)) if errors else float('inf')
        best_median = float(np.median(best_errors)) if best_errors else float('inf')
        if matches > best_matches or (matches == best_matches and median_error < best_median):
            best_angle, best_matches, best_errors = candidate, matches, errors
            best_singleton_matches, best_robust_matches = singleton_matches, robust_matches

    median_error = float(np.median(best_errors)) if best_errors else 0.0
    coherent = (best_matches >= 3 and best_matches / eligible >= .6
                and median_error <= tolerance
                and transform_specific(best_matches, best_singleton_matches, best_robust_matches))
    if not coherent and angle is not None and angle >= 8:
        for candidate in fallback_candidates:
            if candidate in candidates:
                continue
            matches, errors, singleton_matches, robust_matches = match_for(candidate)
            candidate_median = float(np.median(errors)) if errors else float('inf')
            best_median = float(np.median(best_errors)) if best_errors else float('inf')
            if matches > best_matches or (matches == best_matches and candidate_median < best_median):
                best_angle, best_matches, best_errors = candidate, matches, errors
                best_singleton_matches, best_robust_matches = singleton_matches, robust_matches
        median_error = float(np.median(best_errors)) if best_errors else 0.0
        coherent = (best_matches >= 3 and best_matches / eligible >= .6
                    and median_error <= tolerance
                    and transform_specific(best_matches, best_singleton_matches, best_robust_matches))
    if coherent:
        translation = current_fit_centers.mean(axis=0) - reference_fit_centers.mean(axis=0)
        targets = reference_centers + translation
        available = np.ones(len(current_centers), dtype=bool)
        translation_errors: list[float] = []
        tolerance_sq = tolerance * tolerance
        for target in targets:
            cell_x = int(math.floor(target[0] / cell_size))
            cell_y = int(math.floor(target[1] / cell_size))
            best_index = -1
            best_sq = tolerance_sq
            for gx in range(cell_x - 1, cell_x + 2):
                for gy in range(cell_y - 1, cell_y + 2):
                    for index in grid.get((gx, gy), ()):
                        if not available[index]:
                            continue
                        delta = current_centers[index] - target
                        distance_sq = float(delta @ delta)
                        if distance_sq <= best_sq:
                            best_index, best_sq = index, distance_sq
            if best_index >= 0:
                available[best_index] = False
                translation_errors.append(math.sqrt(best_sq))
        translation_matches = len(translation_errors)
        translation_median = (float(np.median(translation_errors))
                              if translation_errors else float('inf'))
        translation_degenerate = (translation_matches >= best_matches
                                  and translation_matches / eligible >= .6
                                  and translation_median <= median_error + 1e-9)
        if translation_degenerate:
            return False, None, best_matches, eligible, median_error
    reported = None if not coherent or best_angle is None else abs(float(best_angle))
    return coherent, reported, best_matches, eligible, median_error


def _translation_alignment_evidence(reference_mask: np.ndarray, current_mask: np.ndarray) -> tuple[bool, float, tuple[int, int]]:
    """Detect when the full visible projection is explained by one translation."""
    reference = np.asarray(reference_mask, dtype=bool)
    current = np.asarray(current_mask, dtype=bool)
    reference_count = int(reference.sum())
    current_count = int(current.sum())
    if not reference_count or not current_count:
        return False, 0.0, (0, 0)
    ref_y, ref_x = np.nonzero(reference)
    cur_y, cur_x = np.nonzero(current)
    centroid_dx = float(cur_x.mean() - ref_x.mean())
    centroid_dy = float(cur_y.mean() - ref_y.mean())
    if math.hypot(centroid_dx, centroid_dy) < .5:
        return False, 0.0, (0, 0)

    height, width = reference.shape
    best_score = 0.0
    best_shift = (0, 0)
    base_dx, base_dy = int(round(centroid_dx)), int(round(centroid_dy))

    def correlation_offsets(reference_projection: np.ndarray,
                            current_projection: np.ndarray) -> tuple[int, ...]:
        scores = np.correlate(current_projection.astype(float),
                              reference_projection.astype(float), mode="full")
        offsets = np.arange(-len(reference_projection) + 1, len(current_projection))
        order = np.argsort(scores, kind="stable")[::-1]
        return tuple(int(offsets[index]) for index in order[:8])

    candidate_dx = set(range(base_dx - 1, base_dx + 2))
    candidate_dy = set(range(base_dy - 1, base_dy + 2))
    candidate_dx.update(correlation_offsets(reference.sum(axis=0), current.sum(axis=0)))
    candidate_dy.update(correlation_offsets(reference.sum(axis=1), current.sum(axis=1)))
    for dy in sorted(candidate_dy):
        for dx in sorted(candidate_dx):
            if dx == 0 and dy == 0:
                continue
            src_y0, src_y1 = max(0, -dy), min(height, height - dy)
            src_x0, src_x1 = max(0, -dx), min(width, width - dx)
            if src_y0 >= src_y1 or src_x0 >= src_x1:
                continue
            dst_y0, dst_y1 = src_y0 + dy, src_y1 + dy
            dst_x0, dst_x1 = src_x0 + dx, src_x1 + dx
            surviving_reference = int(reference[src_y0:src_y1, src_x0:src_x1].sum())
            surviving_current = int(current[dst_y0:dst_y1, dst_x0:dst_x1].sum())
            overlap = int((reference[src_y0:src_y1, src_x0:src_x1]
                           & current[dst_y0:dst_y1, dst_x0:dst_x1]).sum())
            # Normalize only against support that could coexist inside the crop
            # on both sides.  Pixels entering or leaving through an image edge
            # have no in-frame counterpart and must not turn a pure translation
            # into apparent rotation evidence.
            denominator = max(surviving_reference, surviving_current)
            score = overlap / denominator if denominator else 0.0
            if score > best_score:
                best_score, best_shift = score, (dx, dy)
    return best_score >= .90, best_score, best_shift


def _changed_endpoint_support(positive: np.ndarray, negative: np.ndarray,
                              reference_active: np.ndarray, current_active: np.ndarray) -> tuple[bool, float, float]:
    """Require signed deltas to be actual old/new endpoint transitions."""
    positive_count = int(positive.sum())
    negative_count = int(negative.sum())
    appearing = current_active & ~reference_active
    disappearing = reference_active & ~current_active
    positive_ratio = (float((positive & appearing).sum()) / positive_count if positive_count else 0.0)
    negative_ratio = (float((negative & disappearing).sum()) / negative_count if negative_count else 0.0)
    supported = positive_count > 0 and negative_count > 0 and min(positive_ratio, negative_ratio) >= .5
    return supported, positive_ratio, negative_ratio


def _orientation_evidence(image: np.ndarray, mask: np.ndarray) -> tuple[float | None, float]:
    gray = _luma(image)
    gy, gx = np.gradient(gray)
    mag = np.hypot(gx, gy)
    selected = mag[mask]
    strong = selected > .04
    if strong.sum() < 4:
        return None, 0.0
    angles = np.arctan2(gy[mask][strong], gx[mask][strong])
    sin2 = float(np.sin(2*angles).mean())
    cos2 = float(np.cos(2*angles).mean())
    strength = float(math.hypot(sin2, cos2))
    orientation = (math.degrees(.5 * math.atan2(sin2, cos2)) + 180) % 180
    return orientation, strength


def _features(image: np.ndarray, mask: np.ndarray) -> dict[str, Any]:
    h, w = mask.shape
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return {"area_fraction": 0.0, "centroid": None, "bbox": None, "brightness": 0.0,
                "dominant_rgb": [0, 0, 0], "edge_density": 0.0, "orientation_deg": None}
    values = image[mask]
    gray = _luma(image)
    gy, gx = np.gradient(gray)
    mag = np.hypot(gx, gy)
    selected = mag[mask]
    strong = selected > .04
    orientation, _ = _orientation_evidence(image, mask)
    return {
        "area_fraction": round(float(mask.mean()), 6),
        "centroid": [round(float(xs.mean() / max(1, w-1)), 6), round(float(ys.mean() / max(1, h-1)), 6)],
        "bbox": [int(xs.min()), int(ys.min()), int(xs.max()+1), int(ys.max()+1)],
        "brightness": round(float(_luma(values).mean()), 6),
        "dominant_rgb": [round(float(v), 6) for v in np.median(values, axis=0)],
        "edge_density": round(float(strong.mean()), 6),
        "orientation_deg": None if orientation is None else round(float(orientation), 3),
    }


def _observation(kind: ObservationKind, status: ObservationStatus, confidence: int, value: Any,
                 metrics: Mapping[str, Any], reasons: Iterable[str], sample: FrameSample,
                 reference: VisionReference, source_ids: tuple[str, ...] | None = None) -> Observation:
    return Observation(kind, status, max(0, min(10_000, int(confidence))), value, metrics,
                       tuple(sorted(set(reasons))), source_ids or (reference.source_id, sample.source_id), sample.camera_id,
                       reference.reference_id, sample.generation_id, sample.captured_at,
                       sample.metadata.to_dict())


def compare_frame(reference: VisionReference, sample: FrameSample) -> tuple[Observation, ...]:
    """Compare one frame with a dark/background reference.

    Returns emitter, brightness, colour, ROI, movement, generic effect,
    texture and rotation evidence in a stable order.
    """
    kinds = (ObservationKind.EMITTER, ObservationKind.BRIGHTNESS, ObservationKind.COLOR,
             ObservationKind.ACTIVE_ROI, ObservationKind.MOVEMENT, ObservationKind.EFFECT,
             ObservationKind.TEXTURE, ObservationKind.ROTATION)
    invalid = _invalid_reason(reference, sample)
    if hashlib.sha256(reference.pixels.tobytes()).hexdigest() != reference.digest:
        invalid = "reference_digest_changed"
    if invalid:
        return tuple(_observation(k, ObservationStatus.INVALID_REFERENCE, 10_000, None, {}, (invalid,), sample, reference)
                     for k in kinds)

    ref, cur = reference.pixels, sample.pixels
    delta_rgb = cur - ref
    delta_luma = _luma(cur) - _luma(ref)
    # Estimate noise only from near-unchanged pixels. The structured response
    # itself must never inflate its own noise floor (for example, a full-frame
    # balanced black/white swap).
    unchanged = delta_luma[np.abs(delta_luma) <= .02]
    noise = max(.002, (float(np.median(np.abs(unchanged - np.median(unchanged)))) * 1.4826)
                if unchanged.size else .002)
    threshold = max(.035, noise * 5)
    # RGB distance catches equal-luminance colour changes and saturated blue;
    # luma remains useful for signed brightness metrics.
    rgb_distance = np.linalg.norm(delta_rgb, axis=2)
    color_mask = rgb_distance > .06
    color_fraction = float(color_mask.mean())
    color_distance = float(np.mean(rgb_distance[color_mask])) if color_mask.any() else 0.0
    # Separate chroma from an achromatic brightness delta.  A grey +/- sensor
    # fluctuation can have a large RGB norm, but it is not strong colour evidence.
    chroma_delta = delta_rgb - delta_luma[:, :, None]
    chroma_distance = np.linalg.norm(chroma_delta, axis=2)
    strong_chroma_mask = chroma_distance > .06
    strong_chroma_fraction = float(strong_chroma_mask.mean())
    strong_chroma_distance = (float(np.mean(chroma_distance[strong_chroma_mask]))
                              if strong_chroma_mask.any() else 0.0)
    mask = (np.abs(delta_luma) > threshold) | color_mask
    positive = delta_luma > threshold
    negative = delta_luma < -threshold
    features = _features(cur, mask)
    ref_features = _features(ref, mask)
    area = float(mask.mean())
    mean_delta = float(delta_luma.mean())
    abs_delta = float(np.mean(np.abs(delta_luma)))
    signal = float(np.mean(np.abs(delta_luma[mask]))) if mask.any() else 0.0
    snr = signal / noise
    active_pixels = int(mask.sum())
    strong_chroma_active_pixels = int((strong_chroma_mask & mask).sum())
    strong_chroma_active_ratio = (strong_chroma_active_pixels / active_pixels if active_pixels else 0.0)
    strong_chroma_components = _component_coordinates(strong_chroma_mask & mask)
    strong_chroma_largest_support = max((len(part) for part in strong_chroma_components), default=0)
    strong_chroma_connected_pixels = sum(len(part) for part in strong_chroma_components if len(part) >= 2)
    strong_chroma_connected_ratio = (
        strong_chroma_connected_pixels / strong_chroma_active_pixels
        if strong_chroma_active_pixels else 0.0)
    # Strong chroma may override the noise guard only when it describes a
    # meaningful, spatially connected share of the fragmented response, not
    # isolated colour defects whose aggregate count happens to be large.
    strong_chroma_evidence = (strong_chroma_fraction >= .001
                              and strong_chroma_active_ratio >= .25
                              and strong_chroma_distance >= .12
                              and strong_chroma_largest_support >= 3
                              and strong_chroma_connected_ratio >= .5)
    largest_component = _largest_component_size(mask)
    largest_component_fraction = largest_component / mask.size
    largest_component_ratio = largest_component / active_pixels if active_pixels else 0.0
    positive_fraction = float(positive.mean())
    negative_fraction = float(negative.mean())
    signed_change = positive | negative
    signed_pixels = int(signed_change.sum())
    noise_largest_component = _largest_component_size(signed_change)
    noise_largest_component_fraction = noise_largest_component / mask.size
    noise_largest_component_ratio = (noise_largest_component / signed_pixels if signed_pixels else 0.0)
    luma_changed_fraction = float(signed_change.mean())
    changed_luma = delta_luma[signed_change]
    changed_abs_delta = float(np.mean(np.abs(changed_luma))) if changed_luma.size else 0.0
    changed_mean_delta = float(np.mean(changed_luma)) if changed_luma.size else 0.0
    polarity_ratio = (abs(changed_mean_delta) / changed_abs_delta
                      if changed_abs_delta > 1e-12 else 0.0)
    fragmented_balanced_noise = bool(
        0 < area <= .03
        and noise_largest_component_ratio < .10
        and luma_changed_fraction >= area * .5
        and polarity_ratio < .20
        and not strong_chroma_evidence
    )
    common = {"mean_luma_delta": round(mean_delta, 6), "absolute_luma_delta": round(abs_delta, 6),
              "changed_fraction": round(area, 6), "signal_to_noise": round(snr, 3),
              "largest_component_fraction": round(largest_component_fraction, 6),
              "largest_component_ratio": round(largest_component_ratio, 6),
              "noise_largest_component_fraction": round(noise_largest_component_fraction, 6),
              "noise_largest_component_ratio": round(noise_largest_component_ratio, 6),
              "positive_fraction": round(positive_fraction, 6),
              "negative_fraction": round(negative_fraction, 6),
              "polarity_ratio": round(polarity_ratio, 6),
              "strong_chroma_fraction": round(strong_chroma_fraction, 6),
              "strong_chroma_active_ratio": round(strong_chroma_active_ratio, 6),
              "strong_chroma_distance": round(strong_chroma_distance, 6),
              "strong_chroma_largest_support": strong_chroma_largest_support,
              "strong_chroma_connected_ratio": round(strong_chroma_connected_ratio, 6),
              "strong_chroma_evidence": strong_chroma_evidence,
              "fragmented_balanced_noise": fragmented_balanced_noise, **features}
    brightness_drift, wb_drift, drift_reasons = _drift(reference, sample)
    tiny = 0 < area < .001
    weak = area < .001 or snr < 3
    additive_shift = area > .85 and float(np.std(delta_luma)) < max(.01, abs(mean_delta) * .2)
    ref_flat, cur_flat = ref.reshape(-1), cur.reshape(-1)
    denominator = float(np.dot(ref_flat, ref_flat))
    scale = float(np.dot(ref_flat, cur_flat) / denominator) if denominator > 1e-9 else 1.0
    scale_residual = float(np.sqrt(np.mean((cur_flat - scale * ref_flat) ** 2)))
    multiplicative_shift = (area > .85 and float(np.std(ref_flat)) > .03
                            and abs(scale - 1.0) > .03 and scale_residual < .015)
    global_shift = additive_shift or multiplicative_shift

    if brightness_drift or wb_drift or (global_shift and abs(mean_delta) > .03):
        brightness_status, brightness_conf = ObservationStatus.UNCLEAR, 1_500
        brightness_reasons = drift_reasons + (["global_image_shift"] if global_shift else [])
    elif fragmented_balanced_noise:
        brightness_status, brightness_conf = ObservationStatus.NO_RESPONSE, 8_500
        brightness_reasons = ["fragmented_balanced_noise"]
    elif weak:
        brightness_status, brightness_conf = (ObservationStatus.UNCLEAR, 2_000) if tiny else (ObservationStatus.NO_RESPONSE, 8_500)
        brightness_reasons = ["tiny_active_region"] if tiny else ["signal_below_threshold"]
    else:
        brightness_status, brightness_conf, brightness_reasons = ObservationStatus.OBSERVED, min(9_800, int(4500 + snr*500)), []

    # State and response are deliberately separate: a validated negative
    # response can mean that the current emitter is off.  The state still
    # needs meaningful current-frame support so one isolated sensor hot pixel
    # cannot masquerade as a lit emitter.
    current_intensity = np.max(cur, axis=2)
    reference_intensity = np.max(ref, axis=2)
    ambient_floor = float(np.median(reference_intensity))
    foreground_delta = current_intensity - reference_intensity
    current_visible = (
        (foreground_delta > .035)
        | (current_intensity > max(.035, ambient_floor + .04))
    )
    current_visible_pixels = int(current_visible.sum())
    current_visible_largest = _largest_component_size(current_visible)
    meaningful_current_support = current_visible_largest >= 2
    current_signal = (float(np.mean(current_intensity[current_visible]))
                      if current_visible.any() else 0.0)
    emitter_value = "on" if meaningful_current_support and current_signal > .035 else "off"
    emitter = _observation(ObservationKind.EMITTER, brightness_status, brightness_conf, emitter_value,
                           {**common, "emitter_support_pixels": current_visible_pixels,
                            "emitter_largest_support": current_visible_largest},
                           brightness_reasons, sample, reference)
    brightness = _observation(ObservationKind.BRIGHTNESS, brightness_status, brightness_conf,
                              {"relative": features["brightness"], "delta": round(mean_delta, 6)}, common,
                              brightness_reasons, sample, reference)
    roi = _observation(ObservationKind.ACTIVE_ROI, brightness_status, brightness_conf,
                       {k: features[k] for k in ("bbox", "centroid", "area_fraction")}, common,
                       brightness_reasons, sample, reference)

    color_features = _features(cur, color_mask)
    if brightness_drift or wb_drift or global_shift:
        color_status, color_conf, color_reasons = ObservationStatus.UNCLEAR, 1_500, drift_reasons
        if global_shift:
            color_reasons = color_reasons + ["global_image_shift"]
    elif fragmented_balanced_noise:
        color_status, color_conf, color_reasons = (ObservationStatus.NO_RESPONSE, 8_500,
                                                   ["fragmented_balanced_noise"])
    elif color_mask.mean() < .001 or color_distance < .04:
        color_status, color_conf, color_reasons = ObservationStatus.NO_RESPONSE, 7_500, ["color_change_below_threshold"]
    else:
        color_status, color_conf, color_reasons = ObservationStatus.OBSERVED, min(9_500, int(5000+color_distance*6000)), []
    color = _observation(ObservationKind.COLOR, color_status, color_conf,
                         {"rgb": color_features["dominant_rgb"], "distance": round(color_distance, 6)},
                         {**common, "color_changed_fraction": round(float(color_mask.mean()), 6)},
                         color_reasons, sample, reference)

    # A single comparison reports displacement of active centroids when both
    # reference and current image contain an emitter; otherwise movement is not inferred.
    def active_mask(image: np.ndarray) -> np.ndarray:
        intensity = np.max(image, axis=2)
        return intensity > max(.035, float(np.median(intensity)) + .04)
    base_mask = active_mask(ref)
    current_mask = active_mask(cur)
    bf, cf = _features(ref, base_mask), _features(cur, current_mask)
    endpoint_change_support, positive_endpoint_ratio, negative_endpoint_ratio = (
        _changed_endpoint_support(positive, negative, base_mask, current_mask))
    endpoint_metrics = {
        "changed_endpoint_support": endpoint_change_support,
        "positive_endpoint_ratio": round(positive_endpoint_ratio, 6),
        "negative_endpoint_ratio": round(negative_endpoint_ratio, 6),
    }
    dx = dy = distance = 0.0
    centroids_present = bf["centroid"] is not None and cf["centroid"] is not None
    if centroids_present:
        dx, dy = cf["centroid"][0]-bf["centroid"][0], cf["centroid"][1]-bf["centroid"][1]
        distance = math.hypot(dx, dy)
    direction = "none"
    if distance >= .02:
        direction = ("right" if dx > 0 else "left") if abs(dx) >= abs(dy) else ("down" if dy > 0 else "up")
    motion_metrics = {**common, **endpoint_metrics,
                      "centroid_shift": [round(dx, 6), round(dy, 6)], "distance": round(distance, 6)}
    motion_drift = brightness_drift or wb_drift or global_shift
    motion_noise = fragmented_balanced_noise and not endpoint_change_support
    if motion_drift:
        motion_status, motion_conf = ObservationStatus.UNCLEAR, 1_500
        motion_reasons = drift_reasons + (["global_image_shift"] if global_shift else [])
    elif motion_noise:
        motion_status, motion_conf = ObservationStatus.NO_RESPONSE, 8_500
        motion_reasons = ["fragmented_balanced_noise"]
    elif not centroids_present:
        motion_status, motion_conf = ObservationStatus.UNCLEAR, 1_500
        motion_reasons = ["centroid_endpoint_missing"]
    elif distance >= .02:
        motion_status, motion_conf, motion_reasons = (
            ObservationStatus.OBSERVED, min(9_700, int(6000 + distance*10000)), [])
    else:
        motion_status, motion_conf, motion_reasons = ObservationStatus.NO_RESPONSE, 8_000, ["centroid_stable"]
    movement = _observation(ObservationKind.MOVEMENT, motion_status, motion_conf,
                            {"moved": distance >= .02 and not motion_noise,
                             "direction": direction if not motion_noise else "none"}, motion_metrics,
                            motion_reasons, sample, reference)

    edge_delta = abs(float(features["edge_density"])-float(ref_features["edge_density"]))
    # Neighbour total variation also detects fine alternating gobos that a
    # central-difference gradient can cancel exactly.
    def total_variation(image: np.ndarray) -> float:
        gray = _luma(image)
        return float((np.abs(np.diff(gray, axis=0)).mean() + np.abs(np.diff(gray, axis=1)).mean()) / 2)
    texture_delta = abs(total_variation(cur) - total_variation(ref))
    camera_drift = brightness_drift or wb_drift or global_shift
    camera_drift_reasons = drift_reasons + (["global_image_shift"] if global_shift else [])
    effect_observed = abs_delta >= .035 and not camera_drift
    effect_status = (ObservationStatus.UNCLEAR if camera_drift else
                     (ObservationStatus.OBSERVED if effect_observed else ObservationStatus.NO_RESPONSE))
    effect = _observation(ObservationKind.EFFECT, effect_status,
                          1_500 if camera_drift else (min(9_000, int(5000+abs_delta*8000)) if effect_observed else 7_000),
                          {"changed": effect_observed}, {**common, "edge_density_delta": round(edge_delta, 6),
                          "texture_variation_delta": round(texture_delta, 6)},
                          camera_drift_reasons if camera_drift else (() if effect_observed else ("effect_change_below_threshold",)),
                          sample, reference)
    def projection_mask(image: np.ndarray) -> np.ndarray:
        intensity = np.max(image, axis=2)
        background = float(np.quantile(intensity, .20))
        return intensity > max(.035, background + .04)

    reference_projection = projection_mask(ref)
    current_projection = projection_mask(cur)
    interior_texture_pixels = signed_change & reference_projection & current_projection
    interior_texture_ratio = (float(interior_texture_pixels.sum()) / signed_pixels
                              if signed_pixels else 0.0)
    projection_overlap_pixels = int((reference_projection & current_projection).sum())
    interior_texture_components = len(_component_coordinates(interior_texture_pixels))
    interior_texture_component_density = (
        interior_texture_components / projection_overlap_pixels
        if projection_overlap_pixels else 0.0)
    luma_abs_delta = np.abs(_luma(cur) - _luma(ref))
    interior_texture_mean_delta = (float(luma_abs_delta[interior_texture_pixels].mean())
                                   if interior_texture_pixels.any() else 0.0)

    def axis_spacing_regularity(mask: np.ndarray) -> float:
        coordinates = np.argwhere(mask)
        if len(coordinates) < 4:
            return 0.0
        scores: list[float] = []
        for axis in (0, 1):
            values = np.unique(coordinates[:, axis])
            if len(values) < 3:
                return 0.0
            gaps = np.diff(values)
            _, counts = np.unique(gaps, return_counts=True)
            scores.append(float(counts.max()) / len(gaps))
        return min(scores)

    def pairwise_lattice_regularity(mask: np.ndarray) -> float:
        coordinates = np.argwhere(mask)
        if len(coordinates) < 4:
            return 0.0
        cropped = mask[coordinates[:, 0].min():coordinates[:, 0].max()+1,
                       coordinates[:, 1].min():coordinates[:, 1].max()+1]
        height, width = cropped.shape
        max_lag = min(12, max(1, min(height, width) - 1))
        active = int(cropped.sum())
        directions: list[tuple[int, int, float]] = []
        for dy in range(0, max_lag + 1):
            for dx in range(-max_lag, max_lag + 1):
                if dy == 0 and dx <= 0:
                    continue
                src_y0, src_y1 = max(0, -dy), min(height, height - dy)
                src_x0, src_x1 = max(0, -dx), min(width, width - dx)
                if src_y0 >= src_y1 or src_x0 >= src_x1:
                    continue
                overlap = int((cropped[src_y0:src_y1, src_x0:src_x1]
                               & cropped[src_y0+dy:src_y1+dy,
                                         src_x0+dx:src_x1+dx]).sum())
                directions.append((dx, dy, overlap / active))
        best = 0.0
        for index, (dx1, dy1, score1) in enumerate(directions):
            for dx2, dy2, score2 in directions[index+1:]:
                if dx1 * dy2 == dy1 * dx2:
                    continue
                best = max(best, min(score1, score2))
        return best

    interior_texture_axis_regularity = axis_spacing_regularity(interior_texture_pixels)
    sparse_texture_structure = interior_texture_component_density <= .03
    interior_texture_pairwise_regularity = (
        pairwise_lattice_regularity(interior_texture_pixels)
        if not sparse_texture_structure else 0.0)
    dense_regular_texture_structure = (
        interior_texture_pairwise_regularity >= .5
        and interior_texture_mean_delta >= .35
    )
    # The fragmented-noise bypass needs spatial structure, not only high SNR or
    # footprint membership. Sparse legitimate redistributions remain admissible;
    # dense disconnected patterns must additionally show a regular spatial grid
    # and strong per-pixel modulation, which rejects the validated .25/.75
    # camera/JPEG artifact field while preserving fine dot/checker gobos.
    structured_texture_evidence = (
        area >= .005
        and (edge_delta >= .08 or texture_delta >= .008)
        and snr >= 8
        and interior_texture_ratio >= .5
        and (sparse_texture_structure or dense_regular_texture_structure)
    )
    texture_noise = (fragmented_balanced_noise and not endpoint_change_support
                     and not structured_texture_evidence)
    texture_observed = (area >= .005 and (edge_delta >= .08 or texture_delta >= .008)
                        and snr >= 3 and not texture_noise)
    if camera_drift:
        texture_status, texture_conf, texture_reasons = ObservationStatus.UNCLEAR, 1_500, camera_drift_reasons
    elif texture_noise:
        texture_status, texture_conf, texture_reasons = (
            ObservationStatus.NO_RESPONSE, 8_500, ["fragmented_balanced_noise"])
    elif texture_observed:
        texture_status, texture_conf, texture_reasons = ObservationStatus.OBSERVED, 7_500, []
    elif area >= .005 and snr < 3:
        texture_status, texture_conf, texture_reasons = ObservationStatus.UNCLEAR, 3_000, ["texture_evidence_insufficient"]
    else:
        texture_status, texture_conf, texture_reasons = ObservationStatus.NO_RESPONSE, 3_000, ["texture_evidence_insufficient"]
    texture = _observation(ObservationKind.TEXTURE, texture_status, texture_conf,
                           {"changed": texture_observed},
                           {**common, **endpoint_metrics, "edge_density_delta": round(edge_delta, 6),
                            "texture_variation_delta": round(texture_delta, 6),
                            "interior_texture_support_ratio": round(interior_texture_ratio, 6),
                            "interior_texture_component_count": interior_texture_components,
                            "interior_texture_component_density": round(interior_texture_component_density, 6),
                            "interior_texture_mean_delta": round(interior_texture_mean_delta, 6),
                            "interior_texture_axis_regularity": round(interior_texture_axis_regularity, 6),
                            "interior_texture_pairwise_regularity": round(interior_texture_pairwise_regularity, 6),
                            "structured_texture_evidence": structured_texture_evidence},
                           texture_reasons, sample, reference)
    a, a_strength = _orientation_evidence(ref, base_mask)
    b, b_strength = _orientation_evidence(cur, current_mask)
    angle = None if a is None or b is None else min(abs(b-a), 180-abs(b-a))
    fragment_rotation, fragment_angle, fragment_pairs, fragment_eligible, fragment_mad, fragment_translation = (
        _signed_fragment_rotation_evidence(positive, negative))
    if endpoint_change_support:
        transform_rotation, transform_angle, transform_pairs, transform_eligible, transform_error = (
            _common_center_rotation_evidence(
                base_mask, current_mask, angle,
                reference_changed=base_mask & ~current_mask,
                current_changed=current_mask & ~base_mask))
    else:
        transform_rotation, transform_angle, transform_pairs, transform_eligible, transform_error = (
            False, None, 0, 0, 0.0)
    global_rotation = (angle is not None and angle >= 8 and distance < .08
                       and (not fragmented_balanced_noise or endpoint_change_support))
    # Fragmented balanced deltas may override the noise guard only when the
    # disappearing pixels belong to the old visible projection and the
    # appearing pixels belong to the new one. Mere unrelated bright support
    # elsewhere in the frame is not sufficient.
    projection_translation, projection_translation_score, projection_translation_shift = (
        _translation_alignment_evidence(base_mask, current_mask))
    paired_rotation = (fragment_rotation and endpoint_change_support and distance < .08
                       and not fragment_translation and not projection_translation)
    transformed_rotation = (transform_rotation and endpoint_change_support
                            and not projection_translation)
    global_rotation = global_rotation and not projection_translation
    base_rotation = global_rotation or paired_rotation or transformed_rotation
    coherent_rotation = (paired_rotation or transformed_rotation
                         or (global_rotation and min(a_strength, b_strength) >= .55
                             and (not fragmented_balanced_noise or endpoint_change_support)))
    rotation_noise = (fragmented_balanced_noise and not effect_observed
                      and not texture_observed and not coherent_rotation)
    rotation_observed = base_rotation and not rotation_noise
    reported_angle = (transform_angle if transformed_rotation else
                      (fragment_angle if paired_rotation else angle))
    rotation_status = (ObservationStatus.UNCLEAR if camera_drift else
                       (ObservationStatus.NO_RESPONSE if rotation_noise else
                        (ObservationStatus.OBSERVED if rotation_observed else ObservationStatus.NO_RESPONSE)))
    rotation_reasons = (camera_drift_reasons if camera_drift else
                        (["fragmented_balanced_noise"] if rotation_noise else
                         (() if rotation_observed else ("rotation_evidence_insufficient",))))
    rotation = _observation(ObservationKind.ROTATION, rotation_status,
                            1_500 if camera_drift else
                            (8_500 if rotation_noise else
                             (min(9_000, int(5500+(reported_angle or 0)*80)) if rotation_observed else 3_000)),
                            {"rotated": rotation_observed, "angle_delta_deg": None if reported_angle is None else round(reported_angle, 3)},
                            {**common, **endpoint_metrics,
                             "reference_orientation_strength": round(a_strength, 6),
                             "current_orientation_strength": round(b_strength, 6),
                             "fragment_rotation_pairs": fragment_pairs,
                             "fragment_rotation_eligible": fragment_eligible,
                             "fragment_rotation_mad_deg": round(fragment_mad, 6),
                             "fragment_translation_degenerate": fragment_translation,
                             "projection_translation_degenerate": projection_translation,
                             "projection_translation_score": round(projection_translation_score, 6),
                             "projection_translation_shift_px": list(projection_translation_shift),
                             "transform_rotation_pairs": transform_pairs,
                             "transform_rotation_eligible": transform_eligible,
                             "transform_rotation_median_error_px": round(transform_error, 6)},
                            rotation_reasons, sample, reference)
    return emitter, brightness, color, roi, movement, effect, texture, rotation


def analyze_sequence(reference: VisionReference, samples: Iterable[FrameSample], sequence_id: str) -> tuple[Observation, ...]:
    """Measure relative speed and flicker from an already stored sequence."""
    frames = tuple(samples)
    if len(frames) < 3:
        raise ObservationError("sequence requires at least three stored frames")
    _text(sequence_id, "sequence_id")
    invalid = next((_invalid_reason(reference, item) for item in frames if _invalid_reason(reference, item)), None)
    if hashlib.sha256(reference.pixels.tobytes()).hexdigest() != reference.digest:
        invalid = "reference_digest_changed"
    source_ids = (reference.source_id,) + tuple(item.source_id for item in frames)
    last = frames[-1]
    if invalid:
        return tuple(_observation(kind, ObservationStatus.INVALID_REFERENCE, 10_000, None, {}, (invalid,), last,
                                  reference, source_ids) for kind in (ObservationKind.MOVEMENT, ObservationKind.FLICKER))
    drift_reasons = sorted({reason for item in frames for reason in _drift(reference, item)[2]})
    def image_wide_shift(item: FrameSample) -> bool:
        delta = _luma(item.pixels) - _luma(reference.pixels)
        changed = float((np.abs(delta) > .035).mean()) > .85
        additive = changed and float(np.std(delta)) < .01
        old, new = reference.pixels.reshape(-1), item.pixels.reshape(-1)
        denominator = float(np.dot(old, old))
        scale = float(np.dot(old, new) / denominator) if denominator > 1e-9 else 1.0
        residual = float(np.sqrt(np.mean((new - scale * old) ** 2)))
        multiplicative = (changed and float(np.std(old)) > .03
                          and abs(scale - 1.0) > .03 and residual < .015)
        return additive or multiplicative

    global_shift = any(image_wide_shift(item) for item in frames)
    if global_shift:
        drift_reasons.append("global_image_shift")

    # Evaluate repeated modulation throughout the image before choosing a
    # representative pixel. A brighter one-time change must not mask flicker.
    intensities = np.stack([np.max(item.pixels, axis=2) for item in frames])
    minimum, maximum = np.min(intensities, axis=0), np.max(intensities, axis=0)
    temporal_ranges = maximum - minimum
    midpoints = (minimum + maximum) / 2
    previous_side = np.zeros(temporal_ranges.shape, dtype=np.int8)
    transition_counts = np.zeros(temporal_ranges.shape, dtype=np.int64)
    ambiguous_counts = np.zeros_like(transition_counts)
    pending_spatial = np.zeros(temporal_ranges.shape, dtype=bool)
    previous_visible = None
    for intensity in intensities:
        visible = intensity > max(.035, float(np.median(intensity)) + .04)
        if visible.any():
            if previous_visible is not None:
                # A stationary flash alone changes only one side. A swap
                # of visible support can instead explain fixed-pixel modulation.
                disappearing = previous_visible & ~visible
                appearing = visible & ~previous_visible
                if int(disappearing.sum()) >= 2 and int(appearing.sum()) >= 2:
                    pending_spatial |= disappearing | appearing
            previous_visible = visible
        # Ignore exact midpoint values without losing the last nonzero side
        # or any intervening spatial ambiguity.
        side = np.sign(intensity - midpoints).astype(np.int8)
        non_midpoint = side != 0
        crossing = non_midpoint & (previous_side != 0) & (side != previous_side)
        transition_counts += crossing
        ambiguous_counts += crossing & pending_spatial
        np.copyto(previous_side, side, where=non_midpoint)
        pending_spatial[non_midpoint] = False
    eligible = (temporal_ranges >= .10) & (transition_counts >= 2)
    clear = eligible & ((transition_counts - ambiguous_counts) >= 2)
    # Choose the highest-amplitude candidate with two unambiguous crossings.
    # Otherwise show the strongest ambiguous candidate, or the largest change
    # for the negative diagnostic. Row-major argmax resolves ties consistently.
    candidates = clear if clear.any() else eligible
    scores = np.where(candidates, temporal_ranges, -1.0) if candidates.any() else temporal_ranges
    peak_y, peak_x = np.unravel_index(int(np.argmax(scores)), temporal_ranges.shape)
    amplitude = float(temporal_ranges[peak_y, peak_x])
    transitions = int(transition_counts[peak_y, peak_x])
    unambiguous_transitions = transitions - int(ambiguous_counts[peak_y, peak_x])
    flicker = bool(eligible[peak_y, peak_x])
    camera_drift = bool(drift_reasons)
    spatial_displacement = flicker and not bool(clear[peak_y, peak_x])
    flicker_reasons = list(drift_reasons)
    if spatial_displacement:
        flicker_reasons.append("spatial_displacement_may_explain_modulation")
    flicker_unclear = camera_drift or spatial_displacement
    flicker_status = (ObservationStatus.UNCLEAR if flicker_unclear else
                      (ObservationStatus.OBSERVED if flicker else ObservationStatus.NO_RESPONSE))
    flicker_obs = _observation(ObservationKind.FLICKER, flicker_status,
                               1_500 if flicker_unclear else (9_000 if flicker else 8_000),
                               {"detected": None if flicker_unclear else flicker}, {"amplitude": round(amplitude, 6), "transitions": transitions,
                               "unambiguous_transitions": unambiguous_transitions,
                               "frame_count": len(frames), "sequence_id": sequence_id,
                               "variation_pixel": [int(peak_x), int(peak_y)],
                               "frame_metadata": [{"source_id": item.source_id,
                                                   "metadata": item.metadata.to_dict()}
                                                  for item in frames]},
                               flicker_reasons if flicker_unclear else (() if flicker else ("sequence_stable",)),
                               last, reference, source_ids)
    centroids = []
    for item in frames:
        intensity = np.max(item.pixels, axis=2)
        feat = _features(item.pixels, intensity > max(.035, float(np.median(intensity))+.04))
        centroids.append(feat["centroid"])
    missing_centroids = int(sum(point is None for point in centroids))
    distances = [math.dist(a, b) for a, b in zip(centroids, centroids[1:]) if a is not None and b is not None]
    relative_speed = float(np.mean(distances)) if distances else 0.0
    moved = relative_speed >= .01
    movement_unclear = camera_drift or missing_centroids > 0
    move_reasons = list(drift_reasons)
    if missing_centroids:
        move_reasons.append("centroid_missing_or_intermittent")
    move_obs = _observation(ObservationKind.MOVEMENT,
                            ObservationStatus.UNCLEAR if movement_unclear else
                            (ObservationStatus.OBSERVED if moved else ObservationStatus.NO_RESPONSE),
                            1_500 if movement_unclear else
                            (min(9_500, int(6000+relative_speed*10000)) if moved else 8_000),
                            {"moved": moved, "relative_speed": round(relative_speed, 6)},
                            {"step_distances": [round(v, 6) for v in distances], "sequence_id": sequence_id,
                             "centroid_count": int(len(centroids) - missing_centroids),
                             "missing_centroid_count": missing_centroids,
                             "frame_metadata": [{"source_id": item.source_id,
                                                 "metadata": item.metadata.to_dict()}
                                                for item in frames]},
                            move_reasons if movement_unclear else (() if moved else ("centroid_stable",)),
                            last, reference, source_ids)
    return move_obs, flicker_obs


def aggregate(observations: Iterable[Observation], kind: ObservationKind) -> Observation:
    """Select strongest same-kind evidence without converting uncertainty."""
    values = [item for item in observations if item.kind == kind]
    if not values:
        raise ObservationError("no observations of requested kind")
    rank = {ObservationStatus.INVALID_REFERENCE: 3, ObservationStatus.UNCLEAR: 2,
            ObservationStatus.OBSERVED: 1, ObservationStatus.NO_RESPONSE: 0}
    # Fail-closed states outrank plausible measurements; then confidence and stable JSON.
    return max(values, key=lambda item: (rank[item.status], item.confidence, item.to_json()))
