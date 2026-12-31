"""Offline initial registration tests. No real credentials or model calls."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.parse
import uuid

from ops import chatgpt_plan_signin as siwc


class SignInTests(unittest.TestCase):
    def attempt(self, client="dynamic_agent_client"):
        return siwc.Attempt(uuid.uuid4().urn, 54321, client)

    def callback(self, a, **changes):
        return "/auth/callback?" + urllib.parse.urlencode(
            dict(state=a.state, code="synthetic", client_id="oaiapp_fixture") | changes)

    def test_registration_parameters_and_pkce(self):
        a = self.attempt()
        u = urllib.parse.urlsplit(a.url())
        p = urllib.parse.parse_qs(u.query)
        self.assertEqual((u.scheme, u.netloc, u.path), ("https", "auth.openai.com", "/api/accounts/authorize"))
        self.assertEqual(p["client_id"], ["dynamic_agent_client"])
        self.assertEqual(p["agent_name_hint"], ["JoTasks"])
        self.assertEqual(p["ext_agent_host_id"], [a.host])
        self.assertEqual(p["resource"], [siwc.RESOURCE])
        self.assertEqual(set(p["scope"][0].split()), siwc.SCOPES)
        self.assertEqual(p["redirect_uri"], [a.redirect])
        self.assertEqual(p["code_challenge"], [siwc.b64(hashlib.sha256(a.verifier.encode()).digest())])
        self.assertNotIn(a.verifier, a.url())
        self.assertNotEqual(a.state, self.attempt().state)
        form = a.callback(self.callback(a), "127.0.0.1:54321")
        self.assertEqual(form["client_id"], "oaiapp_fixture")
        self.assertEqual(form["redirect_uri"], a.redirect)
        self.assertEqual(form["code_verifier"], a.verifier)
        self.assertNotIn("client_secret", form)
        with self.assertRaises(ValueError):
            a.callback(self.callback(a), "127.0.0.1:54321")

    def test_callback_rejects_bad_state_host_path_duplicate_and_expiry(self):
        for change in ("state", "host", "path", "duplicate", "expiry", "missing_client"):
            with self.subTest(change=change):
                a = self.attempt()
                path, host = self.callback(a), "127.0.0.1:54321"
                if change == "state": path = self.callback(a, state="wrong")
                if change == "host": host = "example.invalid"
                if change == "path": path = path.replace("/auth/callback", "/other")
                if change == "duplicate": path += "&state=duplicate"
                if change == "expiry": a.expires = time.monotonic() - 1
                if change == "missing_client": path = "/auth/callback?" + urllib.parse.urlencode(dict(state=a.state, code="synthetic"))
                with self.assertRaises(ValueError):
                    a.callback(path, host)

    def test_denial_consumes_state_without_code(self):
        a = self.attempt()
        self.assertIsNone(a.callback(self.callback(a, error="access_denied"), "127.0.0.1:54321"))
        with self.assertRaises(ValueError):
            a.callback(self.callback(a), "127.0.0.1:54321")

    def test_returning_client_cannot_be_substituted(self):
        a = self.attempt("oaiapp_selected")
        self.assertNotIn("agent_name_hint", a.url())
        with self.assertRaises(ValueError):
            a.callback(self.callback(a), "127.0.0.1:54321")
        a = self.attempt("oaiapp_selected")
        path = "/auth/callback?" + urllib.parse.urlencode(dict(state=a.state, code="synthetic"))
        self.assertEqual(a.callback(path, "127.0.0.1:54321")["client_id"], a.client)

    def test_requires_granted_scopes_before_identity_record(self):
        a = self.attempt()
        data = dict(id_token="fixture-id", access_token="fixture-access",
                    refresh_token="fixture-refresh", expires_in=3600,
                    token_type="Bearer", scope=" ".join(siwc.SCOPES))
        def verified(token, client, nonce, access):
            self.assertEqual((token,client,nonce,access), ("fixture-id","oaiapp_fixture",a.nonce,"fixture-access"))
            return {"sub":"fixture-sub"}
        record = siwc.validated_record(data,"oaiapp_fixture",a,verifier=verified)
        self.assertEqual(record["subject"],"fixture-sub")
        self.assertEqual(record["ext_agent_host_id"], a.host)
        for changes in ({"scope":"openid"}, {"refresh_token":""}, {"expires_in":True}, {"token_type":"Basic"}):
            with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                siwc.validated_record(data | changes,"oaiapp_fixture",a,verifier=verified)

    def test_private_atomic_nonoverwrite_storage(self):
        with tempfile.TemporaryDirectory() as root:
            with siwc.local_store(Path(root)/"app") as fd:
                siwc.write_once(fd,"registration.json",{"client_id":"oaiapp_fixture"})
                with self.assertRaises(FileExistsError):
                    siwc.write_once(fd,"registration.json",{"client_id":"other"})
                self.assertEqual(siwc.read_private(fd,"registration.json"),{"client_id":"oaiapp_fixture"})
                os.symlink("registration.json","link",dir_fd=fd)
                with self.assertRaises(OSError):
                    siwc.read_private(fd,"link")
                os.chmod("registration.json",0o644,dir_fd=fd)
                with self.assertRaises(ValueError):
                    siwc.read_private(fd,"registration.json")

    def test_refuses_untrusted_store_parent(self):
        with tempfile.TemporaryDirectory() as root:
            os.chmod(root,0o755)
            with self.assertRaises(ValueError), siwc.local_store(Path(root)/"app"):
                self.fail("unsafe store opened")

    def test_no_default_network_or_inference(self):
        with patch("sys.argv",["pilot"]), patch.object(siwc,"issuer_json") as http, patch.object(siwc,"listen_and_sign_in") as login:
            self.assertEqual(siwc.main(),2)
            http.assert_not_called(); login.assert_not_called()

    def test_no_redirect_or_unrecognized_endpoint(self):
        with patch.object(siwc.http.client,"HTTPSConnection") as conn:
            with self.assertRaises(ValueError):
                siwc.issuer_json("GET","/v1/responses")
            conn.assert_not_called()
            res=conn.return_value.getresponse.return_value
            res.status=302
            with self.assertRaises(ValueError):
                siwc.issuer_json("POST","/api/accounts/oauth/token",{"code":"synthetic"})
            conn.assert_called_once_with("auth.openai.com",timeout=10)
            res.read.assert_not_called()

    def test_actual_loopback_callback_stores_only_verified_record(self):
        import http.client
        import socket
        import threading
        # The isolated CI namespace may intentionally have no loopback access.
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
        except OSError:
            self.skipTest("loopback unavailable in isolated environment")
        a_class = siwc.Attempt
        for denied in (False,True):
            with self.subTest(denied=denied), tempfile.TemporaryDirectory() as root:
                callbacks=[]
                threads=[]
                def browser(url):
                    p=urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                    redirect=urllib.parse.urlsplit(p["redirect_uri"][0])
                    q=dict(state=p["state"][0],code="synthetic",client_id="oaiapp_fixture")
                    if denied:q["error"]="access_denied"
                    def send():
                        conn=http.client.HTTPConnection("127.0.0.1",redirect.port,timeout=2)
                        try:
                            conn.request("GET",redirect.path+"?"+urllib.parse.urlencode(q))
                            res=conn.getresponse();callbacks.append((res.status,res.read()))
                        finally:conn.close()
                    t=threading.Thread(target=send);t.start();threads.append(t)
                    return True
                def attempt(*args):
                    a=a_class(*args);a.expires=time.monotonic()+4;return a
                record=dict(schema="fixture",access_token="synthetic-only")
                with siwc.local_store(Path(root)/"app") as fd, \
                     patch.object(siwc,"Attempt",side_effect=attempt), \
                     patch.object(siwc.webbrowser,"open",side_effect=browser), \
                     patch.object(siwc,"issuer_json",return_value={"fixture":True}) as exchange, \
                     patch.object(siwc,"validated_record",return_value=record) as verify:
                    if denied:
                        with self.assertRaises(ValueError):
                            siwc.listen_and_sign_in(fd,uuid.uuid4().urn,"dynamic_agent_client")
                        exchange.assert_not_called();verify.assert_not_called()
                        self.assertEqual(os.listdir(fd),[])
                    else:
                        siwc.listen_and_sign_in(fd,uuid.uuid4().urn,"dynamic_agent_client")
                        exchange.assert_called_once();verify.assert_called_once()
                        self.assertEqual(siwc.read_private(fd,"registration.json"),{"client_id":"oaiapp_fixture"})
                        self.assertEqual(siwc.read_private(fd,"credentials.json"),record)
                    for t in threads:t.join(timeout=3)
                self.assertEqual(callbacks,[(200,b"Return to the JoTasks terminal for the result.")])

    def test_signed_identity_with_wrong_nonce_audience_issuer_expiry_and_hash(self):
        try:
            import jwt
            from cryptography.hazmat.primitives.asymmetric import rsa
        except ImportError:
            self.skipTest("OS PyJWT and cryptography not present in isolated CI image")
        a = self.attempt()
        key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
        pub = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        pub.update(kid="fixture",alg="RS256",use="sig")
        now = int(time.time())
        claims = dict(iss=siwc.ISSUER,aud="oaiapp_fixture",sub="fixture-sub",
                      exp=now+120,iat=now,nonce=a.nonce,
                      at_hash=siwc.b64(hashlib.sha256(b"fixture-access").digest()[:16]))
        def fetch(method,path):
            if path.endswith("openid-configuration"):
                return dict(issuer=siwc.ISSUER,jwks_uri=siwc.ISSUER+"/.well-known/jwks.json",
                            id_token_signing_alg_values_supported=["RS256"])
            return {"keys":[pub]}
        def token(payload, signer=key):
            return jwt.encode(payload,signer,algorithm="RS256",headers={"kid":"fixture"})
        self.assertEqual(siwc.validate_id(token(claims),"oaiapp_fixture",a.nonce,"fixture-access",fetch=fetch)["sub"],"fixture-sub")
        for change in ({"nonce":"wrong"},{"aud":"oaiapp_wrong"},{"iss":"https://example.invalid"},
                       {"exp":now-60},{"at_hash":"wrong"}):
            with self.subTest(change=list(change)), self.assertRaises((ValueError,jwt.PyJWTError)):
                siwc.validate_id(token(claims | change),"oaiapp_fixture",a.nonce,"fixture-access",fetch=fetch)
        wrong = rsa.generate_private_key(public_exponent=65537,key_size=2048)
        with self.assertRaises(jwt.PyJWTError):
            siwc.validate_id(token(claims,wrong),"oaiapp_fixture",a.nonce,"fixture-access",fetch=fetch)
