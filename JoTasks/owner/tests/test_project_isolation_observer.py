"""Independent metadata parser fixtures; no devices or privileged calls."""
from pathlib import Path
import unittest
from unittest.mock import patch
import project_isolation_observer as i

SOURCE=Path("/home/user/project")
SCRATCH=Path("/run/user/1000/jotasks-project-fixture")
RUNTIME=Path("/home/user/runtime/bin")
ARG0=Path("/home/user/.codex/tmp/arg0-linux")

def row(target,opts="ro,nosuid,nodev",fs="tmpfs"):
    return target,frozenset(opts.split(",")),fs

ROWS=[row("/"),row("/dev"),row("/dev/null","rw,nosuid","devtmpfs"),
      row("/usr",fs="ext4"),row("/etc",fs="ext4"),row(str(SOURCE),fs="ext4"),
      row(str(SCRATCH)),row(str(SCRATCH),"rw,nosuid,nodev"),
      row(str(SCRATCH/".git")),row(str(RUNTIME),fs="ext4"),
      row(str(ARG0/"codex-arg0ab12"),fs="ext4"),
      row("/proc","rw,nosuid,nodev,noexec","proc")]

class ObserverTests(unittest.TestCase):
    def check(self,rows):
        i.assess_mounts(rows,SOURCE,SCRATCH,RUNTIME,ARG0)
    def test_exact_mount_layout(self):
        self.check(ROWS)
    def test_unexpected_and_writable_mounts(self):
        for extra in (row("/home/user"),row("/mnt/rescue"),
                      row(str(SOURCE),"rw,nosuid,nodev","ext4"),
                      row(str(RUNTIME),"rw,nosuid,nodev","ext4"),
                      row("/dev/sda","ro,nosuid","devtmpfs"),
                      row("/proc","rw,nosuid","proc"),
                      row(str(SCRATCH),"rw,nosuid,nodev","ext4")):
            with self.subTest(extra=extra),self.assertRaises(ValueError):self.check(ROWS+[extra])
    def test_missing_and_duplicate_writable_scratch(self):
        with self.assertRaises(ValueError):self.check([r for r in ROWS if r[0]!="/dev"])
        with self.assertRaises(ValueError):self.check(ROWS+[row(str(SCRATCH),"rw,nosuid,nodev")])
    def test_mountinfo_escaped_path(self):
        self.assertEqual(i.mount_records(r"1 0 0:1 / /a\040b ro,nosuid,nodev - tmpfs tmpfs ro"),
                         [row("/a b")])
        with self.assertRaises(ValueError):i.mount_records("bad")
    def test_privilege_metadata(self):
        valid="Uid:\t1000 1000 1000 1000\nCapEff:\t00000000\nNoNewPrivs:\t1\nSeccomp:\t2\n"
        i.status_fields(valid,1000)
        for raw in (valid.replace("00000000","00000001"),valid.replace("Seccomp:\t2","Seccomp:\t0"),
                    valid.replace("NoNewPrivs:\t1","NoNewPrivs:\t0"),valid.replace("1000","0"),
                    valid+"Uid: 1000 1000 1000 1000"):
            with self.assertRaises(ValueError):i.status_fields(raw,1000)
    def test_actual_cgroup_limit_contract(self):
        values={"memory.max":b"1073741824","pids.max":b"64","cpu.max":b"20000 100000"}
        with patch.object(i,"read_limited",side_effect=lambda p:values[p.name]):
            i.verify_cgroup(Path("/fixture"))
            for key,invalid in (("cpu.max",b"20001 100000"),("memory.max",b"max"),("pids.max",b"65")):
                original=values[key];values[key]=invalid
                with self.assertRaises(ValueError):i.verify_cgroup(Path("/fixture"))
                values[key]=original
