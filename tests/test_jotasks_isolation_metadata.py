# SPDX-License-Identifier: EUPL-1.2
"""Independent metadata parser fixtures; no devices or privileged calls."""
from pathlib import Path
import unittest
from JoTasks import isolation_metadata as i

SOURCE=Path("/example/source")
SCRATCH=Path("/example/scratch")
RUNTIME=Path("/example/runtime/bin")
ARG0=Path("/example/runtime/arg0")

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
        for extra in (row("/example/private"),row("/mnt/rescue"),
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
        i.verify_cgroup(values)
        for key,invalid in (("cpu.max",b"20001 100000"),("memory.max",b"max"),("pids.max",b"65")):
            original=values[key];values[key]=invalid
            with self.assertRaises(ValueError):i.verify_cgroup(values)
            values[key]=original

    def test_duplicate_unrelated_mount_and_missing_runtime_are_ambiguous(self):
        for rows in (ROWS+[row(str(SOURCE),fs="ext4")],
                     [r for r in ROWS if r[0]!=str(RUNTIME)],
                     ROWS+[row(str(SCRATCH))]):
            with self.subTest(rows=len(rows)),self.assertRaises(ValueError):
                self.check(rows)

    def test_mountinfo_duplicate_identity_bad_escape_and_large_text(self):
        good="1 0 0:1 / /a ro,nosuid,nodev - tmpfs tmpfs ro"
        for raw in (good+"\n"+good,
                    good.replace("0:1","wrong"),
                    good.replace("/a",r"/a\000b"),
                    good+" "*(i.MAX_METADATA+1)):
            with self.subTest(raw_len=len(raw)),self.assertRaises(ValueError):
                i.mount_records(raw)

    def test_mask_requires_nodev(self):
        rows=[row(r[0],"ro,nosuid") if r[0]==str(SCRATCH/".git") else r for r in ROWS]
        with self.assertRaises(ValueError):self.check(rows)

    def test_root_cannot_be_accepted_as_unprivileged_user(self):
        raw="Uid:\t0 0 0 0\nCapEff:\t00000000\nNoNewPrivs:\t1\nSeccomp:\t2\n"
        with self.assertRaises(ValueError):i.status_fields(raw,0)

    def test_cgroup_missing_and_malformed_limits_fail_closed(self):
        for values in ({}, {"memory.max":b"1073741824","pids.max":b"64","cpu.max":b"+1 100000"},
                       {"memory.max":b"1073741824","pids.max":b"64","cpu.max":b"1 "+b"9"*21}):
            with self.assertRaises(ValueError):i.verify_cgroup(values)

UNIT="jotasks-project-"+"a"*32+".service"
SCOPE="/user.slice/user-1000.slice/user@1000.service/app.slice/"+UNIT
INVOCATION="b"*32

def stat_record(pid=42,ticks=b"12345"):
    # Field 3 is state, followed by fields 4..21, then field 22.
    return str(pid).encode()+b" (test ) with spaces) T "+b"0 "*18+ticks+b" 0\n"

class IdentityTests(unittest.TestCase):
    def test_stat_parsing_parentheses(self):
        self.assertEqual(i.start_ticks(stat_record(),42),12345)

    def test_invalid_stat(self):
        for raw in (b"",stat_record(43),stat_record(ticks=b"0"),
                    stat_record(ticks=b"-1"),stat_record(ticks=b"x"),
                    stat_record(ticks=b"9"*21),
                    stat_record().replace(b") T ",b") ? ")):
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                i.start_ticks(raw,42)

    def test_invocation_binding(self):
        text=f"Id={UNIT}\nInvocationID={INVOCATION}\nControlGroup={SCOPE}\nTransient=yes\n"
        self.assertEqual(i.invocation_id(UNIT,SCOPE,text,uid=1000,returncode=0),INVOCATION)
        for bad in (text.replace(INVOCATION,"0"*32),text.replace(SCOPE,"/other"),
                    text.replace("Transient=yes","Transient=no"),
                    text+"Id="+UNIT+"\n",text.replace("Id=","Wrong=",1)):
            with self.assertRaises(ValueError):i.invocation_id(UNIT,SCOPE,bad,uid=1000,returncode=0)
        with self.assertRaises(ValueError):i.invocation_id(UNIT,SCOPE,text,uid=1000,returncode=False)

    def test_namespace_ids(self):
        records={n:f"{n}:[123]" for n in i.NAMESPACES}
        self.assertEqual(i.namespace_ids(records),(123,)*4)
        for bad in ("mnt:[0]","mnt:123","net:[123]","mnt:[999999999999999999999]"):
            with self.assertRaises(ValueError):i.namespace_ids(records|{"mnt":bad})
        with self.assertRaises(ValueError):i.namespace_ids({})

    def test_namespace_records_distinguish_shared_namespace(self):
        target={n:f"{n}:[100]" for n in i.NAMESPACES}
        observer={n:f"{n}:[200]" for n in i.NAMESPACES}
        i.separate_namespace_records(target,observer)
        with self.assertRaises(ValueError):
            i.separate_namespace_records(target,observer|{"pid":"pid:[100]"})

    def test_pidfd_record_only_matches_pid(self):
        self.assertEqual(i.pidfd_record(b"Pid:\t42\nNSpid:\t42\n",42),42)
        for raw,pid in ((b"Pid: -1", -1),(b"Pid: 43",42),(b"Pid: 42\nPid: 42",42),
                        (b"not a pidfd",42)):
            with self.assertRaises(ValueError):i.pidfd_record(raw,pid)

    def test_metadata_size_limit_also_applies_to_typed_inputs(self):
        with self.assertRaises(ValueError):
            i.status_fields("Unused: "+"x"*(i.MAX_METADATA+1)+
                            "\nUid: 1000 1000 1000 1000\nCapEff: 0\nNoNewPrivs: 1\nSeccomp: 2",1000)

if __name__=="__main__":unittest.main()
