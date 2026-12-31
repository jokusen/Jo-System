import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

import chatgpt_plan_catalog as cat
from ops import chatgpt_plan_signin as login
import agent_router


class CatalogTests(unittest.TestCase):
    def fixture(self, path, **changes):
        host = uuid.uuid4().urn
        with login.local_store(path) as fd:
            login.write_once(fd, "host.json", {"host": host})
            login.write_once(fd, "registration.json", {"client_id": "oaiapp_fixture"})
            login.write_once(fd, "credentials.json", {
                "schema": "jotasks-siwc-login-v1", "issuer": login.ISSUER,
                "client_id": "oaiapp_fixture", "ext_agent_host_id": host,
                "token_type": "Bearer", "scopes": sorted(login.SCOPES),
                "saved_at": int(time.time()) - 2, "expires_in": 3600,
                "access_token": "fixture-only"} | changes)

    def test_absence_does_not_create_directory_or_contact_provider(self):
        with tempfile.TemporaryDirectory() as t, patch.object(cat, "request_catalog") as call:
            p = Path(t)/"app"
            self.assertEqual(cat.observe(p)["state"], "LOGIN_REQUIRED")
            self.assertFalse(p.exists())
            call.assert_not_called()

    def test_valid_local_registration_calls_only_catalog(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)/"app"; self.fixture(p)
            with patch.object(cat, "request_catalog", return_value=cat.result("CATALOG_READ_PASS", ["model-a"])) as call:
                value = cat.observe(p)
                call.assert_called_once_with("fixture-only")
            self.assertEqual(value["models"], ["model-a"])
            self.assertFalse(value["dispatch_authorized"])
            self.assertFalse(value["credit_policy_verified"])
            self.assertEqual(next(x for x in agent_router.provider_status() if x["provider"]=="codex")["status"],
                             "UNAVAILABLE_NO_VERIFIED_ADAPTER")
            self.assertNotIn("fixture-only", json.dumps(value))

    def test_expired_or_invalid_binding_never_contacts_provider(self):
        cases = (({"saved_at":int(time.time())-7200}, "RENEWAL_REQUIRED"),
                 ({"client_id":"oaiapp_other"}, "CATALOG_UNVERIFIED"),
                 ({"scopes":["openid"]}, "CATALOG_UNVERIFIED"),
                 ({"access_token":"x\r\ny"}, "CATALOG_UNVERIFIED"))
        for changes, expected in cases:
            with self.subTest(changes=list(changes)), tempfile.TemporaryDirectory() as t:
                p=Path(t)/"app"; self.fixture(p, **changes)
                with patch.object(cat,"request_catalog") as call:
                    self.assertEqual(cat.observe(p)["state"],expected)
                    call.assert_not_called()

    def test_locked_or_untrusted_store_never_contacts_provider(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"app"; self.fixture(p)
            with patch.object(cat,"request_catalog") as call:
                with login.local_store(p):
                    self.assertEqual(cat.observe(p)["state"],"SESSION_BUSY")
                os.chmod(p/"credentials.json",0o644)
                self.assertEqual(cat.observe(p)["state"],"CATALOG_UNVERIFIED")
                call.assert_not_called()

    def test_model_projection_and_strict_response_bounds(self):
        self.assertEqual(cat.parse_catalog(json.dumps({"models":[
            {"visibility":"list","slug":"model-a","private":"ignore"},
            {"visibility":"hidden","slug":"hidden"},
            {"visibility":"list","slug":"model-b"}]}).encode()),["model-a","model-b"])
        for raw in (b"{}",b'{"models":[],"models":[]}',b'{"models":[{"visibility":"list","slug":"bad name"}]}',
                    b'{"models":[{"visibility":"list","slug":"x"},{"visibility":"list","slug":"x"}]}',
                    b"x"*(cat.MAX_BODY+1)):
            with self.assertRaises(ValueError):
                cat.parse_catalog(raw)

    def test_owner_cli_is_readonly_and_does_not_initialize_database(self):
        import contextlib
        import io
        import jotasks
        expected = cat.result("CATALOG_READ_PASS", ["model-a"])
        with patch("sys.argv", ["jotasks", "chatgpt-plan-models"]), \
                patch.object(cat, "observe", return_value=expected) as observe, \
                patch.object(jotasks, "init") as init, \
                patch.object(jotasks, "add_job") as add, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            jotasks.main()
        self.assertEqual(json.loads(out.getvalue()), expected)
        observe.assert_called_once_with()
        init.assert_not_called()
        add.assert_not_called()

    def test_fixed_get_and_no_retry_or_redirect(self):
        for status, expected in ((200,"CATALOG_READ_PASS"),(401,"RENEWAL_OR_REAUTH_REQUIRED"),
                                 (403,"ACCESS_NOT_GRANTED"),(429,"RATE_LIMITED"),
                                 (302,"CATALOG_UNAVAILABLE"),(503,"CATALOG_UNAVAILABLE")):
            with self.subTest(status=status), patch.object(cat.http.client,"HTTPSConnection") as factory:
                conn=factory.return_value
                response=conn.getresponse.return_value
                response.status=status
                response.read.return_value=b'{"models":[{"visibility":"list","slug":"model-a"}]}'
                value=cat.request_catalog("fixture-only")
                self.assertEqual(value["state"],expected)
                factory.assert_called_once_with("api.openai.com",timeout=5)
                conn.request.assert_called_once_with("GET","/v1/models",headers={
                    "Authorization":"Bearer fixture-only","Accept":"application/json","User-Agent":"JoTasks-SIWC/1"})
                conn.close.assert_called_once()
                if status!=200:response.read.assert_not_called()
                self.assertFalse(value["dispatch_authorized"])
