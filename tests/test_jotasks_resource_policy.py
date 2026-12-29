"""Synthetic-only planning tests. Never reads host devices or runs jobs."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from JoTasks.resource_policy import (HostSnapshot, JobSpec, ExternalBudget,
                             snapshot_from_proc, decide)
from JoTasks.telemetry import event


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.host = HostSnapshot(8, 8192, 0.9, True, "inactive")
        self.job = JobSpec("test", cpu_threads=2, ram_mib=512)

    def test_cpu_local(self):
        self.assertEqual(decide(self.job, self.host).route, "local")

    def test_unstable_defers(self):
        self.assertEqual(decide(self.job, HostSnapshot(8, 8192, 0.2)).route, "defer")

    def test_rescue_protects_io_even_if_host_stable(self):
        job = JobSpec("analysis", io_heavy=True)
        for state in ("active", "unknown"):
            with self.subTest(state=state):
                self.assertEqual(decide(job, HostSnapshot(8, 8192, 0.2, True, state)).route, "defer")

    def test_unknown_gpu_does_not_assume_gpu_support(self):
        self.assertEqual(decide(JobSpec("analysis", gpu_required=True), self.host).route, "defer")

    def test_resource_shortage_defers(self):
        self.assertEqual(decide(JobSpec("test", ram_mib=7800), self.host).route, "defer")
        self.assertEqual(decide(self.job, HostSnapshot(8, 8192, 12, True, "inactive")).route, "defer")

    def test_unknown_kind_blocks(self):
        self.assertEqual(decide(JobSpec("hardware"), self.host).route, "blocked")
        self.assertEqual(decide(JobSpec("shell"), self.host).route, "blocked")

    def test_no_unverified_external_credit(self):
        job = JobSpec("development", expected_local_seconds=9000, external_ok=True,
                      data_class="sanitized", estimated_external_eur=0.5)
        self.assertEqual(decide(job, self.host).route, "defer")
        self.assertEqual(decide(job, self.host, ExternalBudget(True, "codex_api", None, 1)).route, "defer")

    def test_external_only_candidate_with_known_cap(self):
        job = JobSpec("development", expected_local_seconds=9000, external_ok=True,
                      data_class="sanitized", estimated_external_eur=0.5)
        self.assertEqual(decide(job, self.host, ExternalBudget(True, "codex_api", 2, 1)).route,
                         "external_candidate")
        self.assertEqual(decide(job, self.host, ExternalBudget(True, "codex_api", 0.1, 1)).route, "defer")

    def test_private_data_never_cloud(self):
        job = JobSpec("development", expected_local_seconds=9000, external_ok=True,
                      data_class="private", estimated_external_eur=0.2)
        self.assertEqual(decide(job, self.host, ExternalBudget(True, "openai_api", 5, 1)).route, "defer")

    def test_unregistered_provider_not_cloud(self):
        job = JobSpec("development", expected_local_seconds=9000, external_ok=True,
                      data_class="sanitized", estimated_external_eur=0.2)
        self.assertEqual(decide(job, self.host, ExternalBudget(True, "chatgpt_work", 5, 1)).route, "defer")

    def test_parse_proc(self):
        snapshot = snapshot_from_proc("MemTotal: 16000 kB\nMemAvailable: 8192 kB\n",
                                      "1.4 1.2 0.8 1/20 3", 4,
                                      stable=True, rescue_state="inactive")
        self.assertEqual((snapshot.available_ram_mib, snapshot.load_1m, snapshot.cores), (8, 1.4, 4))

    def test_proc_missing_raises(self):
        with self.assertRaises(ValueError):
            snapshot_from_proc("MemFree: 42 kB\n", "0.2 0.2 0.2", 4)

    def test_data_minimal_event(self):
        result = event("job_42", "local", "done", {"duration_ms": 300, "passed": 32},
                       git_revision="a" * 40)
        self.assertEqual(result["metrics"], {"duration_ms": 300, "passed": 32})
        self.assertEqual(result["schema"], "jocontrol-telemetry-v1")

    def test_reject_secrets_or_logs(self):
        with self.assertRaises(ValueError):
            event("job", "local", "done", {"api_token": "secret"})
        with self.assertRaises(ValueError):
            event("job", "local", "done", {"raw_stdout": "/home/music"})
        with self.assertRaises(ValueError):
            event("job", "local", "done", {"cpu_percent": float("nan")})
        with self.assertRaises(ValueError):
            event("../job", "local", "done", {})


if __name__ == "__main__":
    unittest.main()
