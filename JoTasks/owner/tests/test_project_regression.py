"""The fixed reviewed regression profile; all authorizations are test fixtures."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import project_development as development
import project_regression as reg
import project_mobile
import project_test_suite as suite
import test_project_development as owner_fixture


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "sample.py").write_text("sample\n")
        self.digest = hashlib.sha256(json.dumps(
            {"sample.py": hashlib.sha256(b"sample\n").hexdigest()},
            sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def test_exact_inventory(self):
        self.assertEqual(reg.tree_digest(self.root, 1, 100), self.digest)

    def test_content_drift(self):
        (self.root / "sample.py").write_text("changed")
        self.assertNotEqual(reg.tree_digest(self.root, 1, 100), self.digest)

    def test_added_file_and_byte_cap(self):
        with self.assertRaises(ValueError):
            reg.tree_digest(self.root, 1, 2)
        (self.root / "extra").touch()
        with self.assertRaises(ValueError):
            reg.tree_digest(self.root, 1, 100)

    def test_file_link_rejected(self):
        (self.root / "sample.py").rename(self.root / "target")
        (self.root / "sample.py").symlink_to(self.root / "target")
        with self.assertRaises((ValueError, OSError)):
            reg.tree_digest(self.root, 2, 100)

    def test_directory_link_rejected(self):
        (self.root / "linked").symlink_to(self.root)
        with self.assertRaises(ValueError):
            reg.tree_digest(self.root, 1, 100)

    def test_shared_write_and_hardlink_rejected(self):
        p = self.root / "sample.py"
        p.chmod(0o666)
        with self.assertRaises(ValueError):
            reg.tree_digest(self.root, 1, 100)
        p.chmod(0o600)
        os.link(p, self.root / "other")
        with self.assertRaises(ValueError):
            reg.tree_digest(self.root, 2, 100)

    def test_regression_profile_requires_reviewed_digest(self):
        with self.assertRaises(ValueError):
            development.Project.inspect(str(self.root), fixed_test=True, regression_test=True)
        with patch.multiple(reg, FILE_COUNT=1, SOURCE_DIGEST=self.digest):
            p = development.Project.inspect(str(self.root), fixed_test=True, regression_test=True)
            self.assertTrue(p.regression)
            self.assertNotEqual(p.digest(), development.Project.inspect(str(self.root), fixed_test=True).digest())
            (self.root / "sample.py").write_text("drift")
            with self.assertRaises(ValueError):
                p.recheck()

    def test_mobile_description_is_fixed(self):
        self.assertIn(reg.PROFILE, project_mobile.ROUTINES)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.unit = "jotasks-project-" + "a"*32 + ".service"
        self.path = self.root / "receipt.json"
        self.record = dict(run=self.unit, source=reg.SOURCE_DIGEST, tests=reg.TEST_COUNT, verified=True)
        p = patch.object(suite, "scratch_path", return_value=self.root)
        p.start()
        self.addCleanup(p.stop)

    def write(self, **changes):
        self.path.write_text(json.dumps(self.record | changes))
        self.path.chmod(0o600)

    def test_exact_receipt(self):
        self.write()
        self.assertTrue(reg.read_receipt(self.unit))

    def test_wrong_count_source_or_run(self):
        for v in (dict(tests=True), dict(tests=133), dict(source="0"*64), dict(run="other"),
                  dict(verified=False), dict(extra="x")):
            self.write(**v)
            self.assertFalse(reg.read_receipt(self.unit))

    def test_extra_file_rejected(self):
        self.write()
        (self.root / "leftover").touch()
        self.assertFalse(reg.read_receipt(self.unit))

    def test_unsafe_receipt_mode(self):
        self.write()
        self.path.chmod(0o644)
        self.assertFalse(reg.read_receipt(self.unit))


class AdmissionTests(unittest.TestCase):
    """Reuse the actual owner socket and temporary SQLite database."""
    def setUp(self):
        self.fixture = owner_fixture.OwnerTests("test_policy_uses_only_trusted_local_roots_and_operator_key")
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        f = self.fixture
        f.owner_stack.close()
        (f.root / "sample.py").write_text("fixture\n")
        digest = reg.tree_digest(f.root, 1, reg.MAX_BYTES)
        p = patch.multiple(reg, FILE_COUNT=1, SOURCE_DIGEST=digest)
        p.start()
        self.addCleanup(p.stop)
        config = json.loads(f.config.read_text())
        config["projects"]["alpha"] = {"root": str(f.root), "routine": reg.PROFILE}
        f.config.write_text(json.dumps(config))
        f.start_owner()

    def test_queue_is_typed_bounded_and_revocable(self):
        f = self.fixture
        self.assertFalse(f.queue()["ok"])
        generation = f.activate()
        self.assertFalse(f.queue(case="check", value=1)["ok"])
        self.assertFalse(f.queue(command="ignored")["ok"])
        req = "a"*32
        self.assertTrue(f.queue(request_id=req)["ok"])
        self.assertFalse(f.queue(request_id=req)["ok"])
        self.assertTrue(f.queue()["ok"])
        self.assertTrue(f.queue()["ok"])
        self.assertFalse(f.queue()["ok"])
        self.assertTrue(f.send("revoke", f.operator, generation=generation)["ok"])
        self.assertFalse(f.queue()["ok"])

    def test_drift_between_admission_and_claim_denies_start(self):
        import jotasks
        f = self.fixture
        f.activate()
        job = f.queue()["result"]["job_id"]
        (f.root / "sample.py").write_text("changed")
        self.assertFalse(f.queue()["ok"])
        self.assertTrue(jotasks.run_next())
        with jotasks.db() as conn:
            self.assertEqual(tuple(conn.execute("SELECT status,attempts,result FROM jobs WHERE id=?", (job,)).fetchone()),
                             ("cancelled", 0, "START_DENIED"))

    def test_regression_claim_uses_fixed_case_and_no_retry(self):
        import jotasks
        f = self.fixture
        f.activate()
        job = f.queue()["result"]["job_id"]
        owner = jotasks._PROJECT_DEVELOPMENT
        with patch.object(development.resource_gate, "reasons", return_value=()), \
             patch.object(development, "sandbox_argv", return_value=["fixed"]) as argv:
            claimed = owner.claim(job)
        self.assertIsNotNone(claimed)
        self.assertEqual(argv.call_args.kwargs, {"candidate": (reg.CASE, None)})
        with jotasks.db() as conn:
            self.assertEqual(tuple(conn.execute("SELECT case_name,retry_id FROM project_development_jobs WHERE job_id=?", (job,)).fetchone()),
                             (reg.CASE, None))
        # Isolated DB only; no unit was launched. No live cleanup to perform.
        self.assertFalse(owner.active)


class FailedUnitCleanupTests(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        self.unit = "jotasks-project-" + "c"*32 + ".service"
        self.failed = {"LoadState":"loaded", "Description":self.unit, "Transient":"yes",
                       "ActiveState":"failed", "ControlGroup":""}
        self.gone = {"LoadState":"not-found", "ActiveState":"inactive", "ControlGroup":""}
        p = patch.object(development.Path, "lstat", side_effect=FileNotFoundError)
        p.start(); self.addCleanup(p.stop)
        self.command = patch.object(development, "cgroup_command",
                                    return_value=SimpleNamespace(returncode=0))
        self.command_mock = self.command.start()
        self.addCleanup(self.command.stop)

    def test_exact_empty_failed_unit_is_reset_and_rechecked(self):
        with patch.object(development, "unit_props", side_effect=[self.failed, self.failed, self.gone]):
            development.stop_unit(self.unit)
        self.assertEqual([x.args[2] for x in self.command_mock.call_args_list],
                         ["stop", "reset-failed"])

    def test_foreign_description_never_stopped(self):
        with patch.object(development, "unit_props", return_value=self.failed | {"Description":"foreign"}):
            with self.assertRaises(ValueError):
                development.stop_unit(self.unit)
        self.command_mock.assert_not_called()

    def test_residual_scratch_prevents_reset(self):
        with patch.object(development, "unit_props", side_effect=[self.failed,self.failed]), \
             patch.object(development.Path, "lstat", side_effect=[FileNotFoundError, FileNotFoundError, object()]):
            with self.assertRaises(ValueError):
                development.stop_unit(self.unit)
        self.assertEqual([x.args[2] for x in self.command_mock.call_args_list], ["stop"])

    def test_foreign_readback_prevents_reset(self):
        with patch.object(development, "unit_props", side_effect=[self.failed,self.failed | {"Transient":"no"}]):
            with self.assertRaises(ValueError):
                development.stop_unit(self.unit)
        self.assertEqual([x.args[2] for x in self.command_mock.call_args_list], ["stop"])


class StopReadbackTests(unittest.TestCase):
    """Unknown cleanup evidence must not retire an interrupted job."""
    def setUp(self):
        from types import SimpleNamespace
        self.unit = "jotasks-project-" + "d"*32 + ".service"
        self.gone = {"LoadState":"not-found","ActiveState":"inactive","ControlGroup":""}
        self.active = {"LoadState":"loaded","ActiveState":"active","Description":self.unit,
                       "Transient":"yes","ControlGroup":""}
        for target, name, args in (
            (development.Path, "exists", {"return_value":False}),
            (development.os.path, "lexists", {"return_value":False}),
            (development.Path, "lstat", {"side_effect":FileNotFoundError}),
        ):
            p=patch.object(target,name,**args)
            p.start(); self.addCleanup(p.stop)
        p=patch.object(development,"cgroup_command",return_value=SimpleNamespace(returncode=0))
        self.command=p.start(); self.addCleanup(p.stop)

    def test_not_found_inactive_required(self):
        with patch.object(development,"unit_props",return_value=self.gone|{"ActiveState":"active"}):
            with self.assertRaises(ValueError):
                development.stop_unit(self.unit)
        self.command.assert_not_called()

    def test_not_found_explicit_empty_group_required(self):
        for props in (self.gone|{"ControlGroup":"/unexpected"},
                      {"LoadState":"not-found","ActiveState":"inactive"}):
            with self.subTest(props=props), patch.object(development,"unit_props",return_value=props):
                with self.assertRaises(ValueError):
                    development.stop_unit(self.unit)
        self.command.assert_not_called()

    def test_absence_permission_error_denies(self):
        with patch.object(development,"unit_props",return_value=self.gone), \
             patch.object(development.Path,"lstat",side_effect=PermissionError):
            with self.assertRaises((OSError,ValueError)):
                development.stop_unit(self.unit)
        self.command.assert_not_called()

    def test_dangling_group_entry_is_not_absent(self):
        from types import SimpleNamespace
        import stat
        with patch.object(development,"unit_props",return_value=self.gone), \
             patch.object(development.Path,"lstat",return_value=SimpleNamespace(st_mode=stat.S_IFLNK)):
            with self.assertRaises(ValueError):
                development.stop_unit(self.unit)
        self.command.assert_not_called()

    def test_not_found_changed_on_recheck_denies(self):
        with patch.object(development,"unit_props",side_effect=[self.gone,self.active]):
            with self.assertRaises(ValueError):
                development.stop_unit(self.unit)
        self.command.assert_not_called()

    def test_not_found_stable_and_absent_succeeds(self):
        with patch.object(development,"unit_props",return_value=self.gone):
            development.stop_unit(self.unit)
        self.command.assert_not_called()

    def test_stop_unknown_group_field_denies(self):
        bad={"LoadState":"not-found","ActiveState":"inactive"}
        with patch.object(development,"unit_props",side_effect=[self.active,bad]):
            with self.assertRaises(ValueError):
                development.stop_unit(self.unit)
        self.assertEqual([x.args[2] for x in self.command.call_args_list],["stop"])

    def test_stop_residual_scratch_denies(self):
        from types import SimpleNamespace
        import stat
        with patch.object(development,"unit_props",side_effect=[self.active,self.gone]), \
             patch.object(development.Path,"lstat",side_effect=[
                 FileNotFoundError,FileNotFoundError,SimpleNamespace(st_mode=stat.S_IFLNK)]):
            with self.assertRaises(ValueError):
                development.stop_unit(self.unit)
        self.assertEqual([x.args[2] for x in self.command.call_args_list],["stop"])
