import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from JoHome import network_inventory as inv


def interface(name="example0", address="10.77.88.15", prefix=24, oper="UP"):
    return {"ifname": name, "operstate": oper,
            "addr_info": [{"family": "inet", "local": address, "prefixlen": prefix}]}


class NetworkInventoryTests(unittest.TestCase):
    def test_only_explicit_direct_private_subnet(self):
        rows = [interface(), interface("example1", "10.77.89.15"),
                interface("example2", "10.77.90.15", oper="DOWN"),
                interface("example3", "10.77.91.15", prefix=16)]
        selected = inv.attached_allowed_subnets(rows, ["10.77.88.0/24"])
        self.assertEqual(selected, {"10.77.88.0/24": "example0"})
        self.assertEqual(inv.attached_allowed_subnets(rows, []), {})
        self.assertEqual(inv.attached_allowed_subnets(rows, ["10.77.90.0/24"]), {})
        self.assertEqual(inv.attached_allowed_subnets(rows, ["10.77.91.0/24"]), {})
        self.assertEqual(inv.attached_allowed_subnets(rows + [interface("example4")],
                                                      ["10.77.88.0/24"]), {})

    def test_reject_public_noncanonical_wide_and_excess(self):
        for value in (["203.0.113.0/24"], ["10.77.88.15/24"],
                      ["10.77.0.0/16"], ["10.77.88.0/24"] * 3):
            with self.subTest(value=value), self.assertRaises(ValueError):
                inv.validate_subnets(value)

    def test_passive_default_has_no_probes(self):
        with patch.object(inv, "ip_json", side_effect=[([interface()], None), ([], None), ([], None), ([], None)]) as tables, \
             patch.object(inv, "scan_known_subnets") as scan, patch.object(inv, "mdns_browse") as mdns:
            report = inv.collect_inventory([], False)
        self.assertEqual(tables.call_count, 4)
        scan.assert_not_called()
        mdns.assert_not_called()
        self.assertEqual(report["mode"], "passive_only")
        self.assertEqual(report["scope"], [])
        self.assertFalse(report["safety"]["nonresponse_means_offline"])
        self.assertEqual(report["mdns"], {"status": "not_requested"})

    def test_unattached_scope_does_not_probe(self):
        with patch.object(inv, "ip_json", side_effect=[([interface()], None), ([], None), ([], None), ([], None)]), \
             patch.object(inv, "scan_known_subnets") as scan:
            report = inv.collect_inventory(["10.77.89.0/24"], False)
        scan.assert_not_called()
        self.assertIn("scan", report["errors"])

    def test_scan_targets_once_and_interface_bound(self):
        with patch.object(inv.shutil, "which", return_value="/usr/bin/ping"), \
             patch.object(inv, "ping_one", side_effect=lambda ip, iface: (ip, ip.endswith(".3"))) as ping:
            found, err = inv.scan_known_subnets({"10.77.88.0/24": "example0"})
        self.assertIsNone(err)
        self.assertEqual(found, ["10.77.88.3"])
        self.assertEqual(len(ping.call_args_list), 254)
        self.assertEqual(len({x.args[0] for x in ping.call_args_list}), 254)
        self.assertEqual({x.args[1] for x in ping.call_args_list}, {"example0"})

    def test_private_exclusive_output(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "new.json"
            inv.write_report(target, {"schema": "test"})
            self.assertEqual(json.loads(target.read_text()), {"schema": "test"})
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            with self.assertRaises(FileExistsError):
                inv.write_report(target, {"schema": "changed"})
            self.assertEqual(json.loads(target.read_text()), {"schema": "test"})

    def test_invalid_ip_output_is_not_empty_success(self):
        for stdout in ("{}", "null", "[1]", "garbage"):
            with patch.object(inv, "command", return_value={"returncode": 0, "stdout": stdout}):
                rows, err = inv.ip_json(["address", "show"])
            self.assertEqual(rows, [])
            self.assertTrue(err)

    def test_probe_execution_error_is_not_an_ordinary_nonresponse(self):
        with patch.object(inv.shutil, "which", return_value="/usr/bin/ping"), \
             patch.object(inv, "ping_one", side_effect=lambda ip, iface: (ip, None if ip.endswith(".4") else ip.endswith(".3"))):
            found, err = inv.scan_known_subnets({"10.77.88.0/24": "example0"})
        self.assertEqual(found, ["10.77.88.3"])
        self.assertTrue(err)

    def test_truncated_mdns_not_reported_complete(self):
        with patch.object(inv.shutil, "which", return_value="/usr/bin/avahi-browse"), \
             patch.object(inv, "command", return_value={"returncode": 0, "stdout": "a\n" * 501}):
            report = inv.mdns_browse()
        self.assertEqual(len(report["lines"]), 500)
        self.assertTrue(report["info"])

    @unittest.skipIf(os.geteuid() == 0, "CLI deliberately refuses root")
    def test_real_cli_with_synthetic_ip_executable(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            script = root / "ip"
            script.write_text("#!" + sys.executable + "\n"
                              "import json,sys\n"
                              "assert sys.argv[1:] in [['-j','address','show'],"
                              "['-j','route','show'],['-j','neigh','show']]\n"
                              "print(json.dumps(" + repr([interface()]) +
                              " if sys.argv[2]=='address' else []))\n")
            script.chmod(0o700)
            target = root / "report.json"
            args = [sys.executable, "-B", "-m", "JoHome.network_inventory", "--out", str(target)]
            env = dict(os.environ, PATH=d)
            result = subprocess.run(args, env=env, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(target.read_text())
            self.assertEqual(report["interfaces"], [interface()])
            self.assertEqual(report["errors"], {})
            self.assertEqual(report["mode"], "passive_only")
            original = target.read_bytes()
            result = subprocess.run(args, env=env, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(target.read_bytes(), original)

    def test_explicit_mDNS_browse_only_when_requested(self):
        with patch.object(inv, "ip_json", side_effect=[([], None)] * 4), \
             patch.object(inv, "mdns_browse", return_value={"lines": ["synthetic"]}) as mdns:
            report = inv.collect_inventory([], True)
        mdns.assert_called_once_with()
        self.assertEqual(report["mdns"], {"lines": ["synthetic"]})


if __name__ == "__main__":
    unittest.main()
