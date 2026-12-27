import os
import struct
import zlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from JoLight.recognition_dataset import RecognitionDatasetWriter, inspect_dataset
from JoLight.vision_autonomy import LongLearningPlan, LongLearningSettings, MODE_DATASET, MODE_SINGLE


class RecognitionImagesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.images = tuple(np.full((16, 16, 3), (0, 0, v), dtype=np.uint8) for v in (0, 128, 255))

    def start(self, enabled=True, mode=MODE_DATASET, limit=2_000_000_000):
        plan = LongLearningPlan.create(LongLearningSettings(mode, ("demo",), 60,
                                                            save_detection_images=enabled), 100)
        writer = RecognitionDatasetWriter(self.root, plan.snapshot(100), 0, max_image_bytes=limit)
        return writer, writer.append("locator", "demo", {})[1]

    def test_explicit_opt_in_and_matching_locator(self):
        w, ident = self.start(False)
        with self.assertRaises(ValueError):
            w.save_detection_images(ident, self.images)
        self.assertFalse((w.directory / "images").exists())

    def test_png_fallback_complete_and_no_overwrite(self):
        w, ident = self.start()
        with patch.dict("sys.modules", {"cv2": None}):
            paths = w.save_detection_images(ident, self.images)
            self.assertEqual(len(paths), 3)
            self.assertTrue(all(p.read_bytes().startswith(b"\x89PNG\r\n\x1a\n") for p in paths))
            before = [p.read_bytes() for p in paths]
            png = before[1]
            pos, payload = 8, b""
            while pos < len(png):
                size = struct.unpack(">I", png[pos:pos+4])[0]
                if png[pos+4:pos+8] == b"IDAT":
                    payload += png[pos+8:pos+8+size]
                pos += size + 12
            self.assertEqual(zlib.decompress(payload), (b"\x00" + bytes((128, 0, 0)) * 16) * 16)
            with self.assertRaises(ValueError):
                w.save_detection_images(ident, self.images)
        self.assertEqual([p.read_bytes() for p in paths], before)
        report = inspect_dataset(w.directory, include_images=True)
        self.assertEqual(report["reported_image_sets"], 1)
        self.assertEqual(report["image_inventory"]["count_status"], "matches")
        self.assertEqual(report["image_inventory"]["complete_sets"], 1)
        self.assertFalse(report["image_content_verified"])

    def test_limit_before_write(self):
        w, ident = self.start(limit=1)
        with patch.dict("sys.modules", {"cv2": None}):
            self.assertEqual(w.save_detection_images(ident, self.images), [])
        self.assertFalse((w.directory / "images").exists())
        self.assertEqual(inspect_dataset(w.directory)["reported_image_sets"], 0)

    def test_wrong_kind_unknown_sample_or_bad_images(self):
        w, ident = self.start()
        other = w.append("calibration", "demo", {})[1]
        for sample, images in ((other, self.images), ("../escape", self.images),
                               (ident, self.images[:1]), (ident, tuple(x.astype(float) for x in self.images)),
                               (ident, (self.images[0], self.images[1], np.zeros((2,2,3), dtype=np.uint8)))):
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                w.save_detection_images(sample, images)
        self.assertFalse((w.directory / "images").exists())

    def test_other_learning_mode_never_saves_images(self):
        w, ident = self.start(mode=MODE_SINGLE)
        with self.assertRaises(ValueError):
            w.save_detection_images(ident, self.images)

    def test_missing_manifest_update_exposes_files_but_no_false_claim(self):
        w, ident = self.start()
        with patch.dict("sys.modules", {"cv2": None}), patch(
                "JoLight.recognition_dataset._atomic_json", side_effect=OSError("test")):
            with self.assertRaises(OSError):
                w.save_detection_images(ident, self.images)
        report = inspect_dataset(w.directory, include_images=True)
        self.assertEqual(report["reported_image_sets"], 0)
        self.assertEqual(report["image_inventory"]["complete_sets"], 1)
        self.assertEqual(report["image_inventory"]["count_status"], "mismatch")
        with self.assertRaises(RuntimeError):
            w.append("locator", "demo", {})

    def test_partial_publish_never_reports_complete(self):
        w, ident = self.start()
        real_link = os.link
        def fail_second(source, target):
            if "_on." in str(target):
                raise OSError("test interrupted publication")
            real_link(source, target)
        with patch.dict("sys.modules", {"cv2": None}), patch(
                "JoLight.recognition_images.os.link", side_effect=fail_second):
            with self.assertRaises(OSError):
                w.save_detection_images(ident, self.images)
        result = inspect_dataset(w.directory, include_images=True)
        self.assertEqual(result["reported_image_sets"], 0)
        self.assertEqual(result["image_inventory"]["partial_sets"], 1)
        self.assertEqual(result["image_inventory"]["count_status"], "unverified")
        self.assertEqual(len(list((w.directory / "images").iterdir())), 1)
        with self.assertRaises(RuntimeError):
            w.save_detection_images(ident, self.images)

    def test_partial_and_unassociated_files_not_counted_as_complete(self):
        w, ident = self.start()
        with patch.dict("sys.modules", {"cv2": None}):
            paths = w.save_detection_images(ident, self.images)
        paths[0].unlink()
        (w.directory / "images" / "unknown_off.png").write_bytes(b"test")
        report = inspect_dataset(w.directory, include_images=True)["image_inventory"]
        self.assertEqual(report["partial_sets"], 1)
        self.assertEqual(report["unassociated_sets"], 1)
        self.assertEqual(report["count_status"], "unverified")

    def test_real_opencv_jpeg_decodes(self):
        try:
            import cv2
        except ImportError:
            self.skipTest("OpenCV not installed")
        w, ident = self.start()
        paths = w.save_detection_images(ident, self.images)
        self.assertEqual(len(paths), 3)
        for expected, path in zip(self.images, paths):
            self.assertEqual(path.suffix, ".jpg")
            decoded = cv2.imread(str(path))
            self.assertEqual(decoded.shape, expected.shape)
            self.assertLess(float(np.abs(decoded.astype(float) - expected).mean()), 5)


if __name__ == "__main__":
    unittest.main()
