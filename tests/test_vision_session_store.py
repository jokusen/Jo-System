import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from JoLight.vision_session_store import VisionSessionStore, read_show_session


class VisionSessionStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = VisionSessionStore(self.root)

    def test_same_second_shows_preserved(self):
        with patch("JoLight.vision_session_store.time.time", return_value=1000):
            first = self.store.save_show_session({"frames": 2, "score": 73}, {"scene": "one"})
            second = self.store.save_show_session({"frames": 3, "score": 82})
        self.assertNotEqual(first, second)
        self.assertEqual(read_show_session(first)["summary"]["frames"], 2)
        self.assertEqual(read_show_session(second)["summary"]["frames"], 3)
        self.assertEqual(len(list((self.root / "sessions").glob("show_*.json"))), 2)

    def test_occupied_show_name_does_not_replace_existing_file(self):
        with patch("JoLight.vision_session_store.time.strftime", return_value="fixed"), patch(
                "JoLight.vision_session_store.uuid.uuid4") as identifier:
            identifier.return_value.hex = "same"
            first = self.store.save_show_session({"frames": 2, "score": 73})
            before = first.read_bytes()
            with self.assertRaises(FileExistsError):
                self.store.save_show_session({"frames": 3, "score": 82})
        self.assertEqual(first.read_bytes(), before)
        self.assertEqual(list((self.root / "sessions").iterdir()), [first])

    def test_rig_roundtrip_missing_coordinates_and_camera_record(self):
        self.assertIsNone(self.store.load_rig_map())
        entries = [{"fixture": "one", "screen_x": .4, "screen_y": .8, "confidence": .8},
                   {"fixture": "two", "screen_x": None, "screen_y": None, "confidence": 0}]
        self.store.save_rig_map(entries, {"id": "test", "source": "usb"}, (0, 0, 1, 1))
        value = self.store.load_rig_map()
        self.assertEqual(value["fixtures"], entries)
        self.assertEqual(value["camera_index"]["id"], "test")

    def test_corrupt_is_not_missing(self):
        (self.root / "rig_camera_map.json").write_text("{")
        with self.assertRaises(ValueError):
            self.store.load_rig_map()

    def test_invalid_rig_preserves_previous(self):
        entry = {"fixture": "a", "screen_x": .4, "screen_y": .5, "confidence": .6}
        path = self.store.save_rig_map([entry], 0, (0, 0, 1, 1))
        before = path.read_bytes()
        for bad in ([dict(entry, screen_y=None)], [entry, entry],
                    [dict(entry, confidence=True)], [dict(entry, screen_x=2)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.store.save_rig_map(bad, 0, (0, 0, 1, 1))
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(ValueError):
            self.store.save_rig_map([entry], 0, (.8, .8, .2, .2))

    def test_show_legacy_metadata_private_reference_not_followed(self):
        path = self.root / "show_legacy.json"
        path.write_text(json.dumps({"version": 1, "created_at": 1000, "metadata": {"video": "/no/such/file"},
                                    "summary": {"frames": 0, "score": 0}, "privacy": "No raw video stored by default."}))
        self.assertEqual(read_show_session(path)["summary"]["frames"], 0)

    def test_invalid_show_not_written(self):
        for summary in ({"frames": True, "score": 1}, {"frames": 1, "score": float("nan")},
                        {"frames": -1, "score": 0}, {"frames": 1, "score": 105},
                        {"frames": 1, "score": 20, "beat_alignment": 2}):
            with self.subTest(summary=summary), self.assertRaises(ValueError):
                self.store.save_show_session(summary)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_json_duplicate_keys_and_symlink(self):
        path = self.root / "show_legacy.json"
        path.write_text('{"version":1,"version":1,"created_at":12,"metadata":{},"summary":{"frames":0,"score":0}}')
        with self.assertRaises(ValueError):
            read_show_session(path)
        target = self.root / "target.json"
        target.write_text("{}")
        (self.root / "rig_camera_map.json").symlink_to(target)
        with self.assertRaises(ValueError):
            self.store.save_rig_map([], 0, (0, 0, 1, 1))
        self.assertEqual(target.read_text(), "{}")


if __name__ == "__main__":
    unittest.main()
