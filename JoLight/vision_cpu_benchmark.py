# SPDX-License-Identifier: EUPL-1.2
"""Synthetic CPU-only frame analyzer benchmark; no camera or DMX device access."""
import argparse
import json
import math
import statistics
import time
import numpy as np
from JoLight.vision import FrameAnalyzer

def benchmark(width, height, max_width, count):
    if (type(width) is not int or not 96 <= width <= 1920
            or type(height) is not int or not 72 <= height <= 1080
            or type(count) is not int or not 3 <= count <= 100
            or (max_width is not None and (type(max_width) is not int or not 96 <= max_width <= 1920))):
        raise ValueError("Invalid benchmark size, frame count or analysis width")
    analyzer = FrameAnalyzer(max_width=max_width)
    rng = np.random.default_rng(12345)
    image = rng.integers(0, 35, (height, width, 3), dtype=np.uint8)
    image[height//4:height//2, width//3:width//2] = (50, 120, 240)
    analyzer.analyze(image)
    timings = []
    for i in range(count):
        image[height//4, width//3] = (50, 120, 230 + i % 20)
        start = time.perf_counter()
        analyzer.analyze(image)
        timings.append(1000 * (time.perf_counter() - start))
    timings.sort()
    if not timings or timings[0] <= 0 or not all(math.isfinite(x) for x in timings):
        raise RuntimeError("Invalid benchmark timer readings")
    return {'source': [width, height], 'max_width': max_width,
            'samples': count, 'median_ms': round(statistics.median(timings),2),
            'p95_ms': round(timings[math.ceil(.95 * count)-1],2),
            'estimated_analyzer_fps': round(1000 / statistics.median(timings), 2),
            'note': 'Synthetic analysis only; excludes video decoding, GUI and camera latency'}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--width', type=int, default=640)
    parser.add_argument('--height', type=int, default=360)
    parser.add_argument('--frames', type=int, default=8)
    parser.add_argument('--max-width', type=int, default=0)
    args = parser.parse_args()
    try:
        report = benchmark(args.width, args.height, args.max_width or None, args.frames)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))

if __name__ == '__main__':
    main()
