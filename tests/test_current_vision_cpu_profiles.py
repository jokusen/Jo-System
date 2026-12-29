import unittest
from unittest.mock import patch
import numpy as np
from JoLight.vision import FrameAnalyzer

def frame():
    x = np.full((360, 640, 3), 18, dtype=np.uint8)
    x[90:180, 250:370] = (75, 135, 240)
    return x

class PortableVisionCpuTests(unittest.TestCase):
    def test_default_preserves_legacy_quality_and_pixels(self):
        image = frame()
        before = image.copy()
        full = FrameAnalyzer()
        result = full.analyze(image)
        self.assertEqual(full._prev_gray.shape, (360, 640))
        self.assertTrue(0 < result.brightness < 1)
        np.testing.assert_array_equal(image, before)

    def test_explicit_width_limit_preserves_normalized_observations(self):
        image = frame()
        orig = FrameAnalyzer().analyze(image)
        low = FrameAnalyzer(max_width=320)
        test = low.analyze(image)
        self.assertEqual(low._prev_gray.shape, (180, 320))
        self.assertAlmostEqual(test.brightness, orig.brightness, delta=.018)
        self.assertAlmostEqual(test.centroid_x, orig.centroid_x, delta=.03)
        self.assertAlmostEqual(test.centroid_y, orig.centroid_y, delta=.03)

    def test_numpy_only_fallback_without_cv2(self):
        with patch('JoLight.vision.cv2', None):
            analyzer = FrameAnalyzer(max_width=320)
            result = analyzer.analyze(frame())
            self.assertEqual(analyzer._prev_gray.shape, (180, 320))
            self.assertGreater(result.bright_fraction, 0)
            self.assertGreaterEqual(analyzer.analyze(frame()).motion, 0.0)

    def test_small_frames_are_never_upscaled(self):
        small = frame()[::4, ::4].copy()
        analyzer = FrameAnalyzer(max_width=320)
        analyzer.analyze(small)
        self.assertEqual(analyzer._prev_gray.shape, (90, 160))
