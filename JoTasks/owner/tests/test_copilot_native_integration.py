"""Native Copilot uses the existing signed draft owner and root transport."""
import base64
import hashlib
import json
import unittest
from unittest.mock import patch

import antigravity_project as p
from ops.runner import isolation, native_systemd as n
import test_antigravity_project as f


class CopilotNativeTests(unittest.TestCase):
    def test_request_and_profile_are_explicit_and_tool_free(self):
        request=n.project_request("jodata","Copilot: "+f.GOAL,f.BASE,0,f.NONCE,
                                  ["jodata/count.py","tests/test_count.py"],provider="copilot")
        self.assertEqual(request["provider"],"copilot")
        self.assertFalse(request["execution_authorized"])
        self.assertEqual(request["provider_dispatch"],"NONE")
        self.assertNotEqual(request["request_sha256"],
            n.project_request("jodata","Copilot: "+f.GOAL,f.BASE,0,f.NONCE,
                              ["jodata/count.py","tests/test_count.py"],provider="gemini")["request_sha256"])
        plan=n.descriptor(n.build_request(f.NONCE,"native-generate"),isolation.common,provider="copilot")
        props=plan["properties"]
        self.assertEqual(props["PrivateNetwork"],"yes")
        self.assertEqual(props["IPAddressDeny"],"any")
        self.assertEqual(props["CapabilityBoundingSet"],"")
        self.assertNotIn("BindPaths",props)
        self.assertIn(str(n.COPILOT)+":/payload/copilot",props["BindReadOnlyPaths"])
        self.assertIn(str(n.COPILOT_AUTH)+":/payload/copilot-auth.json",props["BindReadOnlyPaths"])
        self.assertNotIn(str(n.CODEX_AUTH),props["BindReadOnlyPaths"])
        with self.assertRaises(ValueError):
            n.descriptor(n.build_request(f.NONCE,"native-probe"),isolation.common,provider="copilot")
        with self.assertRaises(ValueError):
            n.project_request("jodata","Copilot: "+f.GOAL,f.BASE,2,f.NONCE,[],provider="copilot")

    def test_only_new_explicit_draft_grant_can_use_copilot(self):
        with patch.object(p,"provider_ready",return_value=True):
            provider,route=p.choose_provider(None,"Copilot: "+f.GOAL)
            self.assertEqual(provider,"copilot")
            self.assertEqual(route,{"version":5,"preferred":"copilot","reason":"manual"})
            self.assertEqual(p.choose_provider(None,f.GOAL)[1]["version"],4)
            self.assertEqual(p.choose_provider(None,"Codex: "+f.GOAL)[1]["version"],4)
        g={"goal":"Copilot: "+f.GOAL,"provider":provider,"routing":route,
           "action":p.integration.DRAFT}
        self.assertTrue(p.valid_provider_grant(g))
        for bad in (g|{"routing":route|{"version":4}},g|{"action":p.integration.DATA_ACTION},
                    g|{"goal":f.GOAL},g|{"automatic_fallback":True}):
            self.assertFalse(p.valid_provider_grant(bad))
        old={"goal":f.GOAL,"provider":"copilot","routing":{"version":1,"preferred":"gemini","reason":"local-unavailable"}}
        self.assertFalse(p.valid_provider_grant(old))
        with patch.object(p,"provider_ready",return_value=False):
            with self.assertRaisesRegex(ValueError,"PROJECT_SELECTED_PROVIDER_UNAVAILABLE"):
                p.choose_provider(None,"Copilot: "+f.GOAL)

    def test_result_must_match_provider_and_owner_binding(self):
        raw=json.dumps(f.PLAN).encode()
        record={"binding":{"synthetic":1},"provider":"copilot","stdout":base64.b64encode(raw).decode(),
                "output_sha256":hashlib.sha256(raw).hexdigest(),"returncode":0}
        self.assertEqual(p.response(record,record["binding"],provider="copilot"),f.PLAN)
        for bad in (record|{"provider":"codex"},record|{"binding":{"synthetic":2}}):
            with self.assertRaises(ValueError):
                p.response(bad,record["binding"],provider="copilot")


class CopilotOwnerRoundtrip(unittest.TestCase):
    setUp=f.ProjectTests.setUp
    admit=f.ProjectTests.admit
    tick=f.ProjectTests.tick
    row=f.ProjectTests.row

    def model(self,binding):
        state=p.load(self.row(),f.fixtures.KEY)
        request,expected=p.turn_request(self.row(),state)
        self.assertEqual(binding,expected)
        self.assertEqual(request['provider'],'copilot')
        self.calls.append(request)
        raw=json.dumps(f.PLAN if request['index']==0 else f.EDIT).encode()
        return {'binding':binding,'stdout':base64.b64encode(raw).decode(),
                'returncode':0,'output_sha256':hashlib.sha256(raw).hexdigest(),'provider':'copilot'}

    def test_one_owner_two_bound_turns_one_draft_and_ci(self):
        self.admit("Copilot: "+f.GOAL)
        initial=p.load(self.row(),f.fixtures.KEY)['grant']
        self.assertEqual(initial['provider'],'copilot')
        self.assertNotIn('automatic_fallback',initial)
        self.assertTrue(self.tick())
        self.assertEqual(self.row()['last_outcome'],'project_edit_ready')
        self.assertTrue(self.tick())
        self.assertEqual(self.row()['last_outcome'],'project_ci_pending')
        self.transport.ci_status='completed'
        self.assertTrue(self.tick())
        self.assertEqual(self.row()['status'],'done')
        self.assertEqual(len(self.calls),2)
        self.assertEqual(len([x for x in self.transport.writes if x[0]=='pulls']),1)
        self.assertEqual(p.load(self.row(),f.fixtures.KEY)['grant'],initial)
