import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

import chatgpt_plan_catalog as cat
import chatgpt_plan_renewal as renew
from ops import chatgpt_plan_signin as login


class RenewalTests(unittest.TestCase):
    NOW = 2000000000

    def setup_store(self,path,remaining=60):
        saved=self.NOW-3600+remaining
        host=uuid.uuid4().urn
        old=dict(schema="jotasks-siwc-login-v1",issuer=login.ISSUER,
                 subject="fixture-sub",client_id="oaiapp_fixture",ext_agent_host_id=host,
                 token_type="Bearer",scopes=sorted(login.SCOPES),saved_at=saved,
                 expires_in=3600,earliest_refresh_at=saved+3240,access_token="old-access",
                 refresh_token="old-refresh",id_token="old-id")
        with login.local_store(path) as fd:
            login.write_once(fd,"host.json",{"host":host})
            login.write_once(fd,"registration.json",{"client_id":old["client_id"]})
            login.write_once(fd,"credentials.json",old)
        return old

    def reply(self):
        return dict(access_token="new-access",refresh_token="new-refresh",
                    token_type="Bearer",expires_in=3600,scope=" ".join(login.SCOPES),
                    earliest_refresh_at=self.NOW+3240)

    def verify(self,token,old):
        self.assertEqual(token,"new-access")
        return {"exp":self.NOW+3600}

    def call(self,path,exchange):
        return renew.renew_if_due(path,exchange=exchange,verify=self.verify,clock=lambda:self.NOW)

    def test_not_due_never_uses_network(self):
        with tempfile.TemporaryDirectory() as t, patch.object(login,"issuer_json") as http:
            p=Path(t)/"app"; self.setup_store(p,remaining=1200)
            self.assertEqual(self.call(p,http)["state"],"NOT_DUE")
            http.assert_not_called()
            self.assertFalse((p/renew.PENDING).exists())

    def test_replacement_preserves_identity_and_checks_scope(self):
        with tempfile.TemporaryDirectory() as t:
            old=self.setup_store(Path(t)/"app")
            new=renew.replacement(self.reply(),old,self.NOW,verify=self.verify)
            self.assertEqual(new["client_id"],old["client_id"])
            self.assertEqual(new["subject"],old["subject"])
            self.assertEqual(new["id_token"],old["id_token"])
            for changes in ({"scope":"openid"},{"refresh_token":"old-refresh"},
                            {"earliest_refresh_at":self.NOW-1},{"expires_in":True}):
                with self.assertRaises(ValueError):
                    renew.replacement(self.reply()|changes,old,self.NOW,verify=self.verify)

    def test_single_refresh_persists_rotation_before_next_call(self):
        try: import jwt,cryptography
        except ImportError:self.skipTest("OS identity libraries unavailable")
        with tempfile.TemporaryDirectory() as t, patch.object(login,"issuer_json") as http:
            p=Path(t)/"app"; self.setup_store(p)
            http.return_value=self.reply()
            self.assertEqual(self.call(p,http)["state"],"RENEWED")
            http.assert_called_once_with("POST","/api/accounts/oauth/token",{
                "grant_type":"refresh_token","client_id":"oaiapp_fixture",
                "refresh_token":"old-refresh","resource":login.RESOURCE})
            self.assertFalse((p/renew.PENDING).exists())
            with cat.existing_store(p) as fd:
                self.assertEqual(cat.read_record(fd,self.NOW)["refresh_token"],"new-refresh")
                self.assertEqual(cat.session(fd,self.NOW),"new-access")
            self.assertEqual(self.call(p,http)["state"],"NOT_DUE")
            self.assertEqual(http.call_count,1)

    def test_ambiguous_exchange_never_replayed(self):
        try: import jwt,cryptography
        except ImportError:self.skipTest("OS identity libraries unavailable")
        with tempfile.TemporaryDirectory() as t, patch.object(login,"issuer_json",side_effect=TimeoutError) as http:
            p=Path(t)/"app"; old=self.setup_store(p)
            self.assertEqual(self.call(p,http)["state"],"RENEWAL_RECONCILIATION_REQUIRED")
            self.assertTrue((p/renew.PENDING).exists())
            self.assertEqual(self.call(p,http)["state"],"RENEWAL_RECONCILIATION_REQUIRED")
            http.assert_called_once()
            with cat.existing_store(p) as fd:
                self.assertEqual(cat.read_record(fd,self.NOW),old)
                with self.assertRaises(ValueError):cat.session(fd,self.NOW)

    def test_exclusive_lock_refuses_concurrent_renewal(self):
        with tempfile.TemporaryDirectory() as t, patch.object(login,"issuer_json") as http:
            p=Path(t)/"app"; self.setup_store(p)
            with cat.existing_store(p):
                self.assertEqual(self.call(p,http)["state"],"SESSION_BUSY")
            http.assert_not_called()

    def test_missing_store_not_created(self):
        with tempfile.TemporaryDirectory() as t, patch.object(login,"issuer_json") as http:
            p=Path(t)/"app"
            self.assertEqual(self.call(p,http)["state"],"LOGIN_REQUIRED")
            self.assertFalse(p.exists());http.assert_not_called()
