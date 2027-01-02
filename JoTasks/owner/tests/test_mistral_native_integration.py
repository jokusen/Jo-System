"""Native Vibe remains explicit and draft-only in the existing owner."""
import base64
import hashlib
import json
import unittest
from unittest.mock import patch

import antigravity_project as p
from ops.runner import isolation, native_systemd as n
import test_antigravity_project as f


class MistralNativeTests(unittest.TestCase):
    def test_request_and_profile_reuse_confined_owner(self):
        request=n.project_request("jodata","Mistral: "+f.GOAL,f.BASE,0,f.NONCE,
                                  ["jodata/count.py","tests/test_count.py"],provider="mistral")
        self.assertEqual(request["provider"],"mistral")
        self.assertFalse(request["execution_authorized"])
        self.assertEqual(request["provider_dispatch"],"NONE")
        plan=n.descriptor(n.build_request(f.NONCE,"native-generate"),isolation.common,provider="mistral")
        props=plan["properties"]
        self.assertEqual(props["PrivateNetwork"],"yes")
        self.assertEqual(props["IPAddressDeny"],"any")
        self.assertEqual(props["CapabilityBoundingSet"],"")
        self.assertEqual(props["BindPaths"],str(n.MISTRAL_STATE)+":/provider-state")
        self.assertIn(str(n.MISTRAL_RUNTIME)+":/payload/vibe-runtime",props["BindReadOnlyPaths"])
        self.assertNotIn(str(n.CODEX_AUTH),props["BindReadOnlyPaths"])
        self.assertNotIn(str(n.COPILOT_AUTH),props["BindReadOnlyPaths"])
        with self.assertRaises(ValueError):
            n.descriptor(n.build_request(f.NONCE,"native-probe"),isolation.common,provider="mistral")
        with self.assertRaises(ValueError):
            n.project_request("jodata","Mistral: "+f.GOAL,f.BASE,2,f.NONCE,[],provider="mistral")

    def test_only_new_explicit_grant_and_no_fallback(self):
        with patch.object(p,"provider_ready",return_value=True):
            provider,route=p.choose_provider(None,"Mistral: "+f.GOAL)
            self.assertEqual(provider,"mistral")
            self.assertEqual(route,{"version":6,"preferred":"mistral","reason":"manual"})
            self.assertEqual(p.choose_provider(None,"Copilot: "+f.GOAL)[1]["version"],5)
            self.assertEqual(p.choose_provider(None,f.GOAL)[1]["version"],4)
        g={"goal":"Mistral: "+f.GOAL,"provider":provider,"routing":route,
           "action":p.integration.DRAFT}
        self.assertTrue(p.valid_provider_grant(g))
        for bad in (g|{"routing":route|{"version":5}},g|{"action":p.integration.DATA_ACTION},
                    g|{"goal":f.GOAL},g|{"automatic_fallback":True}):
            self.assertFalse(p.valid_provider_grant(bad))
        with patch.object(p,"provider_ready",return_value=False):
            with self.assertRaisesRegex(ValueError,"PROJECT_SELECTED_PROVIDER_UNAVAILABLE"):
                p.choose_provider(None,"Mistral: "+f.GOAL)


class MistralOwnerRoundtrip(unittest.TestCase):
    setUp=f.ProjectTests.setUp
    admit=f.ProjectTests.admit
    tick=f.ProjectTests.tick
    row=f.ProjectTests.row

    def model(self,binding):
        state=p.load(self.row(),f.fixtures.KEY)
        request,expected=p.turn_request(self.row(),state)
        self.assertEqual(binding,expected)
        self.assertEqual(request["provider"],"mistral")
        self.calls.append(request)
        raw=json.dumps(f.PLAN if request["index"]==0 else f.EDIT).encode()
        return {"binding":binding,"stdout":base64.b64encode(raw).decode(),
                "returncode":0,"output_sha256":hashlib.sha256(raw).hexdigest(),"provider":"mistral"}

    def test_one_owner_two_bound_turns_one_draft_and_ci(self):
        self.admit("Mistral: "+f.GOAL)
        initial=p.load(self.row(),f.fixtures.KEY)["grant"]
        self.assertEqual(initial["provider"],"mistral")
        self.assertNotIn("automatic_fallback",initial)
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_edit_ready")
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["last_outcome"],"project_ci_pending")
        self.transport.ci_status="completed"
        self.assertTrue(self.tick())
        self.assertEqual(self.row()["status"],"done")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(len([x for x in self.transport.writes if x[0]=="pulls"]),1)
        self.assertEqual(p.load(self.row(),f.fixtures.KEY)["grant"],initial)
