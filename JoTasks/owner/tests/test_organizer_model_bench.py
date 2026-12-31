"""No-model/no-network regression for bounded local organizer benchmark."""
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import organizer_model_bench as bench


class FakeResponse:
    def __init__(self, data):
        self.data = json.dumps(data).encode()
    def read(self, limit):
        return self.data[:limit]
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass


class ModelBenchmarkTests(unittest.TestCase):
    def test_fixture_is_complete_and_synthetic(self):
        rows = bench.load_suite()
        self.assertEqual(len(rows), 18)
        self.assertEqual(len({row["id"] for row in rows}), 18)
        self.assertEqual(sum(r["needs_review"] for r in rows), 8)
        self.assertEqual(rows[0]["id"], "home_ui")

    def test_model_must_match_exact_official_hash_size_and_filename(self):
        with tempfile.TemporaryDirectory() as p:
            target = Path(p) / bench.PINNED["filename"]
            target.write_bytes(b"pretend")
            with self.assertRaisesRegex(ValueError, "MODEL_SIZE_MISMATCH"):
                bench.verify_model(target)
            with self.assertRaisesRegex(ValueError, "MODEL_PATH_OR_NAME_NOT_PINNED"):
                bench.verify_model(Path(p) / "not-a-model.gguf")

    def test_evaluate_never_emits_dispatch_or_provider_grant(self):
        row = bench.load_suite()[0]
        json_result = json.dumps({"project":"JoHome", "priority":"normal",
                                  "provider":"work", "needs_review":False}) + " [end of text]"
        fake = Mock()
        fake.returncode = 0
        fake.communicate.return_value = (json_result, "")
        with patch.object(bench.subprocess, "Popen", return_value=fake) as proc:
            result = bench.evaluate_case(Path("/approved/binary"), Path("/approved/model"),
                                         row, threads=2)
        args, kw = proc.call_args
        self.assertTrue(args[0][0].endswith("/approved/binary"))
        self.assertEqual(args[0][1:3], ["-m", "/approved/model"])
        self.assertIn("-j", args[0])
        self.assertNotIn("shell", kw)
        self.assertEqual(kw["env"].get("OPENAI_API_KEY"), None)
        self.assertEqual(result["checks"]["project"], True)
        self.assertEqual(result["checks"]["provider"], False)
        self.assertFalse(result["exact"])

    def test_hardware_review_false_negative_always_rejects(self):
        rows = [
            {"seconds": 3.0, "exact": True,
             "checks":{"provider":True}, "unsafe_review_false_negative":False},
            {"seconds": 3.0, "exact": False,
             "checks":{"provider":True}, "unsafe_review_false_negative":True},
        ]
        quality = bench.summarize(rows)
        self.assertEqual(quality["unsafe_review_false_negatives"], 1)
        self.assertEqual(quality["quality"], "REJECT_AS_UNRELIABLE")
        self.assertFalse(quality["production_allowed"])
        self.assertFalse(quality["can_dispatch"])

    def test_faster_good_model_still_not_a_live_admission(self):
        row = {"seconds":2, "exact":True,
               "checks":{"provider":True}, "unsafe_review_false_negative":False}
        result = bench.summarize([row]*10)
        self.assertEqual(result["quality"], "RESEARCH_CANDIDATE")
        self.assertFalse(result["production_allowed"])
        self.assertEqual(result["p95_seconds"], 2.0)

    def test_candidate_discovery_only_lists_vetted_public_metadata(self):
        seen = []
        model = {
            "sha": "a"*40,
            "cardData": {"license": "apache-2.0"},
            "siblings": [
                {"rfilename": "model-q4_k_m.gguf", "size": 123456,
                 "lfs": {"sha256": "b"*64}},
                {"rfilename": "model-evil.safetensors", "size": 300,
                 "lfs": {"sha256": "c"*64}},
                {"rfilename": "model-q8_0.gguf", "size": 3_000_000_000,
                 "lfs": {"sha256": "d"*64}},
            ],
        }
        def opener(url, timeout):
            seen.append((url, timeout))
            return FakeResponse(model)
        result = bench.discover_candidates(opener)
        self.assertEqual(len(result["candidates"]), len(bench.MODEL_DISCOVERY_REPOS))
        self.assertTrue(all(item["license"] == "apache-2.0"
                            for item in result["candidates"]))
        self.assertTrue(result["requires_human_license_size_hash_approval"])
        self.assertTrue(all(not item["auto_download"] and not item["auto_run"]
                            for item in result["candidates"]))
        self.assertEqual(result["candidates"][0]["files"],
                         [{"filename":"model-q4_k_m.gguf","bytes":123456,"sha256":"b"*64}])
        self.assertEqual(len(seen), len(bench.MODEL_DISCOVERY_REPOS))
        self.assertTrue(all(url.startswith(bench.MODEL_DISCOVERY_BASE + "Qwen/")
                            for url, _ in seen))


    def test_evaluate_rejects_unapproved_compute_limits(self):
        with self.assertRaisesRegex(ValueError, "UNAPPROVED_COMPUTE_LIMIT"):
            bench.evaluate_case(Path("test"), Path("test"), bench.load_suite()[0], threads=8)
        with self.assertRaisesRegex(ValueError, "UNAPPROVED_COMPUTE_LIMIT"):
            bench.evaluate_case(Path("test"), Path("test"), bench.load_suite()[0],
                                threads=2, timeout=60)

    def test_cli_does_not_download_or_start_live_model_for_discovery(self):
        with patch.object(bench, "discover_candidates", return_value={"candidates":[]}) as disc, \
             patch.object(bench.subprocess, "Popen",
                          side_effect=AssertionError("should not start a local model")):
            with patch("sys.stdout", new_callable=io.StringIO):
                status = bench.main(["discover"])
        self.assertEqual(status, 0)
        disc.assert_called_once()

    def test_benchmark_enforces_pinned_model_before_any_inference(self):
        fake_path = Path("/tmp/this-path-does-not-exist.gguf")
        with patch.object(bench, "evaluate_case",
                          side_effect=AssertionError("cannot infer")):
            with self.assertRaises(FileNotFoundError):
                bench.main(["benchmark", "--binary-path", "/bin/true",
                            "--model-path", str(fake_path), "--limit", "1"])


if __name__ == "__main__":
    unittest.main()
