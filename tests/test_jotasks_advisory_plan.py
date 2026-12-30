# SPDX-License-Identifier: EUPL-1.2
"""Synthetic original planning schema and read-only dashboard observations."""
import base64
import hashlib
import json
import unittest
from JoTasks import advisory_plan as planning

def binding(request):
    return {"schema":planning.PLAN_SCHEMA,"parent_id":1,"index":0,
            "approval_id":"b"*32,"request_id":request["request_id"],
            "request_sha256":request["request_sha256"]}

GOAL="Ergänze die JoTasks-Tests für ungültige Archive und falsche CI-Zuordnungen."
NONCE="a"*32

def plan():
    return {"status":"ready","reason":"","tasks":[
        {"id":"t2","title":"CI-Zuordnung","objective":"Falsche Zuordnung ablehnen.",
         "test_file":"tests/test_handoff_ci_observation.py","priority":99,"depends_on":["t1"]},
        {"id":"t1","title":"Archivprüfung","objective":"Doppelte Einträge ablehnen.",
         "test_file":"tests/test_work_source_capsule.py","priority":50,"depends_on":[]}]}

def reply(binding,value):
    raw=json.dumps({"status":"SUCCESS","conversation_id":"12345678-1234-1234-1234-123456789abc",
                    "response":json.dumps(value,ensure_ascii=False)},ensure_ascii=False).encode()
    return {"binding":binding,"stdout":base64.b64encode(raw).decode(),
            "returncode":0,"output_sha256":hashlib.sha256(raw).hexdigest()}

