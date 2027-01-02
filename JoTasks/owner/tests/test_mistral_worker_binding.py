"""The existing worker binds Vibe's fresh session to its signed request."""
import base64
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import uuid

import antigravity_native as native
from ops.runner import native_runner as runner, native_systemd as n, native_systemd_worker as worker
import mistral_proposal as p
import test_mistral_proposal as f


class MistralWorkerTests(unittest.TestCase):
    def value(self):
        r=n.project_request("jodata","Mistral: synthetic JoData task","a"*40,0,"b"*32,
                            ["README.md"],provider="mistral")
        return {"operation":{"operation":"native-generate"},"provider_request":r,
                "provider_request_sha256":r["request_sha256"],"provider_state_identity":[1,2]}

    def events(self,value):
        rows=f.fixture()
        for item in rows:item["sessionId"]=str(uuid.UUID(hex=value["provider_request"]["request_id"]))
        rows[0]["content"][0]["text"]=value["provider_request"]["prompt"]
        return rows

    def invoke(self,value,rows):
        # Real pipes with synthetic provider bytes; no actual CLI or network.
        original=subprocess.Popen
        def child(*args,**kwargs):
            request=value["provider_request"]
            session=str(uuid.UUID(hex=request["request_id"]))
            self.assertEqual(args[0],("/payload/vibe-runtime/bin/python","-I","-B","/payload/vibe-runtime/bin/vibe")+p.argv(request["prompt"],session)[1:])
            self.assertEqual(kwargs["cwd"],"/tmp")
            self.assertEqual(kwargs["env"]["VIBE_HOME"],"/synthetic")
            for key in ("MISTRAL_API_KEY","GH_TOKEN","DBUS_SESSION_BUS_ADDRESS"):
                self.assertNotIn(key,kwargs["env"])
            return original([sys.executable,"-I","-c","import sys;sys.stdout.buffer.write("+repr(f.raw(rows))+");sys.stderr.buffer.write("+repr(p.KEYRING_NOTICE)+")"],
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,stdin=subprocess.DEVNULL)
        out=io.StringIO()
        with patch.object(worker,"mistral_state_home",return_value=Path("/synthetic")), \
             patch.object(worker,"transport",return_value=contextlib.nullcontext()) as transport, \
             patch.object(worker.subprocess,"Popen",side_effect=child),contextlib.redirect_stdout(out):
            try:worker.run_native(value)
            except RuntimeError as exc:return str(exc),out.getvalue()
            transport.assert_called_once_with(provider="mistral")
        return None,out.getvalue()

    def test_worker_emits_only_bound_final_json(self):
        v=self.value();error,out=self.invoke(v,self.events(v))
        self.assertIsNone(error)
        frame=json.loads(out.removeprefix("NATIVE_RESULT "))
        self.assertEqual(frame["request_sha256"],v["provider_request_sha256"])
        self.assertEqual(json.loads(base64.b64decode(frame["stdout"])),f.ANSWER)
        self.assertEqual(frame["stderr"],"")
        self.assertNotIn("synthetic reasoning",out)
        result,raw=runner.model_answer({"request_sha256":v["provider_request_sha256"]},0,
                                      ("SYSTEMD_DIRECT_ISOLATION_PASS\n"+out).encode(),b"",provider="mistral")
        self.assertEqual(json.loads(raw),f.ANSWER)

    def test_other_session_or_tool_output_is_fixed_failure(self):
        v=self.value()
        rows=self.events(v); rows[1]["type"]="tool_call"
        error,out=self.invoke(v,rows)
        self.assertEqual(error,"NATIVE_MISTRAL_UNCONFIRMED")
        self.assertEqual(out,"NATIVE_CAPTURE_FAILURE NATIVE_MISTRAL_UNCONFIRMED\n")
        rows=self.events(v);rows[-1]["sessionId"]="other"
        error,out=self.invoke(v,rows)
        self.assertEqual(error,"NATIVE_MISTRAL_UNCONFIRMED")
        with self.assertRaisesRegex(ValueError,"NATIVE_MISTRAL_UNCONFIRMED"):
            runner.model_answer({"request_sha256":v["provider_request_sha256"]},1,
                               ("SYSTEMD_DIRECT_ISOLATION_PASS\n"+out).encode(),b"",provider="mistral")

    def test_provider_egress_does_not_allow_other_services(self):
        for host in ("api.mistral.ai","auth.mistral.ai","chat.mistral.ai"):
            self.assertEqual(native.authority(("CONNECT "+host+":443 HTTP/1.1").encode(),hosts=n.MISTRAL_HOSTS),host)
        for host in ("api.openai.com","api.github.com","oauth2.googleapis.com","example.com","chat.mistral.ai.evil.example"):
            with self.assertRaises(ValueError):native.authority(("CONNECT "+host+":443 HTTP/1.1").encode(),hosts=n.MISTRAL_HOSTS)
