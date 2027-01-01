#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""JoCam: OFFLINE-ONLY checkerboard preflight and provisional stereo calibration.

No network, USB, camera access or hardware-output calls. Reads only previously
saved JoCam stock evaluation images; never changes JoLight runtime config.

Example (from repository root):
    python -m JoCam.calibration.checker --report report.json --left-id LEFT --right-id RIGHT
    python -m JoCam.calibration.checker --self-test

Target: 7x10 squares, 25 mm squares, 6x9 inner corners.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import cv2
import numpy as np

CORNERS = (6, 9)  # (columns, rows) of INNER corners
MAX_PAIRS = 250
MAX_JPEG_BYTES = 2_000_000
MAX_REPORT_BYTES = 2_000_000
REPEATED_POSE_MAX_PX = 1.0  # conservative near-identical detected geometry


def _inside(base: Path, name: object) -> Path:
    if not isinstance(name, str) or not name or Path(name).name != name or '\\' in name or '/' in name:
        raise ValueError("unsafe image filename in report")
    candidate = base / name
    if candidate.is_symlink():
        raise ValueError("symbolic image path")
    target = candidate.resolve(strict=True)
    if not target.is_file() or target.parent != base:
        raise ValueError("image path must stay inside report directory")
    if target.stat().st_size > MAX_JPEG_BYTES:
        raise ValueError("image exceeds configured size limit")
    return target


class CaptureMetadataMismatch(ValueError):
    """The saved report does not describe the JPEG read for calibration."""


def _read_gray(path: Path, frame: dict) -> np.ndarray:
    with path.open('rb') as handle:
        payload = handle.read(MAX_JPEG_BYTES + 1)
    if not 128 <= len(payload) <= MAX_JPEG_BYTES or not (
            payload.startswith(bytes((255, 216))) and payload.endswith(bytes((255, 217)))):
        raise ValueError("invalid bounded JPEG")
    # Read dimensions before decoding; local input is not a security sandbox.
    from JoLight.lab_camera_capture_preflight import _jpeg_dimensions
    dimensions = _jpeg_dimensions(payload)
    if dimensions is None or min(dimensions) < 96:
        raise ValueError("JPEG dimensions outside configured limits")
    # The stock capture writer already supplies these fields. Validate
    # the exact bytes that will be decoded, not a second file read.
    # Older reports without the fields remain usable but unverified.
    if 'sha256' in frame:
        digest = frame['sha256']
        if not isinstance(digest, str) or digest.lower() != hashlib.sha256(payload).hexdigest():
            raise CaptureMetadataMismatch()
    for field, measured in zip(('width', 'height'), dimensions):
        if field in frame and (type(frame[field]) is not int or frame[field] != measured):
            raise CaptureMetadataMismatch()
    try:
        image = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8),
                             cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)
    except cv2.error as exc:
        raise ValueError("JPEG cannot be decoded") from exc
    if image is None or image.ndim != 2 or (image.shape[1], image.shape[0]) != dimensions:
        raise ValueError("JPEG cannot be decoded")
    return image


def _find_board(gray: np.ndarray) -> tuple[bool, np.ndarray | None, dict]:
    mean = float(gray.mean())
    p90 = float(np.percentile(gray, 90))
    # Check both options: some OpenCV versions have only classical detection.
    found, points = False, None
    if hasattr(cv2, 'findChessboardCornersSB'):
        try:
            found, points = cv2.findChessboardCornersSB(gray, CORNERS)
        except cv2.error:
            pass
    if not found:
        flags = cv2.CALIB_CB_ADAPTIVE_THRESH | cv2.CALIB_CB_NORMALIZE_IMAGE
        found, points = cv2.findChessboardCorners(gray, CORNERS, flags)
        if found:
            term = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 40, 0.01)
            points = cv2.cornerSubPix(gray, points, (5, 5), (-1, -1), term)
    coverage = None
    if found and points is not None:
        xy = points.reshape(-1, 2)
        size = np.ptp(xy, axis=0) / np.array([gray.shape[1], gray.shape[0]])
        coverage = [round(float(z), 4) for z in size]
        if not (math.isfinite(float(size[0])) and math.isfinite(float(size[1]))):
            found = False
        elif np.any(size < 0.16):
            # A detected pattern that is too small is rejected for geometry.
            found = False
    quality = {
        'image_size_px': [int(gray.shape[1]), int(gray.shape[0])],
        'mean_luma_8bit': round(mean, 2),
        'p90_luma_8bit': round(p90, 2),
        'board_found_usable': bool(found),
        'inner_corner_coverage_xy': coverage,
    }
    return bool(found), points if found else None, quality


