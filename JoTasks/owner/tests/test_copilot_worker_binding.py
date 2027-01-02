"""The existing worker forwards only bound, tool-free proposals."""
import base64
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import antigravity_native as native
from ops.runner import native_runner as runner, native_systemd as n, native_systemd_worker as worker
import copilot_proposal as cp
import test_copilot_proposal as f


class CopilotWorkerTests(unittest.TestCase):
    def value(self):
        r=n.project_request("jodata","Copilot: synthetic JoData task","a"*40,0,"b"*32,
                            ["README.md"],provider="copilot")
        return {"operation":{"operation":"native-generate"},"provider_request":r,
                "provider_request_sha256":r["request_sha256"],"provider_state_identity":[1,2]}

    def events(self,value):
        rows=f.fixture()
        next(e for e in rows if e["type"]=="user.message")["data"]["content"]=value["provider_request"]["prompt"]
        return rows

    def invoke(self,value,rows):
        # Real pipes; only model bytes are synthetic. No network or provider launch.
        original=subprocess.Popen
        def child(*args,**kwargs):
            self.assertEqual(args[0],cp.argv(value["provider_request"]["prompt"]))
            self.assertEqual(kwargs["cwd"],"/tmp")
            self.assertEqual(kwargs["env"]["COPILOT_HOME"],"/synthetic")
            self.assertNotIn("GH_TOKEN",kwargs["env"])
            return original([sys.executable,"-I","-c","import sys;sys.stdout.buffer.write("+repr(f.raw(rows))+")"],
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,stdin=subprocess.DEVNULL)
        out=io.StringIO()
        with patch.object(worker,"copilot_auth_home",return_value=Path("/synthetic")), \
             patch.object(worker,"transport",return_value=contextlib.nullcontext()) as transport, \
             patch.object(worker.subprocess,"Popen",side_effect=child),contextlib.redirect_stdout(out):
            try:worker.run_native(value)
            except RuntimeError as exc:return str(exc),out.getvalue()
            transport.assert_called_once_with(provider="copilot")
        return None,out.getvalue()

    def test_worker_emits_only_bound_final_json(self):
        v=self.value();error,out=self.invoke(v,self.events(v))
        self.assertIsNone(error)
        frame=json.loads(out.removeprefix("NATIVE_RESULT "))
        self.assertEqual(frame["request_sha256"],v["provider_request_sha256"])
        self.assertEqual(json.loads(base64.b64decode(frame["stdout"])),f.ANSWER)
        self.assertEqual(frame["stderr"],"")
        self.assertNotIn("synthetic-session",out)
        self.assertNotIn("assistant.reasoning",out)
        result,raw=runner.model_answer({"request_sha256":v["provider_request_sha256"]},0,
                                      ("SYSTEMD_DIRECT_ISOLATION_PASS\n"+out).encode(),b"",provider="copilot")
        self.assertEqual(json.loads(raw),f.ANSWER)

    def test_unqualified_tool_output_never_crosses_pipe_or_grants_retry(self):
        v=self.value(); rows=self.events(v)
        rows.insert(-1,{"type":"tool.execution_start","data":{"private":"DO_NOT_RETURN"}})
        error,out=self.invoke(v,rows)
        self.assertEqual(error,"NATIVE_COPILOT_UNCONFIRMED")
        self.assertEqual(out,"NATIVE_CAPTURE_FAILURE NATIVE_COPILOT_UNCONFIRMED\n")
        with self.assertRaisesRegex(ValueError,"NATIVE_COPILOT_UNCONFIRMED"):
            runner.model_answer({"request_sha256":v["provider_request_sha256"]},1,
                               ("SYSTEMD_DIRECT_ISOLATION_PASS\n"+out).encode(),b"",provider="copilot")

    def test_provider_egress_does_not_allow_generic_api_or_other_hosts(self):
        for host in ("api.github.com","api.individual.githubcopilot.com","copilot-proxy.githubusercontent.com"):
            self.assertEqual(native.authority(("CONNECT "+host+":443 HTTP/1.1").encode(),hosts=n.COPILOT_HOSTS),host)
        for host in ("api.openai.com","api.mistral.ai","api.business.githubcopilot.com","github.com","example.com","api.github.com.evil.example"):
            with self.assertRaises(ValueError):native.authority(("CONNECT "+host+":443 HTTP/1.1").encode(),hosts=n.COPILOT_HOSTS)

    def test_bounded_extended_capture_only_for_provider(self):
        with subprocess.Popen([sys.executable,"-I","-c","import sys;sys.stdout.buffer.write(b'x'*100000)"],
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
            self.assertEqual(len(worker.capture_project(proc,stdout_limit=1024*1024)["stdout"]),100000)
        with subprocess.Popen([sys.executable,"-I","-c","import sys;sys.stdout.buffer.write(b'x'*1048577)"],
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
            with self.assertRaisesRegex(RuntimeError,"NATIVE_PROJECT_CAPTURE_OUTPUT_LIMIT"):
                worker.capture_project(proc,stdout_limit=1024*1024)

    def test_new_provider_relays_use_real_root_helper_allowlist(self):
        original=subprocess.Popen
        for provider,op in (("copilot","relay-copilot"),("mistral","relay-mistral")):
            calls=[]
            def real_child(args,**kwargs):
                self.assertEqual(args,["/usr/bin/python3","-ISB","/synthetic/helper.py",op])
                self.assertEqual((kwargs["user"],kwargs["group"],kwargs["extra_groups"]),(1000,1000,[]))
                calls.append(op)
                return original([sys.executable,"-I","-c","import sys; assert sys.stdin.buffer.readline()==b'/synthetic/stage/egress\\n'; sys.stdout.buffer.write(b'RELAY_READY\\n');sys.stdout.buffer.flush();sys.stdin.read()"],
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            with self.subTest(provider=provider),patch.object(runner,"installed_helper",return_value="/synthetic/helper.py"),patch.object(runner.subprocess,"Popen",side_effect=real_child):
                with runner.relay(Path("/synthetic/stage"),provider=provider):pass
                self.assertEqual(calls,[op])
            with self.assertRaises(ValueError):runner.helper_process("relay-other")
