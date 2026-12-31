"""Diagnostic identity parser and real self-pidfd checks; never start a workload."""
from pathlib import Path
from types import SimpleNamespace
import os
import stat
import sys
import unittest
from unittest.mock import patch

import project_isolation_observer as i

UNIT="jotasks-project-"+"a"*32+".service"
SCOPE=i.owner.scope(UNIT)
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
                    stat_record(ticks=b"9"*21)):
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                i.start_ticks(raw,42)

    def test_invocation_binding(self):
        text=f"Id={UNIT}\nInvocationID={INVOCATION}\nControlGroup={SCOPE}\nTransient=yes\n"
        with patch.object(i.owner,"cgroup_command",
                          return_value=SimpleNamespace(returncode=0,stdout=text)) as command:
            self.assertEqual(i.invocation_id(UNIT,SCOPE),INVOCATION)
            command.assert_called_once_with(i.owner.SYSTEMCTL,"--user","show",UNIT,
                "-pId","-pInvocationID","-pControlGroup","-pTransient")
        for bad in (text.replace(INVOCATION,"0"*32),text.replace(SCOPE,"/other"),
                    text.replace("Transient=yes","Transient=no"),
                    text+"Id="+UNIT+"\n",text.replace("Id=","Wrong=",1)):
            with patch.object(i.owner,"cgroup_command",
                    return_value=SimpleNamespace(returncode=0,stdout=bad)):
                with self.assertRaises(ValueError):
                    i.invocation_id(UNIT,SCOPE)

    def test_namespace_ids(self):
        with patch.object(i.os,"readlink",side_effect=lambda p:f"{p.name}:[123]"):
            self.assertEqual(i.namespace_ids(Path("/proc/42")),(123,)*4)
        for bad in ("mnt:[0]","mnt:123","net:[123]","mnt:[999999999999999999999]"):
            with patch.object(i.os,"readlink",return_value=bad),self.assertRaises(ValueError):
                i.namespace_ids(Path("/proc/42"))

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os,"pidfd_open"),
                         "Linux pidfd required")
    def test_real_self_identity_and_wrong_handle(self):
        pid=os.getpid()
        proc=Path("/proc")/str(pid)
        fd=os.pidfd_open(pid)
        try:
            i.check_pidfd(pid,fd)
            self.assertGreater(i.start_ticks(i.read_limited(proc/"stat"),pid),0)
            self.assertEqual(len(i.namespace_ids(proc)),4)
            with self.assertRaises(ValueError):
                i.check_pidfd(pid+1,fd)
        finally:
            os.close(fd)
        r,w=os.pipe()
        try:
            with self.assertRaises(ValueError):
                i.check_pidfd(pid,r)
        finally:
            os.close(r);os.close(w)

    def sample(self,*,member=True,changed=False,wrong_command=False):
        proc=Path("/proc/42")
        group=Path("/sys/fs/cgroup"+SCOPE)
        expected=[b"/usr/bin/python3",b"fixture"]
        values={proc/"cmdline":bytes((0,)).join([b"/usr/bin/python3",b"other"] if wrong_command else expected)+bytes((0,)),
                proc/"cgroup":("0::"+SCOPE+"\n").encode(),
                proc/"stat":stat_record(),
                group/"cgroup.procs":b"42\n" if member else b"43\n"}
        first=SimpleNamespace(st_mode=stat.S_IFDIR,st_dev=1,st_ino=2)
        last=SimpleNamespace(st_mode=stat.S_IFDIR,st_dev=1,st_ino=3 if changed else 2)
        with patch.object(i,"check_pidfd") as live,patch.object(i,"invocation_id",return_value=INVOCATION),\
             patch.object(i,"read_limited",side_effect=lambda p:values[p]),\
             patch.object(i,"namespace_ids",return_value=(10,11,12,13)),\
             patch.object(Path,"lstat",side_effect=[first,last]):
            result=i.identity_sample(UNIT,proc,99,group,SCOPE,expected)
            self.assertEqual(live.call_count,2)
            return result

    def test_identity_sample_is_bound(self):
        value=self.sample()
        self.assertTrue(value.valid())
        self.assertEqual((value.invocation,value.pid,value.start_ticks,value.cgroup_inode),
                         (INVOCATION,42,12345,2))

    def test_cgroup_membership_and_replacement(self):
        with self.assertRaisesRegex(ValueError,"PROCESS_SCOPE"):
            self.sample(member=False)
        with self.assertRaisesRegex(ValueError,"CGROUP_CHANGED"):
            self.sample(changed=True)

    def test_wrong_command_rejected(self):
        with self.assertRaisesRegex(ValueError,"PROCESS_SCOPE"):
            self.sample(wrong_command=True)

    def test_new_entrypoint_remains_inert_scope(self):
        project=SimpleNamespace(parallel=True,regression=True)
        with patch.object(i,"_observe",return_value={"authorizes_execution":False,
                "prelaunch_qualification":False}) as observe:
            result=i.observe_held_identity(UNIT,project)
            observe.assert_called_once_with(UNIT,project,held=True,include_identity=True)
            self.assertFalse(result["authorizes_execution"])
            self.assertFalse(result["prelaunch_qualification"])
        with self.assertRaises(ValueError):
            i.observe_held_identity(UNIT,SimpleNamespace(parallel=False,regression=True))


if __name__=="__main__":
    unittest.main()
