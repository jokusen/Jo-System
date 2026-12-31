"""Offline regression for the fixed worker, no actual service or model launch."""
import hashlib
import json
from pathlib import Path
import tempfile
import base64
import contextlib
import io
import subprocess
import sys
import unittest
from unittest.mock import patch

import antigravity_batch
import antigravity_provider as provider
from ops.runner import native_systemd as profile
from ops.runner import native_systemd_worker as worker
from ops.work_pilot import work_source_preflight as check

ID="b"*32
ZIP="tests/test_work_source_capsule.py"
CI="tests/test_handoff_ci_observation.py"

class WorkerTests(unittest.TestCase):
    def request(self):
        r={"prompt":"Synthetic fixture only.",
           "input_sha256":hashlib.sha256(b"Synthetic fixture only.").hexdigest(),
           "execution_authorized":False,"provider_dispatch":"NONE"}
        return r|{"request_sha256":provider.request_digest(r)}

    def test_exact_native_argv_and_cost_policy(self):
        r=self.request()
        self.assertEqual(worker.SETTINGS,provider.SETTINGS)
        self.assertEqual(worker.provider_argv(r,r["request_sha256"]),
                         provider.argv(r,Path("/payload/agy")))
        self.assertIs(worker.SETTINGS["useG1Credits"],False)
        for changes in ({"prompt":"changed"},{"execution_authorized":True},
                        {"provider_dispatch":"START"},{"request_sha256":"0"*64}):
            with self.subTest(changes=changes),self.assertRaises(RuntimeError):
                worker.provider_argv(r|changes,r["request_sha256"])
    def test_codex_profile_uses_fixed_subscription_argv_and_no_cross_provider_egress(self):
        import antigravity_native as native
        argv=worker.codex_argv()
        self.assertIn('forced_login_method="chatgpt"',argv)
        self.assertIn('model_provider="openai"',argv)
        self.assertIn('mcp_servers={}',argv)
        self.assertIn('features.shell_tool=false',argv)
        self.assertFalse(any("dangerously" in arg for arg in argv))
        for host in ("chatgpt.com","auth.openai.com"):
            self.assertEqual(native.authority(("CONNECT "+host+":443 HTTP/1.1").encode(),hosts=profile.CODEX_HOSTS),host)
        for host in ("api.openai.com","example.com","oauth2.googleapis.com","chatgpt.com.evil.example"):
            with self.assertRaises(ValueError):native.authority(("CONNECT "+host+":443 HTTP/1.1").encode(),hosts=profile.CODEX_HOSTS)
        request=profile.project_request("jodata","Codex: JoData tests","a"*40,0,ID,["README.md"],provider="codex")
        with self.assertRaises(RuntimeError):worker.provider_argv(request,request["request_sha256"])

    def test_project_worker_captures_real_large_process_output(self):
        # Exercise run_native itself, using real child pipes instead of a
        # mocked capture function. The frozen local-AI capture remains intact.
        from ops.local_ai import bounded_capture
        original_popen=subprocess.Popen
        for schema,size in ((profile.PROJECT_REQUEST,65536),(profile.PLAN_REQUEST,8192)):
            with self.subTest(schema=schema,size=size):
                req=self.request()|{"schema":schema}
                req["request_sha256"]=provider.request_digest(req)
                value={"operation":{"operation":"native-generate"},"provider_request":req,
                       "provider_request_sha256":req["request_sha256"]}
                def real_child(*args,**kwargs):
                    return original_popen([sys.executable,"-I","-c",
                        "import sys;sys.stdout.buffer.write(b'x'*"+str(size)+")"],
                        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                out=io.StringIO()
                with patch.dict(sys.modules,{"bounded_capture":bounded_capture}), \
                     patch.object(worker,"transport",return_value=contextlib.nullcontext()), \
                     patch.object(worker.subprocess,"Popen",side_effect=real_child), \
                     contextlib.redirect_stdout(out):
                    worker.run_native(value)
                frame=json.loads(out.getvalue().removeprefix("NATIVE_RESULT "))
                self.assertEqual(frame["returncode"],0)
                self.assertEqual(base64.b64decode(frame["stdout"]),b"x"*size)
                self.assertEqual(frame["stderr"],"")
    def test_project_capture_bounds_both_streams_and_timeout(self):
        for script,reason,limit in (
            ("import sys;sys.stdout.buffer.write(b'x'*65537)","OUTPUT_LIMIT",3),
            ("import sys;sys.stderr.buffer.write(b'x'*65537)","OUTPUT_LIMIT",3),
            ("import time;time.sleep(10)","TIMEOUT",0.15)):
            with self.subTest(reason=reason,script=script), \
                 subprocess.Popen([sys.executable,"-I","-c",script],stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as proc:
                with self.assertRaisesRegex(RuntimeError,"NATIVE_PROJECT_CAPTURE_"+reason):
                    worker.capture_project(proc,wall_seconds=limit)
                self.assertIsNotNone(proc.poll())
    def test_native_operation_rejects_arbitrary_command_or_changed_input(self):
        r=self.request()
        value={"operation":profile.build_request(ID,"native-generate"),
               "outer":{"mnt":"mnt:[1]","net":"net:[2]","pid":"pid:[3]"},
               "provider_request":r,"provider_request_sha256":r["request_sha256"],"provider_state_identity":[1,2]}
        def load(v):
            with patch.object(worker,"root_file",return_value=json.dumps(v).encode()):
                return worker.load_operation(profile)
        self.assertEqual(load(value),value)
        for invalid in (value|{"argv":["sh"]},
                        value|{"outer":{"mnt":"invalid","net":"net:[2]","pid":"pid:[3]"}},
                        value|{"provider_request_sha256":"0"*64},
                        value|{"provider_state_identity":[1,True]},
                        value|{"provider_state_identity":None},
                        value|{"operation":profile.build_request(ID,"native-probe")}):
            with self.subTest(invalid=invalid),self.assertRaises((ValueError,RuntimeError)):
                load(invalid)
    def test_non_generation_has_no_provider_payload(self):
        op=profile.build_request(ID,"baseline",test_file=ZIP,count=75)
        value={"operation":op,"outer":{"mnt":"mnt:[1]","net":"net:[2]","pid":"pid:[3]"},
               "provider_request":None,"provider_request_sha256":None,"provider_state_identity":None}
        with patch.object(worker,"root_file",return_value=json.dumps(value).encode()):
            self.assertEqual(worker.load_operation(profile),value)
        with patch.object(worker,"root_file",return_value=b'{"operation":1,"operation":2}'):
            with self.assertRaisesRegex(RuntimeError,"DUPLICATE_OPERATION_FIELD"):
                worker.load_operation(profile)
    def test_fixed_offline_driver_and_regression_selection(self):
        for path,count,cls in ((ZIP,75,"SourceCapsuleTests"),(CI,86,"HandoffCiObservationTests")):
            baseline=profile.build_request(ID,"baseline",test_file=path,count=count)
            driver=worker.offline_driver(check.DRIVER,profile.offline_selection(baseline))
            self.assertIn("for file in baseline_files:",driver)
            self.assertIn("/run/dbus/system_bus_socket",driver)
            regression=profile.build_request(ID,"regression",test_file=path,count=1,
                                             methods=[cls+".test_new"],mutation="normal")
            driver=worker.offline_driver(check.DRIVER,profile.offline_selection(regression))
            self.assertIn("for file in [baseline_files[-1]]:",driver)
            self.assertIn(Path(path).stem+"."+cls+".test_new",driver)
        with self.assertRaises(RuntimeError):
            worker.offline_driver("unreviewed driver",{"paths":[ZIP],"methods":[],"count":75})
    def test_loopback_parser_fails_closed(self):
        header="Inter-| Receive | Transmit\n face | bytes\n"
        row=lambda n:n+": "+" ".join(["0"]*16)+"\n"
        worker.check_interfaces(header+row("lo"))
        for raw in (header+row("lo")+row("eth0"),header+row("eth0"),
                    header+row("lo")+row("lo"),header+"lo: 0\n",""):
            with self.subTest(raw=raw),self.assertRaises(RuntimeError):worker.check_interfaces(raw)
    def test_payload_symlink_or_writable_file_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"data";p.write_bytes(b"synthetic");p.chmod(0o644)
            with self.assertRaises(RuntimeError):worker.root_file(p,1024)
            symlink=Path(tmp)/"link";symlink.symlink_to(p)
            with self.assertRaises(OSError):worker.root_file(symlink,1024)
    def test_managed_owner_cannot_fall_back_to_nested_sandbox(self):
        with patch.object(antigravity_batch,"__file__",
                          "/opt/jotasks-managed/releases/"+("a"*40)+"/antigravity_batch.py"):
            with self.assertRaisesRegex(ValueError,"NATIVE_SYSTEMD_RUNNER_NOT_CONNECTED"):
                antigravity_batch.require_runtime()
    def test_worker_entrypoint_cannot_take_caller_args(self):
        with patch.object(worker.sys,"argv",["native-worker.py","shell"]):
            with self.assertRaisesRegex(RuntimeError,"NO_CALLER_ARGUMENTS"):worker.main()

if __name__=="__main__":unittest.main()