def _load_pairs(report_file: Path, left_id: str, right_id: str):
    if (not isinstance(left_id, str) or not isinstance(right_id, str)
            or not left_id.strip() or not right_id.strip() or left_id == right_id):
        raise ValueError('distinct explicit camera identities required')
    with report_file.open('rb') as handle:
        payload = handle.read(MAX_REPORT_BYTES + 1)
    if len(payload) > MAX_REPORT_BYTES:
        raise ValueError('report exceeds configured size limit')
    doc = json.loads(payload)
    if not isinstance(doc, dict) or doc.get('schema') != 'jocam-stock-evaluation-v2':
        raise ValueError('expected jocam-stock-evaluation-v2 report')
    pairs = doc.get('pairs')
    if not isinstance(pairs, list) or len(pairs) > MAX_PAIRS:
        raise ValueError('invalid number of report pairs')
    root = report_file.resolve().parent
    seen = set()
    for i, pair in enumerate(pairs, 1):
        if not isinstance(pair, dict) or pair.get('pair_success') is not True:
            yield i, None, None, 'pair_failed_or_missing'
            continue
        try:
            frames = pair.get('frames')
            if not isinstance(frames, list) or len(frames) > 16:
                raise ValueError('invalid_frames')
            by_role = {}
            for frame in frames:
                if not isinstance(frame, dict):
                    raise ValueError('invalid_frame')
                role = frame.get('role')
                if role not in ('kicam_left', 'kicam_right'):
                    continue
                if role in by_role:
                    raise ValueError('duplicate_role')
                by_role[role] = frame
            left, right = by_role['kicam_left'], by_role['kicam_right']
            if left.get('device_id') != left_id or right.get('device_id') != right_id:
                raise ValueError('role_identity_mismatch')
            paths = [_inside(root, item.get('file')) for item in (left, right)]
            if paths[0] == paths[1]:
                raise ValueError('same_input')
            images = [_read_gray(path, frame) for path, frame in zip(paths, (left, right))]
            # Identical decoded image bytes cannot count as new independent evidence.
            ids = [hashlib.sha256(str(x.shape).encode()+b':' + x.tobytes()).digest() for x in images]
            if ids[0] == ids[1] or any(digest in seen for digest in ids):
                raise ValueError('reused_image')
            seen.update(ids)
            yield i, images[0], images[1], None
        except CaptureMetadataMismatch:
            yield i, None, None, 'capture_metadata_mismatch'
        except (KeyError, OSError, ValueError, UnicodeError) as exc:
            yield i, None, None, type(exc).__name__


def _same_board_pose(points: np.ndarray, previous: np.ndarray) -> bool:
    """Compare detected geometry, not image brightness or JPEG encoding.

    Corner enumeration may start at the opposite end of the board. Both
    orders describe the same pose for this rectangular inner-corner grid.
    Require all corners to agree within one pixel; this is only a duplicate
    check, not a sufficient test of calibration pose diversity.
    """
    xy = points.reshape(-1, 2)
    old = previous.reshape(-1, 2)
    return any(np.all(np.sum((xy - order) ** 2, axis=1) <= REPEATED_POSE_MAX_PX ** 2)
               for order in (old, old[::-1]))


