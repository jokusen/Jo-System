"""Pure synthetic model catalog tests: never download or execute weights."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import organizer_metadata_watch as watch


def metadata(sha="a"*40, license_id="apache-2.0"):
    return {
        "sha": sha,
        "cardData": {"license": license_id},
        "siblings": [
            {"rfilename": "Qwen3-1.7B-Q8_0.gguf", "size": 1_834_426_016,
             "lfs": {"sha256": "1"*64}},
            {"rfilename": "Qwen3-1.7B.safetensors", "size": 1_000,
             "lfs": {"sha256": "2"*64}},
            {"rfilename": "Qwen3-1.7B-Q4_K_M.gguf", "size": 3_000_000_000,
             "lfs": {"sha256": "3"*64}},
        ],
    }


class MetadataWatchTests(unittest.TestCase):
    def test_four_official_repositories_are_fixed(self):
        self.assertEqual(len(watch.REPOS), 4)
        self.assertTrue(all(x.startswith("Qwen/") and x.endswith("-GGUF")
                            for x in watch.REPOS))
        self.assertTrue(watch.API_ROOT.startswith("https://huggingface.co/"))

    def test_scan_first_baseline_only_metadata_and_private_report(self):
        with tempfile.TemporaryDirectory() as home:
            directory = Path(home) / "catalog"
            got = []
            def fake(repo):
                got.append(repo)
                return metadata()
            result = watch.scan(fake, directory, datetime(2026,11,11,tzinfo=timezone.utc))
            self.assertEqual(got, list(watch.REPOS))
            self.assertFalse(result["previous_available"])
            self.assertEqual(result["changed_repositories"], [])
            self.assertFalse(result["auto_download"])
            self.assertFalse(result["auto_test"])
            self.assertFalse(result["auto_provider_dispatch"])
            self.assertFalse(result["auto_promotion"])
            self.assertEqual(len(result["candidates"]), 4)
            candidate = result["candidates"][0]
            self.assertEqual(candidate["files"], [{
                "name": "Qwen3-1.7B-Q8_0.gguf",
                "size": 1834426016, "sha256": "1"*64,
            }])
            self.assertFalse(candidate["execute"])
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            only = list(directory.glob("candidates-*.json"))
            self.assertEqual(len(only), 1)
            self.assertEqual(only[0].stat().st_mode & 0o777, 0o600)

    def test_scan_detects_only_genuine_revision_change(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            t = datetime(2026,11,11,tzinfo=timezone.utc)
            watch.scan(lambda repo: metadata(), directory, t)
            def changed(repo):
                return metadata("b"*40 if repo == watch.REPOS[2] else "a"*40)
            later = watch.scan(changed, directory, t + timedelta(minutes=1))
            self.assertTrue(later["previous_available"])
            self.assertEqual(later["changed_repositories"], [watch.REPOS[2]])
            self.assertEqual(len(list(directory.glob("candidates-*.json"))), 2)

    def test_rejects_model_unexpected_license_without_executing(self):
        with tempfile.TemporaryDirectory() as temp:
            candidate = watch.scan(lambda _: metadata(license_id="research-only"),
                                   Path(temp))["candidates"][0]
            self.assertEqual(candidate["status"], "LICENSE_REVIEW_REQUIRED")
            self.assertFalse(candidate["download"])
            self.assertFalse(candidate["execute"])
            self.assertFalse(candidate["promote"])

    def test_invalid_metadata_refused_without_partial_report(self):
        with tempfile.TemporaryDirectory() as temp:
            for invalid in (
                {"sha":"bad", "cardData":{"license":"apache-2.0"},
                 "siblings":[]},
                {"sha":"a"*40, "cardData":{"license":"apache-2.0"},
                 "siblings":None},
                {"sha":"a"*40,"cardData":{"license":"apache-2.0"},
                 "siblings":[{}]*101},
            ):
                with self.subTest(payload=str(invalid)[:50]):
                    with self.assertRaises(ValueError):
                        watch.scan(lambda _: invalid, Path(temp))
            self.assertEqual(list(Path(temp).glob("candidates-*.json")), [])

    def test_clock_collision_never_overwrites_existing_report(self):
        with tempfile.TemporaryDirectory() as temp:
            t=datetime(2026,11,11,tzinfo=timezone.utc)
            watch.scan(lambda _:metadata(), Path(temp), t)
            with self.assertRaises(FileExistsError):
                watch.scan(lambda _:metadata("b"*40), Path(temp), t)
            contents = list(Path(temp).glob("candidates-*.json"))
            self.assertEqual(len(contents),1)
            report=json.loads(contents[0].read_text(encoding="utf8"))
            self.assertEqual(report["candidates"][0]["revision"],"a"*40)

    def test_symlink_report_dir_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            actual=root/"actual"
            actual.mkdir()
            link=root/"link"
            link.symlink_to(actual, target_is_directory=True)
            with self.assertRaisesRegex(ValueError,"SYMLINK"):
                watch.scan(lambda _:metadata(),link)
            self.assertEqual(list(actual.iterdir()),[])

    def test_user_timer_is_metadata_only_and_has_resource_limits(self):
        directory = (Path(__file__).parent.parent / "ops" /
                     "organizer-modelcatalog")
        service = (directory / "jocontrol-model-catalog.service.in").read_text()
        timer = (directory / "jocontrol-model-catalog.timer").read_text()
        self.assertIn("ExecStart=/usr/bin/python3 __RELEASE_DIR__/organizer_metadata_watch.py",
                      service)
        self.assertIn("ReadWritePaths=__STATE_DIR__", service)
        self.assertIn("ProtectSystem=strict", service)
        self.assertIn("ProtectHome=read-only", service)
        self.assertIn("NoNewPrivileges=yes", service)
        self.assertIn("MemoryMax=128M", service)
        self.assertIn("CPUQuota=25%", service)
        self.assertIn("InaccessiblePaths=", service)
        self.assertIn("Persistent=false", timer)
        self.assertIn("OnCalendar=Sun", timer)
        self.assertNotIn("/opt/jotasks-managed/owner", service)
        self.assertNotIn("organizer_model_bench.py", service)
        self.assertNotIn("model=bench", service)
        self.assertNotIn("PrivateDevices=yes", service)

    def test_transport_disallows_proxy_and_redirect(self):
        handler=watch.NoRedirect()
        with self.assertRaisesRegex(ValueError,"REDIRECT"):
            handler.redirect_request(None,None,302,"Found",{},
                                     "https://example.com/weights.gguf")
        self.assertRaisesRegex(ValueError,"ALLOWLIST", watch._fetch_one,
                               "attacker/evil-model")

    def test_does_not_consume_api_credentials_or_start_models(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict("os.environ",{"OPENAI_API_KEY":"fake","GH_TOKEN":"fake"}), \
             patch("subprocess.Popen",side_effect=AssertionError("must not run models")):
            report=watch.scan(lambda _:metadata(),Path(tmp))
            self.assertEqual(len(report["candidates"]),4)
            data=json.dumps(report)
            self.assertNotIn("fake",data)
            self.assertFalse(report["auto_provider_dispatch"])


if __name__=="__main__":
    unittest.main()