class SchemaTests(unittest.TestCase):
    def test_strict_graph_catalog_and_unsupported(self):
        self.assertEqual([x["id"] for x in planning.validate_plan(plan())["tasks"]],["t1","t2"])
        unsupported={"status":"unsupported","reason":"Außerhalb der geprüften Profile.","tasks":[]}
        self.assertEqual(planning.validate_plan(unsupported),unsupported)
        for changes in ({"test_file":"jotasks.py"},{"priority":True},{"depends_on":["t99"]},
                        {"depends_on":["t2"]},{"id":"t1"},{"argv":["sh"]},{"objective":""}):
            value=plan();value["tasks"][0].update(changes)
            with self.subTest(changes=changes),self.assertRaises(ValueError):planning.validate_plan(value)
        value=plan();value["tasks"][1]["depends_on"]=["t2"]
        with self.assertRaisesRegex(ValueError,"NATIVE_PLAN_CYCLE"):planning.validate_plan(value)
        with self.assertRaises(ValueError):planning.validate_plan(unsupported|{"tasks":plan()["tasks"]})
        with self.assertRaises(ValueError):planning.validate_plan(plan()|{"execute":True})
    def test_response_binding_and_json_duplicates(self):
        request=planning.planning_request(GOAL,NONCE)
        b=binding(request)
        result=reply(b,plan())
        self.assertEqual(planning.decode_result(request,result,b)["plan"]["status"],"ready")
        for changed in ({"binding":{}},{"output_sha256":"a"*64},{"returncode":True}):
            with self.assertRaises(ValueError):planning.decode_result(request,result|changed,b)
        raw=b'{"status":"SUCCESS","status":"SUCCESS"}'
        with self.assertRaises(ValueError):planning.decode_result(request,result|{
            "stdout":base64.b64encode(raw).decode(),"output_sha256":hashlib.sha256(raw).hexdigest()},b)
    def test_goal_is_data_and_exact_request(self):
        a=planning.planning_request(GOAL,NONCE);b=planning.planning_request(GOAL+" Neu.",NONCE)
        self.assertNotEqual(a["request_sha256"],b["request_sha256"])
        self.assertFalse(a["execution_authorized"])
        self.assertTrue(a["prompt"].endswith(json.dumps(GOAL,ensure_ascii=True)))
        for goal in ("","x"*2049,"x\0y","\t", " x"):
            with self.assertRaises(ValueError):planning.planning_request(goal,NONCE)



    def test_exact_original_valid_request_digest(self):
        r=planning.planning_request(GOAL,NONCE)
        self.assertEqual(r["request_sha256"],"a427f25466f893b4315fa7e734797bb3d607a3a749c4e60cf2eec7e1d87d291c")
        self.assertEqual(r["input_sha256"],"f79a7e07ad96d0ad4041ead08abaa810ec6941278517b0c429faaf7797f2dbd9")

    def test_mismatched_trusted_request_binding_rejected(self):
        req=planning.planning_request(GOAL,NONCE)
        bad=binding(req)|{"request_sha256":"a"*64}
        with self.assertRaises(ValueError):
            planning.decode_result(req,reply(bad,plan()),bad)

    def test_request_content_tampering_rejected(self):
        req=planning.planning_request(GOAL,NONCE)
        b=binding(req)
        with self.assertRaises(ValueError):
            planning.decode_result(req|{"goal":"different goal"},reply(b,plan()),b)

    def test_bool_equivalence_is_not_binding_identity(self):
        req=planning.planning_request(GOAL,NONCE)
        b=binding(req)
        bad=b|{"parent_id":True}
        with self.assertRaises(ValueError):
            planning.decode_result(req,reply(bad,plan()),b)

    def test_nonfinite_json_fields_rejected(self):
        req=planning.planning_request(GOAL,NONCE)
        b=binding(req)
        valid=reply(b,plan())
        body=json.loads(base64.b64decode(valid["stdout"]))
        body["unused"]=float("nan")
        raw=json.dumps(body).encode()
        with self.assertRaises(ValueError):
            planning.decode_result(req,valid|{"stdout":base64.b64encode(raw).decode(),
                    "output_sha256":hashlib.sha256(raw).hexdigest()},b)

    def test_overlong_reply_rejected_and_invalid_text_no_plan(self):
        req=planning.planning_request(GOAL,NONCE)
        b=binding(req)
        raw=b" "*65537
        with self.assertRaises(ValueError):
            planning.decode_result(req,{"binding":b,"stdout":base64.b64encode(raw).decode(),
                "output_sha256":hashlib.sha256(raw).hexdigest(),"returncode":0},b)
        x=plan();x["tasks"][0]["title"]="bad\x00"
        with self.assertRaises(ValueError):
            planning.validate_plan(x)

    def test_duplicate_objectives_and_priority_tie(self):
        x=plan();x["tasks"][0]["depends_on"]=[]
        x["tasks"][0]["priority"]=50
        self.assertEqual([t["id"] for t in planning.validate_plan(x)["tasks"]],["t1","t2"])
        x["tasks"][0].update(test_file=x["tasks"][1]["test_file"],
                            objective=x["tasks"][1]["objective"].upper())
        with self.assertRaises(ValueError):
            planning.validate_plan(x)


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.req=planning.planning_request(GOAL,NONCE)
        b=binding(self.req)
        self.evidence=planning.decode_result(self.req,reply(b,plan()),b)
        self.state={"grant":{"request":self.req,"private":"not for display"},
                    "mac":"private-mac-fixture","phase":"review","evidence":self.evidence}

    def show(self,**changes):
        return planning.summary(json.dumps(self.state|changes))

    def test_valid_plan_summary_minimal(self):
        out=self.show()
        self.assertEqual(out["goal"],GOAL)
        self.assertEqual([t["id"] for t in out["plan"]["tasks"]],["t1","t2"])
        self.assertFalse(out["execution_authorized"])
        self.assertNotIn("private",json.dumps(out))

    def test_rejects_unrelated_or_escalated_evidence(self):
        for update in ({"request_sha256":"0"*64},{"execution_authorized":True},
                       {"output_sha256":"no digest"}):
            with self.subTest(update=update):
                self.assertIsNone(self.show(evidence=self.evidence|update))

    def test_rejects_unknown_phase_and_prepared_without_plan(self):
        self.assertIsNone(self.show(phase="secret phase"))
        self.assertIsNone(self.show(phase="prepared",evidence=None))

    def test_prepared_dashboard_hides_invalid_identifiers(self):
        state=self.show(phase="prepared",prepared_batch_sha256="b"*64,
            prepared_tasks=[{"issue":1,"pr":2},{"issue":3,"pr":"private string"}])
        self.assertIsNone(state)
        good=self.show(phase="prepared",prepared_batch_sha256="b"*64,
            prepared_tasks=[{"issue":1,"pr":2},{"issue":3,"pr":4}])
        self.assertEqual(good["prepared_tasks"],[{"issue":1,"pr":2},{"issue":3,"pr":4}])

    def test_progress_only_reports_recognized_created_ids_and_pending_intent(self):
        state=self.show(phase="preparing",preparation_log=[
            {"task":"t1","event":"issue_created","issue":123},
            {"task":"t9","event":"pr_created","pr":999},
            {"task":"t1","event":"pr_intent","pr":456}])
        self.assertEqual(state["public_progress"],[{"task":"t1","issue":123}])
        self.assertEqual(state["pending_write"],{"task":"t1","event":"pr_intent"})

    def test_batch_summary_keeps_private_grants_out_and_marks_unconfirmed(self):
        state={"grant":{"prepared":[{"work_pr":123},{}],"secret":"private-batch-sentinel"},
               "receipts":[{"head":"a"*40,"proof":{"ci":"passed","run":456,"head":"a"*40}}],
               "index":1,"phase":"await_ci","mac":"private-mac-sentinel"}
        out=planning.native_batch_summary(json.dumps(state))
        self.assertEqual(out["completed"],1)
        self.assertEqual(out["deliveries"],[{"pr":123,"run":456}])
        self.assertNotIn("private",json.dumps(out))
        state["receipts"][0]["proof"]["head"]="b"*40
        invalid=planning.native_batch_summary(json.dumps(state))
        self.assertEqual(invalid["deliveries"],[])
        self.assertEqual(invalid["completed"],0)
        self.assertEqual(invalid["reported_completed"],1)
        self.assertIsNone(planning.native_batch_summary(json.dumps(state|{"index":2})))
        self.assertIsNone(planning.native_batch_summary(json.dumps(state|{"phase":"done"})))

    def test_duplicate_pr_or_ci_receipt_not_counted_as_two_deliveries(self):
        record={"head":"a"*40,"proof":{"ci":"passed","run":456,"head":"a"*40}}
        state={"grant":{"prepared":[{"work_pr":123},{"work_pr":123}]},
               "receipts":[record,record],"index":2,"phase":"done"}
        out=planning.native_batch_summary(json.dumps(state))
        self.assertEqual(out["deliveries"],[])
        self.assertEqual(out["completed"],0)
        self.assertEqual(out["phase"],"done_unverified")
        self.assertEqual(out["reported_completed"],2)

if __name__=="__main__":unittest.main()
