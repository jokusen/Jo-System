"""Fixed root capability tests: temporary files and synthetic systemd only."""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import antigravity_batch as batch
from ops.runner import native_runner as runner
from ops.runner import native_systemd as profile
from ops.runner import native_owner_helper as helper
from ops.runner import native_systemd_worker as worker
import test_antigravity_batch as batch_tests

class TurnTests(unittest.TestCase):
    def setUp(self):
        self.temp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.claims=self.temp/"claims";self.claims.mkdir(mode=0o700)
        self.runtime=self.temp/"runtime";self.runtime.mkdir()
        self.enterContext(patch.object(runner,"claims",return_value=self.claims))
        self.enterContext(patch.object(runner,"ROOT",self.runtime))
        actual_read=runner.read_claim
        self.enterContext(patch.object(runner,"read_claim",side_effect=lambda p:actual_read(p,uid=os.getuid())))
        self.raw=b"synthetic archive only"
        import jocontrol_work_pilot as pilot
        # These issue IDs are not fixed in the installed runner.
        self.issues=(90001,90002,90003)
        self.pins=tuple((pilot.issue_request_id(n),n+10,head,tree,runner.sha(self.raw),path)
            for n,head,tree,path in zip(self.issues,("1"*40,"2"*40,"5"*40),("3"*40,"4"*40,"6"*40),
               ("tests/test_work_source_capsule.py","tests/test_handoff_ci_observation.py","tests/test_work_source_capsule.py")))
        # Synthetic turn tests use a stub capsule; separate tests below
        # exercise the actual root archive parser against complete bytes.
        self.archive_check=self.enterContext(patch.object(runner,"validate_source_capsule"))
        self.replies=b'{"synthetic":"provider data only"}'
        self.calls=[]
        self.stop=self.enterContext(patch.object(runner,"stop_stage"))
        self.active=self.enterContext(patch.object(runner,"check_active"))
        self.one=self.enterContext(patch.object(runner,"one",side_effect=self.step))
        self.helper=self.enterContext(patch.object(runner,"helper",side_effect=self.reply))

    def binding(self,i=0,**changes):
        return runner.binding(1,i,"a"*32,self.pins[i][0],self.request({"index":i})["request_sha256"])|changes

    def request(self,b):
        pin=self.pins[b["index"]]
        r={"tree":pin[3],"archive_sha256":pin[4],"prompt":"Synthetic fixture only.",
            "input_sha256":runner.sha(b"Synthetic fixture only."),
            "execution_authorized":False,"provider_dispatch":"NONE",
            "baseline_tests":profile.TASKS[pin[5]]["baseline"],
            "class":profile.TASKS[pin[5]]["class"],"task_sha256":"c"*64,"launcher_sha256":"b"*64,
            "original":"synthetic original",
            "preparation":{"request_id":pin[0],"work_pr":pin[1],"expected_head_sha":pin[2],
                           "base_sha":runner.BASE,"repository":"jo-reference-owner/JoTasks","allowed_test_file":pin[5],
                           "work_branch":"pilot/work-task-issue-"+str(self.issues[b["index"]]),
                           "target_branch":runner.TARGET,"test_profile":"jotasks-stdlib-simulated",
                           "scope_sha256":"d"*64,"claim_branch":"pilot/work-claim-"+pin[0],
                           "execution_authorized":False,"provider_dispatch":"NONE"}}
        return r|{"request_sha256":runner.sha(runner.wire(r))}

    def candidate(self,b):
        pin=self.pins[b["index"]];content="synthetic test source"
        return {"request_sha256":b["request_sha256"],"source_sha256":runner.sha(content.encode()),
                "output_sha256":runner.sha(self.replies),"content":content,"path":pin[5]}

    def reply(self,op,b,raw=b""):
        if op=="prepare":
            prior=self.binding(b["index"]-1,approval_id=b["approval_id"],parent_id=b["parent_id"]) if b["index"] else None
            return {"request":self.request(b),"archive":base64.b64encode(self.raw).decode(),
                    "predecessor":prior}
        if op=="candidate":
            self.assertEqual(raw,self.replies)
            c=self.candidate(b);p=profile.TASKS[c["path"]]
            return {"candidate":c,"methods":[p["class"]+".test_new"],
                    "mutations":{n:"synthetic mutation "+n for n in p["mutations"]}}
        raise AssertionError(op)

    def step(self,b,phase,op,request,archive,**kwargs):
        self.calls.append((b["index"],phase))
        if op=="native-generate":
            data={"request_sha256":b["request_sha256"],"returncode":0,
                  "stdout":base64.b64encode(self.replies).decode(),"stderr":""}
            return 0,("SYSTEMD_DIRECT_ISOLATION_PASS\nNATIVE_RESULT "+json.dumps(data)+"\n").encode(),b""
        count=request["baseline_tests"] if op=="baseline" else request["baseline_tests"]+1 if op=="candidate" else 1
        passed=not phase.startswith("mutation")
        proof={"tests":count,"failures":0 if passed else 1,"errors":0,"skipped":0,"successful":passed}
        marker={"operation":op,"returncode":0 if passed else 1,"count":count}
        out="SYSTEMD_DIRECT_ISOLATION_PASS\nISOLATION_PASS\n"+json.dumps(proof)+"\nSYSTEMD_OFFLINE_RESULT "+json.dumps(marker)+"\n"
        return 0,out.encode(),b""

    def test_codex_signed_request_uses_existing_root_claim_and_result_binding(self):
        request=profile.project_request("jodata","Codex: JoData tests","a"*40,0,"e"*32,
                                       ["README.md"],provider="codex")
        binding=runner.plan_binding(1,"a"*32,"e"*32,request["request_sha256"])
        self.helper.side_effect=lambda op,b:{"request":request}
        result=runner.run_plan(binding)
        self.assertEqual(result["provider"],"codex")
        self.assertEqual(result["binding"],binding)
        self.assertEqual(runner.read_claim(runner.claim_path(binding))["phase"],"COMPLETE_CLEANED")
        self.assertEqual(self.calls,[(0,"native-generate")])
        with self.assertRaises(FileExistsError):runner.run_plan(binding)
        self.assertEqual(len(self.calls),1)

    def test_codex_descriptor_mounts_only_fixed_binary_and_readonly_auth(self):
        from ops.runner import isolation
        request=profile.build_request("a"*32,"native-generate")
        props=profile.descriptor(request,isolation.common,provider="codex")["properties"]
        self.assertIn(str(profile.CODEX)+":/payload/codex",props["BindReadOnlyPaths"].split())
        self.assertIn(str(profile.CODEX_AUTH)+":/payload/codex-auth.json",props["BindReadOnlyPaths"].split())
        self.assertNotIn("BindPaths",props)
        self.assertNotIn(str(profile.STATE),props["BindReadOnlyPaths"])
        self.assertEqual(props["PrivateNetwork"],"yes")
        self.assertEqual(props["IPAddressDeny"],"any")
        self.assertEqual(props["RestrictNamespaces"],"yes")
        self.assertEqual(props["NoNewPrivileges"],"yes")
        with self.assertRaises(ValueError):profile.descriptor(request,isolation.common,provider="other")

    def test_project_capture_failures_cross_root_as_fixed_reasons(self):
        b=self.binding()
        for reason in ("NATIVE_PROJECT_CAPTURE_TIMEOUT","NATIVE_PROJECT_CAPTURE_OUTPUT_LIMIT"):
            out=("SYSTEMD_DIRECT_ISOLATION_PASS\nNATIVE_CAPTURE_FAILURE "+reason+"\n").encode()
            with self.assertRaisesRegex(ValueError,reason):
                runner.model_answer(b,1,out,b"private stderr")
            frame=profile.native_error_frame(ValueError(reason))
            with self.assertRaisesRegex(ValueError,reason):
                profile.native_response(frame,b)
        with self.assertRaisesRegex(ValueError,"NATIVE_MODEL_UNCONFIRMED"):
            runner.model_answer(b,1,b"SYSTEMD_DIRECT_ISOLATION_PASS\nNATIVE_CAPTURE_FAILURE private text",b"")
    def test_native_model_rejection_is_specific_and_not_replayed(self):
        for field,value,reason in (
            ("returncode",1,"NATIVE_MODEL_EXIT_NONZERO"),
            ("stderr",base64.b64encode(b"private synthetic diagnostic").decode(),"NATIVE_MODEL_STDERR_PRESENT"),
            ("stdout","not valid base64!","NATIVE_MODEL_RESULT_FORMAT"),
            ("stdout","","NATIVE_MODEL_RESPONSE"),
        ):
            with self.subTest(field=field,value=value):
                # Each independent temporary claim fixture is only a simulated
                # turn. No actual provider call or production claim is touched.
                b=self.binding()
                def rejected(b,phase,op,request,archive,**kwargs):
                    rc,out,err=self.step(b,phase,op,request,archive,**kwargs)
                    if op=="native-generate":
                        lines=out.decode().splitlines()
                        data=json.loads(lines[-1].split(" ",1)[1]);data[field]=value
                        out=(lines[0]+"\nNATIVE_RESULT "+json.dumps(data)+"\n").encode()
                    return rc,out,err
                self.one.side_effect=rejected
                self.calls.clear()
                with self.assertRaisesRegex(ValueError,reason):runner.run(b)
                self.assertEqual(self.calls,[(0,"baseline"),(0,"native-generate")])
                self.assertEqual(runner.read_claim(runner.claim_path(b))["phase"],"FAILED_CLEANED")
                frame=profile.native_error_frame(ValueError(reason))
                with self.assertRaisesRegex(ValueError,reason):profile.native_response(frame,b)
                with self.assertRaises(FileExistsError):runner.run(b)
                self.assertEqual(self.calls,[(0,"baseline"),(0,"native-generate")])
                # Retire only the synthetic claim to isolate the next subcase.
                runner.claim_path(b).unlink()

    def test_candidate_rejection_reason_is_allowlisted_not_raw(self):
        cases=[
            (ValueError("NATIVE_REVIEW_CALL"),"NATIVE_REVIEW_CALL"),
            (ValueError("private synthetic provider text"),"NATIVE_CANDIDATE_REJECTED"),
            (json.JSONDecodeError("private synthetic text","x",0),"NATIVE_CANDIDATE_JSON_INVALID"),
            (TypeError("private synthetic detail"),"NATIVE_CANDIDATE_REJECTED"),
        ]
        for error,reason in cases:
            with self.subTest(reason=reason),patch.object(helper.provider,"candidate",side_effect=error):
                self.assertEqual(helper.review_candidate({},b"",b"synthetic"),{"error":reason})
        b=self.binding()
        with patch.object(helper.provider,"candidate",return_value={}), \
             patch.object(helper.review,"review_methods",side_effect=ValueError("NATIVE_REVIEW_NAME")):
            self.assertEqual(helper.review_candidate({},b"",b"synthetic"),{"error":"NATIVE_REVIEW_NAME"})
        original=self.reply
        def rejects(op,b,raw=b""):
            if op=="candidate":raise ValueError("NATIVE_REVIEW_CALL")
            return original(op,b,raw)
        self.helper.side_effect=rejects
        with self.assertRaisesRegex(ValueError,"NATIVE_REVIEW_CALL"):runner.run(b)
        self.assertEqual(self.calls,[(0,"baseline"),(0,"native-generate")])
        self.assertEqual(runner.read_claim(runner.claim_path(b))["phase"],"FAILED_CLEANED")

    def test_root_diagnostic_frames_are_bounded_and_fail_closed(self):
        b=self.binding()
        self.assertEqual(profile.native_error_frame(ValueError("private synthetic path")),
                         {"ok":False,"error":"NATIVE_ROOT_TURN_UNCONFIRMED"})
        for value in ({"ok":False,"error":"private synthetic path"},
                      {"ok":False,"error":"ValueError"},
                      {"ok":False,"error":"NATIVE_REVIEW_CALL","detail":"private"},
                      {"ok":0,"error":"NATIVE_REVIEW_CALL"}):
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,"^NATIVE_ROOT_TURN_UNCONFIRMED$"):
                profile.native_response(value,b)
        with self.assertRaisesRegex(ValueError,"^NATIVE_ROOT_BINDING_CHANGED$"):
            profile.native_response({"ok":True,"result":{"binding":{}}},b)
        self.assertEqual(profile.native_response({"ok":True,"result":{"binding":b}},b),{"binding":b})

    def test_retired_claims_are_read_only_history_not_executable(self):
        old=self.binding()|{"request_id":runner.RETIRED_REQUESTS[0]}
        path=self.claims/(old["request_id"]+".json")
        runner.write_claim(path,{"binding":old,"phase":"COMPLETE_CLEANED"},create=True)
        self.assertTrue(runner.idle())
        self.assertEqual(runner.read_claim(path)["binding"],old)
        with self.assertRaisesRegex(ValueError,"NATIVE_TURN_BINDING"):
            runner.run(old)
        with self.assertRaises(ValueError):runner.claim_path(old)
        self.assertEqual(self.calls,[])
        # Old uncertain claims cannot be ignored or silently retired.
        runner.write_claim(path,{"binding":old,"phase":"CLEANUP_PENDING"})
        with self.assertRaisesRegex(ValueError,"NATIVE_TURN_BINDING"):runner.idle()
        self.assertEqual(self.calls,[])

    def test_exact_two_ordered_turns_no_replay(self):
        first=self.binding();second=self.binding(1)
        with self.assertRaises(FileNotFoundError):runner.run(second)
        self.assertEqual(self.calls,[])
        result=runner.run(first)
        self.assertEqual(result["binding"],first)
        self.assertEqual(result["baseline"]["tests"],75)
        self.assertEqual(result["functional"]["tests"],76)
        self.assertEqual(len(result["semantic"]["witnesses"]),3)
        self.assertEqual(self.calls,[(0,p) for p in runner.PHASES])
        self.assertEqual(json.loads((self.claims/(first["request_id"]+".json")).read_text())["phase"],"COMPLETE_CLEANED")
        with self.assertRaises(FileExistsError):runner.run(first)
        with self.assertRaisesRegex(ValueError,"NATIVE_PREDECESSOR_CLAIM"):
            runner.run(second|{"approval_id":"c"*32})
        original_reply=self.reply
        def wrong_previous(op,b,raw=b""):
            response=original_reply(op,b,raw)
            if op=="prepare":response["predecessor"]["request_sha256"]="f"*64
            return response
        self.helper.side_effect=wrong_previous
        with self.assertRaisesRegex(ValueError,"NATIVE_PREDECESSOR_CLAIM"):runner.run(second)
        self.assertEqual(self.calls,[(0,p) for p in runner.PHASES])
        self.helper.side_effect=original_reply
        result=runner.run(second)
        self.assertEqual(result["baseline"]["tests"],86)
        self.assertEqual(result["functional"]["tests"],87)
        self.assertEqual(self.calls,[(i,p) for i in (0,1) for p in runner.PHASES])
        with self.assertRaises(FileExistsError):runner.run(second)

    def test_advisory_plan_reuses_only_native_generation_and_durable_claim(self):
        request=profile.planning_request("Synthetisches Testziel.", "a"*32)
        b=runner.plan_binding(11,"b"*32,request["request_id"],request["request_sha256"])
        self.helper.side_effect=lambda op,b,raw=b"":{"request":request} if op=="prepare" else self.fail(op)
        result=runner.run(b)
        self.assertEqual(self.calls,[(0,"native-generate")])
        self.assertEqual(result["binding"],b)
        self.assertEqual(result["output_sha256"],runner.sha(self.replies))
        self.assertEqual(runner.read_claim(runner.claim_path(b))["phase"],"COMPLETE_CLEANED")
        with self.assertRaises(FileExistsError):runner.run(b)
        self.assertEqual(self.calls,[(0,"native-generate")])

    def test_project_request_reuses_native_text_turn_and_refuses_tampering(self):
        request=profile.project_request("jodata","JoData: synthetisches Ziel", "a"*40,0,"a"*32,
                                        ["jodata/duplicate_pages.py"])
        b=runner.plan_binding(11,"b"*32,request["request_id"],request["request_sha256"])
        with patch.object(runner,"helper",return_value={"request":request|{"prompt":"changed"}}):
            with self.assertRaisesRegex(ValueError,"NATIVE_PLAN_REQUEST"):runner.run(b)
        self.assertEqual(self.calls,[])
        with patch.object(runner,"helper",return_value={"request":request}):
            result=runner.run(b)
        self.assertEqual(result["binding"],b)
        self.assertEqual(self.calls,[(0,"native-generate")])

    def test_compound_turns_use_same_text_only_claim_and_refuse_tampering(self):
        plan={"paths":["jodata/a.py","jodata/b.py","tests/test_a.py","tests/test_b.py"],
              "sizes":[60000,60000,100,100]}
        part={"part":0,"total":2,"objective":"Handle empty synthetic input",
              "sources":{"AGENTS.md":"Offline test rules.","jodata/a.py":"def count(x): return len(x)",
                         "tests/test_a.py":None}}
        cases=[(3,plan,"gemini","1"*32),(4,part,"codex","2"*32)]
        for index,context,provider,nonce in cases:
            with self.subTest(index=index,provider=provider):
                request=profile.project_request("jodata","JoData: synthetisches Ziel", "a"*40,index,nonce,context,provider=provider)
                b=runner.plan_binding(11,"b"*32,nonce,request["request_sha256"])
                self.assertIs(request["execution_authorized"],False)
                self.assertEqual(request["provider_dispatch"],"NONE")
                with patch.object(runner,"helper",return_value={"request":request|{"prompt":"changed"}}):
                    with self.assertRaisesRegex(ValueError,"NATIVE_PLAN_REQUEST"):runner.run(b)
                with patch.object(runner,"helper",return_value={"request":request}):
                    result=runner.run(b)
                self.assertEqual(result["binding"],b)
                self.assertEqual(result.get("provider","gemini"),provider)
                self.assertEqual(runner.read_claim(runner.claim_path(b))["phase"],"COMPLETE_CLEANED")
                with patch.object(runner,"helper",return_value={"request":request}):
                    with self.assertRaises(FileExistsError):runner.run(b)
        self.assertEqual(self.calls,[(0,"native-generate"),(0,"native-generate")])

    def test_decomposition_uses_existing_text_only_claim_and_fixed_context(self):
        context={"catalog":["jodata/duplicate_pages.py","tests/test_existing.py"],
                 "sources":{"jodata/duplicate_pages.py":"def duplicate_next_page(*a): pass",
                            "AGENTS.md":"Offline test rules."}}
        for provider,nonce in (("gemini","1"*32),("codex","2"*32)):
            with self.subTest(provider=provider):
                request=profile.project_request("jodata","JoData: Prüfe Grenzfälle.", "a"*40,2,nonce,context,provider=provider)
                b=runner.plan_binding(11,"b"*32,nonce,request["request_sha256"])
                self.assertFalse(request["execution_authorized"])
                with patch.object(runner,"helper",return_value={"request":request|{"prompt":"changed"}}):
                    with self.assertRaisesRegex(ValueError,"NATIVE_PLAN_REQUEST"):runner.run(b)
                with patch.object(runner,"helper",return_value={"request":request}):
                    result=runner.run(b)
                self.assertEqual(result["binding"],b)
                self.assertEqual(result.get("provider","gemini"),provider)
                self.assertEqual(runner.read_claim(runner.claim_path(b))["phase"],"COMPLETE_CLEANED")
                with patch.object(runner,"helper",return_value={"request":request}):
                    with self.assertRaises(FileExistsError):runner.run(b)
        self.assertEqual(self.calls,[(0,"native-generate"),(0,"native-generate")])
        for bad in (context|{"commands":["echo"]},
                    context|{"sources":context["sources"]|{"other.py":"secret"}},
                    context|{"catalog":["../private.py"]}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                profile.project_request("jodata","JoData: Tests", "a"*40,2,"3"*32,bad)
        with self.assertRaises(ValueError):
            profile.project_request("jo-system","Jo-System: Tests", "a"*40,2,"3"*32,context)

    def test_decomposition_exit_categories_only_after_bound_cleanup(self):
        context={"catalog":["jodata/duplicate_pages.py","tests/test_existing.py"],
                 "sources":{"jodata/duplicate_pages.py":"def duplicate_next_page(*a): pass",
                            "AGENTS.md":"Offline test rules."}}
        for i,(message,category) in enumerate((
                (b"quota exceeded private payload","QUOTA"),
                (b"authentication required private payload","AUTH"),
                (b"ECONNRESET private payload","NETWORK"),
                (b"private unknown message","OTHER"))):
            with self.subTest(category=category):
                nonce=f"{i+1:032x}"
                r=profile.project_request("jodata","JoData: Tests", "a"*40,2,nonce,context)
                b=runner.plan_binding(11,"b"*32,nonce,r["request_sha256"])
                data={"request_sha256":r["request_sha256"],"returncode":1,"stdout":"",
                      "stderr":base64.b64encode(message).decode()}
                out=("SYSTEMD_DIRECT_ISOLATION_PASS\nNATIVE_RESULT "+json.dumps(data)+"\n").encode()
                self.helper.side_effect=None;self.helper.return_value={"request":r}
                self.one.side_effect=None;self.one.return_value=(0,out,b"")
                with self.assertRaisesRegex(ValueError,"NATIVE_DECOMPOSITION_EXIT_"+category) as exc:runner.run(b)
                self.assertEqual(runner.read_claim(runner.claim_path(b))["phase"],"FAILED_CLEANED")
                frame=profile.native_error_frame(exc.exception)
                self.assertNotIn("private",json.dumps(frame))
                self.assertEqual(frame["error"],"NATIVE_DECOMPOSITION_EXIT_"+category)
                with self.assertRaises(ValueError):profile.native_response(frame,b)
        nonce="9"*32
        r=profile.project_request("jodata","JoData: Tests","a"*40,2,nonce,context)
        b=runner.plan_binding(11,"b"*32,nonce,r["request_sha256"])
        data={"request_sha256":r["request_sha256"],"returncode":1,"stdout":"","stderr":base64.b64encode(b"quota exceeded").decode()}
        self.helper.return_value={"request":r}
        self.one.return_value=(0,("SYSTEMD_DIRECT_ISOLATION_PASS\nNATIVE_RESULT "+json.dumps(data)+"\n").encode(),b"")
        self.stop.side_effect=RuntimeError("cleanup failed")
        with self.assertRaisesRegex(ValueError,"NATIVE_ROOT_TURN_UNCONFIRMED"):runner.run(b)
        self.assertEqual(runner.read_claim(runner.claim_path(b))["phase"],"CLEANUP_PENDING")

    def test_codex_decomposition_only_confirmed_failures_qualify_for_switch(self):
        b=self.binding()
        for reason,expected in (("NATIVE_CODEX_AUTH_REQUIRED","NATIVE_DECOMPOSITION_EXIT_AUTH"),
                                ("NATIVE_CODEX_TURN_FAILED","NATIVE_DECOMPOSITION_EXIT_OTHER"),
                                ("NATIVE_CODEX_TIMEOUT","NATIVE_CODEX_TIMEOUT"),
                                ("NATIVE_CODEX_PROTOCOL_FAILED","NATIVE_CODEX_PROTOCOL_FAILED")):
            out=("SYSTEMD_DIRECT_ISOLATION_PASS\nNATIVE_CAPTURE_FAILURE "+reason+"\n").encode()
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(ValueError,expected):
                    runner.model_answer(b,1,out,b"",decomposition=True,provider="codex")
                with self.assertRaisesRegex(ValueError,reason):
                    runner.model_answer(b,1,out,b"",decomposition=False,provider="codex")

    def test_advisory_plan_wrong_prompt_refused_before_claim_or_service(self):
        request=profile.planning_request("Synthetisches Testziel.", "a"*32)
        b=runner.plan_binding(11,"b"*32,request["request_id"],request["request_sha256"])
        self.helper.side_effect=lambda op,b,raw=b"":{"request":request|{"prompt":"changed"}}
        with self.assertRaisesRegex(ValueError,"NATIVE_PLAN_REQUEST"):runner.run(b)
        self.assertEqual(self.calls,[]);self.assertEqual(list(self.claims.iterdir()),[])
        with self.assertRaises(ValueError):runner.validate(b|{"index":1})
        with self.assertRaises(ValueError):runner.run(b|{"schema":runner.SCHEMA})
        self.assertEqual(self.calls,[])

    def test_third_turn_requires_exact_second_claim(self):
        self.assertEqual(runner.run(self.binding(0))["binding"],self.binding(0))
        with self.assertRaises(FileNotFoundError):runner.run(self.binding(2))
        self.assertEqual(runner.run(self.binding(1))["binding"],self.binding(1))
        self.assertEqual(runner.run(self.binding(2))["binding"],self.binding(2))
        self.assertEqual(self.calls,[(i,p) for i in range(3) for p in runner.PHASES])
        with self.assertRaises(FileExistsError):runner.run(self.binding(2))

    def test_changed_source_refuses_before_claim_or_service(self):
        b=self.binding()
        bad=self.reply("prepare",b)
        bad["request"]["tree"]="e"*40
        self.helper.return_value=None;self.helper.side_effect=None;self.helper.return_value=bad
        with self.assertRaisesRegex(ValueError,"NATIVE_PREPARED_DIGEST"):runner.run(b)
        r=bad["request"]
        r["preparation"]["base_sha"]="e"*40
        r["request_sha256"]=runner.sha(runner.wire({k:v for k,v in r.items() if k!="request_sha256"}))
        with self.assertRaisesRegex(ValueError,"NATIVE_PREPARED_PIN"):
            runner.run(b|{"request_sha256":r["request_sha256"]})
        self.assertEqual(self.calls,[])
        self.assertEqual(list(self.claims.iterdir()),[])

    def test_baseline_failure_never_dispatches_and_cannot_replay(self):
        self.one.side_effect=lambda *a,**kw:(1,b"",b"")
        b=self.binding()
        with self.assertRaisesRegex(ValueError,"NATIVE_OFFLINE_UNIT_FAILED"):runner.run(b)
        self.assertEqual(self.one.call_count,1)
        self.assertEqual(self.stop.call_count,len(runner.PHASES))
        self.assertEqual(json.loads((self.claims/(b["request_id"]+".json")).read_text())["phase"],"FAILED_CLEANED")
        with self.assertRaises(FileExistsError):runner.run(b)
        self.assertEqual(self.one.call_count,1)

    def test_failed_cleanup_blocks_other_launches_and_reaper_never_replays(self):
        b=self.binding();self.one.side_effect=RuntimeError("synthetic interrupt")
        self.stop.side_effect=RuntimeError("synthetic cleanup failure")
        with self.assertRaises(RuntimeError):runner.run(b)
        claim=self.claims/(b["request_id"]+".json")
        self.assertEqual(json.loads(claim.read_text())["phase"],"CLEANUP_PENDING")
        with self.assertRaisesRegex(ValueError,"NATIVE_CLEANUP_UNCONFIRMED"):runner.idle()
        self.stop.side_effect=None
        with patch.object(runner,"STATE",self.temp):
            self.assertTrue(runner.reap())
        self.assertEqual(json.loads(claim.read_text())["phase"],"FAILED_CLEANED")
        self.assertTrue(runner.idle())
        self.assertEqual(self.one.call_count,1)

    def test_root_boundary_accepts_only_fixed_binding(self):
        b=self.binding()
        for change in ({"argv":["sh"]},{"request_id":"../root"},{"index":profile.MAX_BATCH_TASKS},
                       {"parent_id":True},{"approval_id":"../root"},{"request_sha256":"x"*64}):
            with self.subTest(change=change),self.assertRaises(ValueError):runner.validate(b|change)
        # A syntactically valid new request is not a grant. The existing
        # authenticated owner helper and exact source check must admit it.
        for change in ({"request_id":"f"*32},{"index":1}):
            with self.subTest(change=change),self.assertRaises(ValueError):runner.run(b|change)
        self.assertEqual(self.calls,[])
        self.assertEqual(list(self.claims.iterdir()),[])
        with self.assertRaises(ValueError):runner.stage_for("../../home")

    def test_fake_ci_or_regression_success_is_not_test_evidence(self):
        b=self.binding();r=self.request(b)
        result=self.step(b,"mutation-0","regression",r,self.raw)
        with self.assertRaisesRegex(ValueError,"NATIVE_OFFLINE_EVIDENCE"):
            runner.offline_result(*result,"regression",1,True)
        good=self.step(b,"baseline","baseline",r,self.raw)
        with self.assertRaises(ValueError):runner.offline_result(good[0],good[1].replace(b"ISOLATION_PASS",b"MISSING"),good[2],"baseline",75,True)

    def test_pinned_delivery_preflight_checks_repo_and_exact_ref(self):
        import runner_owner
        request=self.request(self.binding())
        p=request["preparation"];p["work_branch"]="pilot/test"
        client=SimpleNamespace(_api=unittest.mock.Mock(side_effect=[
            {"full_name":"jo-reference-owner/JoTasks","archived":False,"permissions":{"push":True}},
            {"object":{"sha":p["expected_head_sha"]}}]))
        with patch.object(runner_owner,"gh_transport",return_value=client) as factory:
            self.assertIs(batch.delivery_client(request),client)
            factory.assert_called_once_with()
            self.assertEqual([x.args[1] for x in client._api.call_args_list],["","git/ref/heads/pilot/test"])
            client._api.side_effect=[{"full_name":"jo-reference-owner/JoTasks","archived":False,"permissions":{"push":False}}]
            with self.assertRaisesRegex(ValueError,"NATIVE_GITHUB_WRITE_UNAVAILABLE"):
                batch.delivery_client(request)
            client._api.side_effect=[{"full_name":"jo-reference-owner/JoTasks","archived":False,"permissions":{"push":True}},
                                     {"object":{"sha":"0"*40}}]
            with self.assertRaisesRegex(ValueError,"NATIVE_REF_CHANGED"):
                batch.delivery_client(request)

    def test_reviewed_result_saved_before_delivery_failure_no_model_replay(self):
        import runner_owner
        import antigravity_task_review
        import hmac
        b=self.binding();r=self.request(b);result=runner.run(b)
        r.update(launcher_sha256="b"*64,task_sha256="c"*64)
        p=r["preparation"]
        r["request_sha256"]=batch.digest({k:v for k,v in r.items() if k!="request_sha256"})
        binding=runner.binding(1,0,"a"*32,p["request_id"],r["request_sha256"])
        result["binding"]=binding
        candidate=self.candidate(b)|{"request_sha256":r["request_sha256"],"methods":["test_new"]}
        config={"tasks":[{"issue":205,"archive":str(self.temp/"fixture.zip")}]}
        task={k:r[k] for k in ("tree","archive_sha256","launcher_sha256","task_sha256","baseline_tests")}
        task["record"]={"issue_binding":{"issue":205}}
        self.temp.chmod(0o700);db=self.temp/"jobs.sqlite3";cfg=self.temp
        key=b"synthetic checkpoint key only"
        target=self.temp/"native-reviewed-results"/(p["request_id"]+".json")
        client=object()
        def fail_publish(*args,**kwargs):
            self.assertIs(kwargs["client"],client)
            self.assertTrue(target.is_file())
            self.assertEqual(target.stat().st_mode&0o777,0o600)
            saved=json.loads(target.read_bytes())
            self.assertTrue(hmac.compare_digest(saved["mac"],hmac.digest(key,
                batch.RESULT_DOMAIN+batch.wire(saved["value"]),"sha256").hex()))
            self.assertEqual(saved["value"]["binding"],binding)
            self.assertEqual(saved["value"]["candidate"],candidate)
            self.assertEqual(saved["value"]["receipt"]["semantic"],result["semantic"])
            self.assertEqual(saved["value"]["receipt"]["tree"],"d"*40)
            self.assertFalse(saved["value"]["delivery_authorized"])
            raise RuntimeError("GITHUB_REQUEST_FAILED")
        with patch.object(batch,"read_config",return_value=config), \
             patch.object(batch.provider,"prepare",return_value=r), \
             patch.object(batch.provider,"candidate",return_value=candidate), \
             patch.object(batch.provider,"review",return_value=candidate) as review, \
             patch.object(antigravity_task_review,"review_methods"), \
             patch.object(batch.provider,"expected_delivery_tree",return_value="d"*40), \
             patch("jocontrol_approval_http.read_key",return_value=key), \
             patch.object(batch,"delivery_client",return_value=client) as preflight, \
             patch.object(runner_owner,"call_native",return_value=result) as model, \
             patch.object(batch,"publish",side_effect=fail_publish) as delivery:
            kwargs=dict(approved_config_sha256=batch.digest(config),owner_check=lambda:None,
                        runtime_identity={"parent_id":1,"index":0,"approval_id":"a"*32})
            preflight.side_effect=ValueError("UNTRUSTED_GH_EXECUTABLE")
            with self.assertRaisesRegex(ValueError,"UNTRUSTED_GH_EXECUTABLE"):
                batch.execute(db,cfg,task,p,**kwargs)
            model.assert_not_called();delivery.assert_not_called()
            self.assertFalse(target.exists())
            preflight.side_effect=None
            with self.assertRaisesRegex(RuntimeError,"GITHUB_REQUEST_FAILED"):
                batch.execute(db,cfg,task,p,**kwargs)
            model.assert_called_once_with(binding);delivery.assert_called_once()
            original=target.read_bytes()
            with self.assertRaisesRegex(ValueError,"NATIVE_RESULT_ALREADY_SAVED"):
                batch.execute(db,cfg,task,p,**kwargs)
            self.assertEqual(target.read_bytes(),original)
            model.assert_called_once_with(binding);delivery.assert_called_once()
            saved=json.loads(original)["value"]
            with self.assertRaises(FileExistsError):
                batch.save_reviewed_result(db,cfg,r,binding,candidate,saved["receipt"],batch.digest(config))
            self.assertEqual(target.read_bytes(),original)
            self.assertEqual(list(target.parent.iterdir()),[target])
            # Use a separate temporary owner directory for an independent
            # simulated invocation; do not replay a real model or root claim.
            other=self.temp/"other";other.mkdir(mode=0o700)
            target2=other/"native-reviewed-results"/target.name
            review.side_effect=RuntimeError("GITHUB_READ_UNAVAILABLE")
            with self.assertRaisesRegex(RuntimeError,"GITHUB_READ_UNAVAILABLE"):
                batch.execute(other/"jobs.sqlite3",cfg,task,p,**kwargs)
            self.assertEqual(target2.read_bytes(),original)
            delivery.assert_called_once()

    def test_failing_subtests_are_counted_separately_from_test_methods(self):
        class Synthetic(unittest.TestCase):
            def test_many(self):
                for i in range(7):
                    with self.subTest(i=i):self.assertTrue(False)
        measured=unittest.TestResult()
        Synthetic("test_many").run(measured)
        self.assertEqual((measured.testsRun,len(measured.failures),len(measured.errors)),(1,7,0))
        observation={"tests":1,"failures":7,"errors":0,"skipped":0,"successful":False}
        marker={"operation":"regression","returncode":1,"count":1}
        def output(value):
            return ("SYSTEMD_DIRECT_ISOLATION_PASS\nISOLATION_PASS\n"+json.dumps(value)+
                    "\nSYSTEMD_OFFLINE_RESULT "+json.dumps(marker)+"\n").encode()
        witness=runner.offline_result(0,output(observation),b"","regression",1,False)
        self.assertEqual(witness["failures"],7)
        b=self.binding();result=runner.run(b);r=self.request(b)
        c=self.candidate(b)|{"methods":["test_new"]}
        result["semantic"]["witnesses"][0].update(witness)
        batch.verify_runtime_result(b,r,c,result)
        for changes in ({"failures":0},{"failures":-1},{"failures":True},
                        {"errors":profile.MAX_WITNESS_EVENTS},{"tests":2},{"skipped":1},
                        {"successful":True}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                runner.offline_result(0,output(observation|changes),b"","regression",1,False)
        # Multiple failing subtests never make baseline/functional/normal
        # validation green, and a passing mutation is never evidence.
        for key in ("baseline","functional"):
            with self.assertRaises(ValueError):
                batch.verify_runtime_result(b,r,c,result|{key:result[key]|{"failures":7}})
        result["semantic"]["normal"]["errors"]=7
        with self.assertRaises(ValueError):batch.verify_runtime_result(b,r,c,result)
        self.assertFalse(profile.valid_failure_counts(0,0,False))
        self.assertFalse(profile.valid_failure_counts(7,0,True))

    def test_owner_independently_verifies_result_and_witness_binding(self):
        b=self.binding();result=runner.run(b);r=self.request(b)
        c=self.candidate(b)|{"methods":["test_new"]}
        batch.verify_runtime_result(b,r,c,result)
        for change in ({"source_sha256":"f"*64},{"binding":self.binding(1)},
                       {"functional":result["functional"]|{"tests":75}},
                       {"semantic":result["semantic"]|{"witnesses":[]}},
                       {"semantic":result["semantic"]|{"witnesses":[None]}},
                       {"baseline":result["baseline"]|{"failures":1}}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                batch.verify_runtime_result(b,r,c,result|change)


class ReusableCapsuleTests(unittest.TestCase):
    def setUp(self):
        import jocontrol_work_pilot as pilot
        from ops.work_pilot import work_source_preflight as check
        self.check=check
        self.number=90003
        self.selected="tests/test_work_source_capsule.py"
        self.marker="docs/work-pilot/issue-"+str(self.number)+".md"
        self.original=b"synthetic test source"
        self.base={"jotasks.py":b"synthetic base",self.selected:self.original,
                   **{name:b"synthetic core" for name in profile.CORE}}
        self.launcher=b"synthetic launcher"
        self.parent="5"*40
        self.preparation={"request_id":pilot.issue_request_id(self.number),"work_pr":90004,
            "work_branch":"pilot/work-task-issue-"+str(self.number)+"-20261229",
            "expected_head_sha":self.parent,"base_sha":runner.BASE,"repository":runner.REPO,
            "target_branch":runner.TARGET,"test_profile":"jotasks-stdlib-simulated",
            "scope_sha256":"a"*64,"claim_branch":"pilot/work-claim-"+pilot.issue_request_id(self.number),
            "allowed_test_file":self.selected,"execution_authorized":False,"provider_dispatch":"NONE"}
        self.enterContext(patch.object(runner,"BASE_TREE",check.tree_hash(self.entries(self.base))))

    def entries(self,files):
        return [{"path":path,"mode":"100644","size":len(data),"sha256":runner.sha(data),
                 "blob":self.check.git_hash("blob",data)} for path,data in sorted(files.items())]

    def packet(self,*,base=None,marker=None,duplicate=False,unlisted=False,nonregular=False,changed_bytes=False):
        import io,stat,zipfile,warnings
        files=dict(self.base if base is None else base)
        files[self.marker]=b"New synthetic test task." if marker is None else marker
        entries=self.entries(files);tree=self.check.tree_hash(entries)
        manifest={"schema":"jotasks-work-source-capsule-v1","repository":runner.REPO,
                  "head":self.parent,"tree":tree,"files":entries}
        mem=io.BytesIO()
        with zipfile.ZipFile(mem,"w") as z:
            def add(name,data,mode=stat.S_IFREG|0o644):
                info=zipfile.ZipInfo(name);info.create_system=3;info.external_attr=mode<<16
                z.writestr(info,data)
            add("manifest.json",runner.wire(manifest));add("work_source_preflight.py",self.launcher)
            for path,data in files.items():
                mode=(stat.S_IFLNK|0o777) if nonregular and path==self.marker else (stat.S_IFREG|0o644)
                add("source/"+path,b"changed" if changed_bytes and path==self.marker else data,mode)
            if unlisted:add("source/unlisted.py",b"not in manifest")
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore",UserWarning);add("source/"+self.marker,files[self.marker])
        raw=mem.getvalue();prompt="Synthetic bounded request."
        request={"preparation":dict(self.preparation),"tree":tree,"archive_sha256":runner.sha(raw),
                 "task_sha256":runner.sha(files[self.marker]),"launcher_sha256":runner.sha(self.launcher),
                 "original":self.original.decode(),"prompt":prompt,"input_sha256":runner.sha(prompt.encode()),
                 "class":profile.TASKS[self.selected]["class"],"baseline_tests":profile.TASKS[self.selected]["baseline"],
                 "execution_authorized":False,"provider_dispatch":"NONE"}
        request["request_sha256"]=runner.sha(runner.wire(request))
        binding=runner.binding(100,0,"a"*32,self.preparation["request_id"],request["request_sha256"])
        return binding,{"request":request,"archive":base64.b64encode(raw).decode(),"predecessor":None}

    def test_new_issue_capsule_admitted_against_unchanged_root_base(self):
        b,packet=self.packet()
        request,raw,prior=runner.validate_prepared(b,packet)
        self.assertIsNone(prior);self.assertEqual(request,packet["request"])
        self.assertEqual(runner.sha(raw),request["archive_sha256"])
        self.assertNotIn(b["request_id"],runner.RETIRED_REQUESTS)
        self.assertEqual(runner.source_tree(self.entries(self.base)),runner.BASE_TREE)

    def test_source_changes_and_malformed_archives_fail_before_claim(self):
        for kwargs,reason in (
            ({"base":self.base|{"jotasks.py":b"unreviewed source change"}},"NATIVE_ARCHIVE_BASE_TREE"),
            ({"marker":b"x"*4097},"NATIVE_ARCHIVE_BASE_TREE"),
            ({"duplicate":True},"NATIVE_ARCHIVE_MEMBERS"),
            ({"unlisted":True},"NATIVE_ARCHIVE_MEMBERS"),
            ({"nonregular":True},"NATIVE_ARCHIVE_MEMBERS"),
            ({"changed_bytes":True},"NATIVE_SOURCE_BYTES"),
        ):
            with self.subTest(kwargs=list(kwargs)),self.assertRaisesRegex(ValueError,reason):
                b,packet=self.packet(**kwargs);runner.validate_prepared(b,packet)

    def test_request_changes_are_not_authority(self):
        for changes in ({"base_sha":"f"*40},{"repository":"untrusted/repo"},
                        {"work_branch":"pilot/work-task-issue-99999"},
                        {"allowed_test_file":"tests/test_development_forms.py"},
                        {"claim_branch":"pilot/work-claim-other"},{"execution_authorized":True},
                        {"scope_sha256":"invalid"}):
            with self.subTest(changes=changes):
                b,packet=self.packet();r=packet["request"];r["preparation"].update(changes)
                r["request_sha256"]=runner.sha(runner.wire({k:v for k,v in r.items() if k!="request_sha256"}))
                with self.assertRaises(ValueError):runner.validate_prepared(b|{"request_sha256":r["request_sha256"]},packet)


class JournalTests(unittest.TestCase):
    def test_real_signed_temporary_owner_journal_required(self):
        fixture=batch_tests.BatchTests("test_one_real_admission_then_two_ordered_turns_and_exact_ci")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.config.update(binary_sha256=helper.PIN,state=str(helper.STATE),
                              tasks=[{"issue":205,"archive":"/tmp/synthetic-a.zip"},
                                     {"issue":206,"archive":"/tmp/synthetic-b.zip"}])
        fixture.plan["config_sha256"]=batch.digest(fixture.config)
        parent=fixture.approve()
        row=fixture.rows()[0];state=json.loads(row["result"])
        self.enterContext(patch.object(runner,"RETIRED_REQUESTS",()))
        bind=runner.binding(parent,0,state["grant"]["approval_id"],state["grant"]["prepared"][0]["request_id"],"a"*64)
        import jotasks
        with patch.object(helper,"CFG",fixture.cfg),patch.object(helper,"DB",jotasks.DB), \
             patch.object(helper.os,"getuid",return_value=1000),patch.object(helper.os,"geteuid",return_value=1000):
            with self.assertRaisesRegex(ValueError,"NATIVE_PARENT_NOT_RUNNING"):helper.journal(bind)
            with jotasks.db() as conn:
                conn.execute("UPDATE jobs SET status='running',attempts=1,result=? WHERE id=?",
                             (batch.wire(state|{"phase":"dispatching"}).decode(),parent))
            cfg,task,prepared,archive,prior=helper.journal(bind)
            self.assertIsNone(prior)
            self.assertEqual(prepared["request_id"],bind["request_id"])
            self.assertEqual(task["record"]["issue_binding"]["issue"],205)
            self.assertEqual(archive,Path("/tmp/synthetic-a.zip"))
            with self.assertRaisesRegex(ValueError,"NATIVE_PARENT_BINDING"):
                helper.journal(bind|{"approval_id":"c"*32})
            with self.assertRaisesRegex(ValueError,"NATIVE_PARENT_PHASE"):
                helper.journal(bind|{"index":1})
            with jotasks.db() as conn:
                changed=state|{"phase":"dispatching","mac":"0"*64}
                conn.execute("UPDATE jobs SET result=? WHERE id=?",(batch.wire(changed).decode(),parent))
            with self.assertRaises(ValueError):helper.journal(bind)


    def test_signed_owner_journal_binds_exact_completed_predecessor(self):
        fixture=batch_tests.BatchTests("test_one_real_admission_then_two_ordered_turns_and_exact_ci")
        self.addCleanup(fixture.doCleanups);fixture.setUp();fixture.add_third_task()
        fixture.config.update(binary_sha256=helper.PIN,state=str(helper.STATE),
                              tasks=[{"issue":205,"archive":"/tmp/synthetic-a.zip"},
                                     {"issue":206,"archive":"/tmp/synthetic-b.zip"},
                                     {"issue":209,"archive":"/tmp/synthetic-c.zip"}])
        fixture.plan["config_sha256"]=batch.digest(fixture.config)
        parent=fixture.approve()
        for _ in range(2):fixture.tick();fixture.green();fixture.tick()
        state=fixture.state();self.assertEqual(state["index"],2)
        self.enterContext(patch.object(runner,"RETIRED_REQUESTS",()))
        grant=state["grant"]
        bind=runner.binding(parent,2,grant["approval_id"],grant["prepared"][2]["request_id"],"a"*64)
        import jotasks
        with patch.object(helper,"CFG",fixture.cfg),patch.object(helper,"DB",jotasks.DB), \
             patch.object(helper.os,"getuid",return_value=1000),patch.object(helper.os,"geteuid",return_value=1000):
            with jotasks.db() as conn:
                conn.execute("UPDATE jobs SET status='running',attempts=1,result=? WHERE id=?",
                    (batch.wire(state|{"phase":"dispatching"}).decode(),parent))
            cfg,task,prepared,archive,prior=helper.journal(bind)
            self.assertEqual(prior,runner.binding(parent,1,grant["approval_id"],
                grant["prepared"][1]["request_id"],state["receipts"][1]["request_sha256"]))
            altered=copy.deepcopy(state);altered["receipts"][0]["request_sha256"]="f"*64
            with jotasks.db() as conn:
                conn.execute("UPDATE jobs SET result=? WHERE id=?",
                    (batch.wire(altered|{"phase":"dispatching"}).decode(),parent))
            with self.assertRaisesRegex(ValueError,"NATIVE_PREDECESSOR_NOT_VERIFIED"):
                helper.journal(bind)

    def test_helper_checks_direct_official_work_parent(self):
        raw=b"synthetic capsule";p={"request_id":"a"*32,"expected_head_sha":"b"*40,"base_sha":"c"*40}
        r={"preparation":p,"request_sha256":"d"*64,"tree":"e"*40,
           "archive_sha256":runner.sha(raw),"task_sha256":"f"*64,
           "launcher_sha256":"0"*64,"baseline_tests":75}
        b={"request_sha256":r["request_sha256"]}
        task={k:r[k] for k in ("tree","archive_sha256","task_sha256","launcher_sha256","baseline_tests")}
        commit={"sha":p["expected_head_sha"],"commit":{"tree":{"sha":r["tree"]}},
                "parents":[{"sha":p["base_sha"]}]}
        with patch.object(helper,"journal",return_value=({},task,p,Path("/tmp/synthetic"),None)), \
             patch.object(helper.provider,"prepare",return_value=r), \
             patch.object(helper.capsule,"read_file",return_value=raw), \
             patch.object(helper.capsule.handoff,"_read",return_value=commit) as read:
            self.assertEqual(helper.prepare(b),(r,raw,None))
            read.return_value=commit|{"parents":[{"sha":"1"*40}]}
            with self.assertRaisesRegex(ValueError,"NATIVE_SOURCE_PIN"):helper.prepare(b)

    def test_running_helper_rechecks_persisted_permission_after_revocation(self):
        fixture=batch_tests.BatchTests("test_standing_permission_uses_existing_table_and_no_new_password")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.config.update(binary_sha256=helper.PIN,state=str(helper.STATE),
                              tasks=[{"issue":205,"archive":"/tmp/synthetic-a.zip"},
                                     {"issue":206,"archive":"/tmp/synthetic-b.zip"}])
        fixture.plan["config_sha256"]=batch.digest(fixture.config)
        fixture.activate_permission()
        parent=fixture.approve(password=None,permission_generation=1)
        state=fixture.state()
        self.enterContext(patch.object(runner,"RETIRED_REQUESTS",()))
        bind=runner.binding(parent,0,state["grant"]["approval_id"],
                state["grant"]["prepared"][0]["request_id"],"a"*64)
        import jotasks
        with patch.object(helper,"CFG",fixture.cfg),patch.object(helper,"DB",jotasks.DB), \
             patch.object(helper.os,"getuid",return_value=1000),patch.object(helper.os,"geteuid",return_value=1000):
            with jotasks.db() as conn:
                conn.execute("UPDATE jobs SET status='running',attempts=1,result=? WHERE id=?",
                    (batch.wire(state|{"phase":"dispatching"}).decode(),parent))
            helper.journal(bind)
            fixture.revoke_permission()
            with self.assertRaisesRegex(ValueError,"NATIVE_PERMISSION_REVOKED"):
                helper.journal(bind)


class CleanupTests(unittest.TestCase):
    def test_cleanup_refuses_active_unit_and_removes_only_own_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);outside=root/"unrelated";outside.mkdir();sentinel=outside/"keep";sentinel.write_text("keep")
            rid="a"*32;stage=root/("native-"+rid);stage.mkdir()
            (stage/"var").mkdir();(stage/"var/tmp").mkdir()
            (stage/"link").symlink_to(outside,target_is_directory=True)
            active=SimpleNamespace(stdout="ActiveState=active\nMainPID=123\nControlGroup=\n")
            inactive=SimpleNamespace(stdout="ActiveState=inactive\nMainPID=0\nControlGroup=\n")
            with patch.object(runner,"ROOT",root),patch.object(runner,"protected"), \
                 patch.object(runner.subprocess,"run",side_effect=[None,active]):
                with self.assertRaisesRegex(ValueError,"NATIVE_UNIT_STILL_ACTIVE"):runner.stop_stage(rid)
            self.assertTrue(stage.is_dir())
            with patch.object(runner,"ROOT",root),patch.object(runner,"protected"), \
                 patch.object(runner.subprocess,"run",side_effect=[None,inactive]):
                runner.stop_stage(rid)
            self.assertFalse(stage.exists())
            self.assertEqual(sentinel.read_text(),"keep")

if __name__=="__main__":unittest.main()
