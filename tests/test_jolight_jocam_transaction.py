import base64
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from JoLight.jocam_transaction import inspect_transaction
from JoLight.jocam_protocol import JoCamProtocolError

def captured(command="AT+SAMPLE=1"):
    name = "SAMPLE" if command == "AT+SAMPLE=1" else "INVOKE"
    data = {"image":base64.b64encode(b"\xff\xd8synthetic\xff\xd9").decode(),
            "resolution":[320,240], "boxes":[], "perf":[]}
    return {"command":command,"started_monotonic_ns":10,
            "first_response_monotonic_ns":20,"completed_monotonic_ns":40,
            "events":[{"type":1,"name":name,"code":0,"data":data,
                       "receive_monotonic_ns":30}],
            "diagnostic_lines":["private detail"],"timed_out":False,"error":None}

class TransactionTests(unittest.TestCase):
    def test_sample(self):
        r=inspect_transaction(captured())
        self.assertTrue(r["complete"])
        self.assertEqual(r["resolution"],[320,240])
        self.assertEqual(r["response_latency_ns"],20)
        self.assertFalse(r["image_decoded"])
        self.assertFalse(r["device_identity_verified"])
        self.assertNotIn("private detail",json.dumps(r))

    def test_invoke(self):
        tx=captured("AT+INVOKE=1,0,0")
        tx["events"][0]["data"]["boxes"]=[[1,2,3,4,0.5]]
        self.assertEqual(inspect_transaction(tx)["inference_count"],1)

    def test_timed_out_and_error_not_success(self):
        for key,value in (("timed_out",True),("error","private error")):
            tx=captured();tx[key]=value
            self.assertFalse(inspect_transaction(tx)["complete"])

    def test_duplicate_completion(self):
        tx=captured();tx["events"].append(copy.deepcopy(tx["events"][0]))
        with self.assertRaises(JoCamProtocolError): inspect_transaction(tx)

    def test_contradictory_matching_error(self):
        tx=captured();e=copy.deepcopy(tx["events"][0]);e["code"]=2;tx["events"].append(e)
        self.assertFalse(inspect_transaction(tx)["complete"])

    def test_timing(self):
        for stamp in (9,41,True,None):
            tx=captured();tx["events"][0]["receive_monotonic_ns"]=stamp
            with self.assertRaises(JoCamProtocolError): inspect_transaction(tx)

    def test_resolution_and_invalid_marker(self):
        for value in ([True,240],[320.5,240],[None,None]):
            tx=captured();tx["events"][0]["data"]["resolution"]=value
            with self.assertRaises(JoCamProtocolError): inspect_transaction(tx)
        tx=captured();tx["events"][0]["data"]["image"]="aW52YWxpZA=="
        with self.assertRaises(JoCamProtocolError): inspect_transaction(tx)

    def test_simple_query_and_wrong_type(self):
        tx=captured();tx["command"]="AT+ID?"
        tx["events"][0].update(name="ID?",data="fictional-id",type=0)
        r=inspect_transaction(tx)
        self.assertTrue(r["complete"]);self.assertNotIn("fictional-id",json.dumps(r))
        tx["events"][0]["name"]="VER?"
        self.assertFalse(inspect_transaction(tx)["complete"])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"tx.json";p.write_text(json.dumps(captured()))
            r=subprocess.run([sys.executable,"-B","-m","JoLight.jocam_transaction",str(p)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertTrue(json.loads(r.stdout)["complete"])
            p.write_text('{"command":"AT+ID?","command":"AT+VER?"}')
            r=subprocess.run([sys.executable,"-B","-m","JoLight.jocam_transaction",str(p)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