def _calibrate(pairs: list[tuple[np.ndarray, np.ndarray]], square_mm: float):
    obj = np.zeros((CORNERS[0] * CORNERS[1], 3), np.float32)
    obj[:, :2] = np.mgrid[0:CORNERS[0], 0:CORNERS[1]].T.reshape(-1, 2)
    obj *= float(square_mm)
    boardpts = [obj.copy() for _ in pairs]
    left_points = [p[0].astype(np.float32) for p in pairs]
    right_points = [p[1].astype(np.float32) for p in pairs]
    # The capture size consistency is verified before calling this function.
    return boardpts, left_points, right_points


def analyze(report: Path, *, left_id: str, right_id: str,
            square_mm: float, min_pairs: int):
    if (type(square_mm) not in (int, float) or not 0 < square_mm <= 200
            or type(min_pairs) is not int or not 5 <= min_pairs <= MAX_PAIRS):
        raise ValueError("square-mm or min-pairs outside safe bounds")
    evidence = []
    valid = []
    image_size = None
    for pair_id, left, right, err in _load_pairs(report, left_id, right_id):
        row = {'pair': pair_id}
        if err:
            row['result'] = 'REJECTED'
            row['reason'] = err
            evidence.append(row)
            continue
        lf, lp, lq = _find_board(left)
        rf, rp, rq = _find_board(right)
        row.update({'left': lq, 'right': rq})
        sizes = [tuple(lq['image_size_px']), tuple(rq['image_size_px'])]
        if not lf or not rf:
            row['result'] = 'REJECTED'
            row['reason'] = 'checkerboard_missing_or_too_small'
        elif sizes[0] != sizes[1]:
            row['result'] = 'REJECTED'
            row['reason'] = 'different_camera_resolutions'
        elif image_size is not None and image_size != sizes[0]:
            row['result'] = 'REJECTED'
            row['reason'] = 'resolution_changed_between_pairs'
        else:
            repeated = [role for index, (role, points) in enumerate(
                (('kicam_left', lp), ('kicam_right', rp)))
                if any(_same_board_pose(points, previous[index]) for previous in valid)]
            if repeated:
                row['result'] = 'REJECTED'
                row['reason'] = 'repeated_checkerboard_pose'
                row['repeated_pose_roles'] = repeated
            else:
                image_size = sizes[0]
                valid.append((lp, rp))
                row['result'] = 'ACCEPTED_FOR_PROVISIONAL_FIT'
        evidence.append(row)

    result = {
        'schema': 'jocam-stereo-preparation-v1',
        'hardware_action': 'NONE',
        'source_images_retained_by_this_tool': False,
        'source_report_schema': 'jocam-stock-evaluation-v2',
        'camera_roles': {'left': left_id, 'right': right_id},
        'mount': {'reference_design_positions': ['L2', 'R2'], 'reference_cad_center_spacing_mm': 142,
                  'actual_mount_verified': False, 'optical_baseline_measured': False},
        'checkerboard': {'inner_corners': list(CORNERS), 'square_size_mm': square_mm},
        'accepted_pairs': len(valid),
        'minimum_pairs': min_pairs,
        'pair_quality': evidence,
        'runtime_calibration_activated': False,
        'hardware_sync_proven': False,
        'operating_assumption': 'checkerboard fixed throughout sequential pair; unverified',
    }
    if len(valid) < min_pairs:
        result['status'] = 'NOT_READY_INSUFFICIENT_DETECTED_PAIRS'
        return result

    obj, pleft, pright = _calibrate(valid, square_mm)
    try:
        Lrms, Kl, dl, _, _ = cv2.calibrateCamera(obj, pleft, image_size, None, None)
        Rrms, Kr, dr, _, _ = cv2.calibrateCamera(obj, pright, image_size, None, None)
        Srms, Kl2, dl2, Kr2, dr2, R, T, E, F = cv2.stereoCalibrate(
            obj, pleft, pright, Kl, dl, Kr, dr, image_size,
            flags=cv2.CALIB_FIX_INTRINSIC,
            criteria=(cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 100, 1e-6),
        )
    except cv2.error as exc:
        result['status'] = 'NOT_READY_CV_CALIBRATION_ERROR'
        result['error_type'] = type(exc).__name__
        return result
    baseline = float(np.linalg.norm(T))
    rms_good = all(np.isfinite(v) and v < 1.5 for v in (Lrms, Rrms, Srms))
    baseline_plausible = math.isfinite(baseline) and 80 <= baseline <= 200
    if not all(v is not None and np.isfinite(v).all() for v in (Kl, Kr, dl, dr, R, T, E, F)) or not all(math.isfinite(v) for v in (Lrms, Rrms, Srms, baseline)):
        result['status'] = 'NOT_READY_FIT_SUSPECT'
        return result
    result['fit'] = {
        'left_rms_px': round(float(Lrms), 3),
        'right_rms_px': round(float(Rrms), 3),
        'stereo_rms_px': round(float(Srms), 3),
        'measured_optical_baseline_mm_provisional': round(baseline, 2),
        'left_camera_matrix': Kl.tolist(),
        'right_camera_matrix': Kr.tolist(),
        'left_distortion_coeffs': dl.ravel().tolist(),
        'right_distortion_coeffs': dr.ravel().tolist(),
        'left_to_right_rotation_matrix': R.tolist(),
        'left_to_right_translation_mm': T.ravel().tolist(),
        'basic_numeric_quality_gate_pass': bool(rms_good and baseline_plausible),
    }
    result['status'] = ('PROVISIONAL_REQUIRES_PHYSICAL_VALIDATION'
                        if rms_good and baseline_plausible else 'NOT_READY_FIT_SUSPECT')
    return result


