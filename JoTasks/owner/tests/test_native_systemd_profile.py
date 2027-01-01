"""The production profile plan reuses systemd's already qualified isolation."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from ops.runner import isolation
from ops.runner import native_systemd as n

ID="a"*32
ZIP="tests/test_work_source_capsule.py"
CI="tests/test_handoff_ci_observation.py"

class ProfileTests(unittest.TestCase):
    def plan(self,op,**kwargs):
        return n.descriptor(n.build_request(ID,op,**kwargs),isolation.common)
    def test_native_uses_qualified_profile_and_only_approved_state(self):
        for op in ("native-probe","native-generate"):
            p=self.plan(op);props=p["properties"]
            self.assertEqual(p["unit"],"jotasks-native-"+ID+".service")
            self.assertEqual(props["User"],"1000")
            self.assertNotIn("DynamicUser",props)
            self.assertEqual(props["PrivateNetwork"],"yes")
            self.assertEqual(props["RestrictAddressFamilies"],"AF_UNIX AF_INET AF_INET6")
            self.assertEqual(props["NoNewPrivileges"],"yes")
            self.assertEqual(props["CapabilityBoundingSet"],"")
            self.assertEqual(props["PrivatePIDs"],"yes")
            self.assertEqual(props["RestrictNamespaces"],"yes")
            self.assertEqual(props["IPAddressDeny"],"any")
            self.assertEqual(props["IPAddressAllow"],"localhost")
            self.assertIn("var/tmp",p["directories"])
            self.assertEqual(p["placeholders"],("etc/ld.so.cache",))
            self.assertEqual(p["argv"],("/usr/bin/python3","-ISB","/payload/native-worker.py"))
            self.assertNotIn("bwrap"," ".join(p["argv"]))
            if op=="native-probe":
                self.assertNotIn("BindPaths",props)
            else:
                self.assertEqual(props["BindPaths"],str(n.STATE)+":/work")
                self.assertNotIn("/work:",props["TemporaryFileSystem"])
            self.assertNotIn("/home/jo-operator:",props["BindReadOnlyPaths"])
    def test_offline_exact_pins_and_fixed_overlays(self):
        for file,count in ((ZIP,75),(CI,86)):
            p=self.plan("baseline",test_file=file,count=count)
            self.assertEqual(p["properties"]["DynamicUser"],"yes")
            self.assertNotIn("BindPaths",p["properties"])
            self.assertNotIn("/egress",p["properties"]["BindReadOnlyPaths"])
            self.assertEqual(n.offline_selection(p["request"])["count"],count)
            methods=[n.TASKS[file]["class"]+".test_added"]
            p=self.plan("candidate",test_file=file,count=count+1,methods=methods)
            self.assertIn("/src/"+file,p["properties"]["BindReadOnlyPaths"])
            for mut in ("normal",*n.TASKS[file]["mutations"]):
                p=self.plan("regression",test_file=file,count=1,methods=methods,mutation=mut)
                if mut=="normal":self.assertNotIn("mutation.py",p["properties"]["BindReadOnlyPaths"])
                else:self.assertIn("/src/"+n.TASKS[file]["mutation_target"],p["properties"]["BindReadOnlyPaths"])
    def test_compound_contexts_remain_bounded_and_project_local(self):
        plan={"paths":["jodata/a.py","jodata/b.py","tests/test_a.py","tests/test_b.py"],
              "sizes":[60000,60000,100,100]}
        part={"part":0,"total":2,"objective":"Synthetic independent change",
              "sources":{"AGENTS.md":"Offline rules.","jodata/a.py":"def a(): pass","tests/test_a.py":None}}
        def request(index,context):
            return n.project_request("jodata","JoData: Synthetic goal", "a"*40,index,ID,context,provider="codex")
        for index,context in ((3,plan),(4,part)):
            result=request(index,context)
            self.assertFalse(result["execution_authorized"])
            self.assertEqual(result["provider_dispatch"],"NONE")
        for index,context in (
            (3,plan|{"paths":["../private.py",*plan["paths"][1:]]}),
            (3,plan|{"sizes":[True,60000,100,100]}),
            (3,plan|{"paths":sorted(["jodata/a.py","jodata/b.py","jodata/c.py","tests/test_a.py"])}),
            (4,part|{"part":2}),
            (4,part|{"objective":"line\nother"}),
            (4,part|{"sources":{"AGENTS.md":"rules","jodata/a.py":"a","tests/test_a.py":"x","/etc/passwd":"x"}}),
            (4,part|{"sources":{"AGENTS.md":"rules","jodata/a.py":"a","jodata/b.py":"b"}})):
            with self.subTest(index=index,context=context),self.assertRaisesRegex(ValueError,"NATIVE_PROJECT_CONTEXT"):
                request(index,context)
        with self.assertRaisesRegex(ValueError,"NATIVE_PROJECT_CONTEXT_TOO_LARGE"):
            request(4,part|{"sources":part["sources"]|{"jodata/a.py":"x"*101*1024}})

    def test_arbitrary_paths_and_commands_rejected(self):
        good=n.build_request(ID,"baseline",test_file=ZIP,count=75)
        for changes in ({"argv":["/bin/sh"]},{"mount":"/"},{"operation":"shell"},
                        {"test_file":"../../etc/passwd"},{"run_id":"../../tmp"},
                        {"count":True},{"count":76},{"methods":["x.test_y"]},
                        {"mutation":"anything"}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                n.descriptor(good|changes,isolation.common)
    def test_regression_phase_and_methods_are_strict(self):
        for kwargs in (dict(test_file=ZIP,count=1,methods=["C.test_x"],mutation="malformed_detail"),
                       dict(test_file=ZIP,count=1,methods=["C.test_x","C.test_x"],mutation="normal"),
                       dict(test_file=ZIP,count=1,methods=["C.other"],mutation="normal"),
                       dict(test_file=ZIP,count=2,methods=["C.test_x"],mutation="normal")):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):self.plan("regression",**kwargs)
    def test_unrelated_test_class_and_mount_drift_denied(self):
        with self.assertRaisesRegex(ValueError,"NATIVE_SYSTEMD_CLASS"):
            self.plan("candidate",test_file=ZIP,count=76,methods=["Other.test_added"])
        for drift in ({"BindPaths":"/:/host"},{"BindReadOnlyPaths":"/home"},
                      {"ExecStart":"/bin/sh"},{"ReadWritePaths":"/"}):
            with self.subTest(drift=drift),self.assertRaises(ValueError):
                n.descriptor(n.build_request(ID,"native-probe"),
                    lambda root: isolation.common(root)|drift)

    def test_original_runner_profile_not_mutated_and_drift_refused(self):
        original=isolation.common(Path("/run/jotasks-runner/native-"+ID+"/root"))
        before=original.copy()
        p=n.descriptor(n.build_request(ID,"native-probe"),lambda root:original)
        self.assertEqual(original,before)
        self.assertNotEqual(p["properties"],original)
        for key in ("PrivatePIDs","ProtectSystem","NoNewPrivileges","RestrictAddressFamilies",
                    "RestrictNamespaces","CapabilityBoundingSet","ProtectKernelTunables"):
            with self.subTest(key=key),self.assertRaises(ValueError):
                n.descriptor(n.build_request(ID,"native-probe"),lambda root:original|{key:"bad"})

if __name__=="__main__":unittest.main()