def _self_test() -> dict:
    square = 35
    margin = 60
    board = np.full((10*square+2*margin,7*square+2*margin), 255, np.uint8)
    for row in range(10):
        for col in range(7):
            if (row + col) % 2 == 0:
                board[margin+row*square:margin+(row+1)*square,
                      margin+col*square:margin+(col+1)*square] = 0
    ok, points, quality = _find_board(board)
    assert ok and points is not None and len(points) == 54, quality
    assert not _find_board(np.full_like(board, 15))[0]
    assert CORNERS == (6, 9)
    return {'self_test': 'PASS', 'detected_corners': len(points),
            'black_image_rejected': True, 'hardware_used': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, help='existing jocam-report.json with paired JPEGs')
    parser.add_argument('--left-id', help='explicit local left camera ID')
    parser.add_argument('--right-id', help='explicit local right camera ID')
    parser.add_argument('--square-mm', type=float, default=25.0)
    parser.add_argument('--min-pairs', type=int, default=12)
    parser.add_argument('--output', type=Path, help='optional JSON result, never raw images')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args(argv)
    if args.self_test:
        result = _self_test()
    else:
        if not args.report or not args.left_id or not args.right_id:
            parser.error('--report, --left-id and --right-id are required unless --self-test is used')
        if not 0 < args.square_mm <= 200 or not 5 <= args.min_pairs <= MAX_PAIRS:
            parser.error('square-mm or min-pairs outside safe bounds')
        try:
            result = analyze(args.report, left_id=args.left_id, right_id=args.right_id,
                             square_mm=args.square_mm, min_pairs=args.min_pairs)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            result = {'status': 'NOT_READY_INPUT_ERROR',
                      'error_type': type(exc).__name__, 'hardware_action': 'NONE'}
    payload = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.output:
        try:
            with args.output.open('x', encoding='utf-8') as handle:
                handle.write(payload)
        except FileExistsError:
            parser.error('output exists: refusing to overwrite it')
    print(payload)
    return 0 if args.self_test else (0 if result.get('status') == 'PROVISIONAL_REQUIRES_PHYSICAL_VALIDATION' else 2)

if __name__ == '__main__':
    raise SystemExit(main())
