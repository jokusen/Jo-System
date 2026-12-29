"""Existing PKCE/player control contract, synthetic account and network only."""
import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs, urlencode

try:
    from JoLight import spotify
except ImportError:
    spotify=None


class SpotifyPersonalTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(spotify,"Spotify PKCE client absent")
        self.client=spotify.SpotifyClient(".",clock=lambda:1000)
        self.client.save_client_id("abc123")

    def tokens(self):
        self.client._store_token_response({"access_token":"TOKEN","refresh_token":"REFRESH",
                                           "expires_in":3600,"scope":"user-read-playback-state user-modify-playback-state"})

    def test_explicit_pkce_and_single_use_callback(self):
        url=self.client.prepare_login()
        q=parse_qs(urlsplit(url).query)
        self.assertEqual(q["redirect_uri"],["http://127.0.0.1:43821/callback"])
        self.assertEqual(q["code_challenge_method"],["S256"])
        state=q["state"][0]
        self.assertNotIn("streaming",q["scope"][0].split())
        with patch.object(spotify,"_json_request",return_value={"access_token":"TOKEN","refresh_token":"REFRESH","expires_in":3600}) as req:
            self.assertRaises(spotify.SpotifyError,self.client.complete_callback,"code=x&state=wrong")
            req.assert_not_called()
            self.client.complete_callback(urlencode({"code":"one-code","state":state}))
            data=parse_qs(req.call_args.args[3].decode())
            verifier=data["code_verifier"][0]
            self.assertEqual(q["code_challenge"][0],base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="))
            self.assertEqual(self.client.get_access_token(),"TOKEN")
            self.assertRaises(spotify.SpotifyError,self.client.complete_callback,urlencode({"code":"one-code","state":state}))
            self.assertEqual(req.call_count,1)

    def test_duplicate_or_error_callback_does_not_exchange(self):
        q=parse_qs(urlsplit(self.client.prepare_login()).query)
        state=q["state"][0]
        with patch.object(spotify,"_json_request") as req:
            self.assertRaises(spotify.SpotifyError,self.client.complete_callback,f"state={state}&code=x&code=y")
            self.assertRaises(spotify.SpotifyError,self.client.complete_callback,f"state={state}&error=denied")
            self.assertRaises(spotify.SpotifyError,self.client.complete_callback,f"state={state}&code=x")
            req.assert_not_called()

    def test_real_loopback_callback_requires_host_and_never_serves_token(self):
        import socket
        from http.client import HTTPConnection
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        self.client.settings["redirect_uri"]=f"http://127.0.0.1:{port}/callback"
        with patch.object(spotify.webbrowser,"open",return_value=True),patch.object(spotify,"_json_request",return_value={"access_token":"TOKEN","refresh_token":"REFRESH","expires_in":3600}) as req:
            url=self.client.begin_login()
            state=parse_qs(urlsplit(url).query)["state"][0]
            def get(path,host=None):
                conn=HTTPConnection("127.0.0.1",port,timeout=2)
                try:
                    conn.request("GET",path,headers={"Host":host} if host else {})
                    response=conn.getresponse();return response.status,response.read()
                finally:conn.close()
            try:
                code_path="/callback?"+urlencode({"state":state,"code":"secret-code"})
                self.assertEqual(get("/token")[0],404)
                self.assertEqual(get(code_path,"evil.example")[0],404)
                req.assert_not_called()
                http,body=get(code_path)
                self.assertEqual(http,200)
                self.assertNotIn(b"TOKEN",body)
                self.assertNotIn(b"secret-code",body)
                self.assertEqual(req.call_count,1)
                self.assertEqual(self.client.get_access_token(),"TOKEN")
            finally:self.client.stop()

    def test_direct_https_rejects_redirect_without_second_request(self):
        from unittest.mock import MagicMock
        conn=MagicMock()
        response=conn.getresponse.return_value.__enter__.return_value
        response.status=302
        with patch.object(spotify,"HTTPSConnection",return_value=conn) as factory:
            self.assertRaises(spotify.SpotifyError,spotify._json_request,spotify.SPOTIFY_API+"/me/player")
            factory.assert_called_once_with("api.spotify.com",443,timeout=12)
            conn.request.assert_called_once()
            conn.close.assert_called_once()

    def test_invalid_redirect_refused_before_server(self):
        for uri in ("http://0.0.0.0:43821/callback","http://localhost:43821/callback",
                    "http://127.0.0.1:43821/callback?x=1","https://evil.example/callback"):
            self.client.settings["redirect_uri"]=uri
            with patch.object(spotify,"ThreadingHTTPServer") as srv:
                self.assertRaises((ValueError,spotify.SpotifyError),self.client.begin_login)
                srv.assert_not_called()

    def test_changing_client_invalidates_tokens_and_pending_callback(self):
        self.tokens()
        url=self.client.prepare_login()
        state=parse_qs(urlsplit(url).query)["state"][0]
        self.client.save_client_id("other456")
        self.assertIsNone(self.client.get_access_token())
        with patch.object(spotify,"_json_request") as req:
            self.assertRaises(spotify.SpotifyError,self.client.complete_callback,f"state={state}&code=z")
            req.assert_not_called()

    def test_original_playback_metadata_and_transfer_control(self):
        self.tokens()
        sample={"is_playing":True,"progress_ms":1234,"item":{"id":"song","name":"Example","duration_ms":5000}}
        with patch.object(spotify,"_json_request",return_value=sample) as req:
            self.assertEqual(self.client.playback_state()["item"]["name"],"Example")
            self.assertIn("/me/player",req.call_args.args[0])
            self.assertEqual(req.call_args.args[2]["Authorization"],"Bearer TOKEN")
            self.client.transfer("DEVICE",play=True)
            self.assertEqual(req.call_args.args[1],"PUT")
            self.assertEqual(req.call_args.args[3],{"device_ids":["DEVICE"],"play":True})

    def test_read_only_scope_refuses_player_mutation(self):
        self.tokens()
        self.client.settings["scopes"]=["user-read-playback-state"]
        with patch.object(spotify,"_json_request") as req:
            self.assertRaises((ValueError,spotify.SpotifyError),self.client.play)
            req.assert_not_called()

    def test_failed_config_write_keeps_previous_token_and_id(self):
        self.tokens()
        with patch.object(self.client._files,"write",side_effect=spotify.SpotifyError("failed")):
            self.assertRaises(spotify.SpotifyError,self.client.save_client_id,"other123")
        self.assertEqual(self.client.client_id,"abc123")
        self.assertEqual(self.client.get_access_token(),"TOKEN")

    def test_private_root_replacement_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"private";root.mkdir(mode=0o700)
            c=spotify.SpotifyClient(".",private_root=root)
            root.rename(Path(td)/"old");root.mkdir(mode=0o700)
            self.assertRaises(spotify.SpotifyError,c.save_client_id,"abc123")
            self.assertEqual(list(root.iterdir()),[])

    def test_client_switch_cannot_overtake_inflight_player_action(self):
        self.tokens()
        entered=threading.Event();proceed=threading.Event();switched=threading.Event()
        def request(*args):
            entered.set();proceed.wait(2)
            return None
        def switch():
            self.client.save_client_id("newclient")
            switched.set()
        with patch.object(spotify,"_json_request",side_effect=request):
            action=threading.Thread(target=self.client.pause)
            change=threading.Thread(target=switch)
            try:
                action.start()
                self.assertTrue(entered.wait(1))
                change.start()
                self.assertFalse(switched.wait(.05))
            finally:
                proceed.set();action.join(2)
                if change.ident:change.join(2)
        self.assertTrue(switched.is_set())
        self.assertIsNone(self.client.get_access_token())

    def test_api_does_not_allow_arbitrary_routes_or_unapproved_audio(self):
        self.tokens()
        with patch.object(spotify,"_json_request") as req:
            for path,method in (("/me","GET"),("/me/player?x=1","GET"),("/audio-features/song","GET"),
                                ("https://evil.example","GET"),("/me/player/play","GET"),("/me/player","DELETE")):
                self.assertRaises((ValueError,spotify.SpotifyError),self.client.api,path,method)
            self.assertRaises(spotify.SpotifyError,self.client.start_web_player)
            req.assert_not_called()

    def test_refresh_rotating_or_retained_token_and_no_duplicate_refresh(self):
        self.tokens()
        self.client.tokens["expires_at"]=0
        with patch.object(spotify,"_json_request",return_value={"access_token":"NEW","expires_in":3600}) as req:
            self.assertEqual(self.client.get_access_token(),"NEW")
            self.assertEqual(self.client.get_access_token(),"NEW")
            self.assertEqual(self.client.tokens["refresh_token"],"REFRESH")
            self.assertEqual(req.call_count,1)

    def test_token_not_saved_in_project_and_secure_private_root(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"private";root.mkdir(mode=0o700)
            base=Path(td)/"repo";base.mkdir()
            c=spotify.SpotifyClient(str(base),private_root=root,clock=lambda:1000)
            c.save_client_id("abc123")
            c._store_token_response({"access_token":"TOKEN","refresh_token":"REFRESH","expires_in":3600})
            self.assertEqual(list(base.iterdir()),[])
            token=root/"spotify_tokens.json"
            self.assertEqual(token.stat().st_mode & 0o777,0o600)
            c2=spotify.SpotifyClient(str(base),private_root=root,clock=lambda:1000)
            self.assertEqual(c2.get_access_token(),"TOKEN")
            token.chmod(0o644)
            with self.assertRaises(spotify.SpotifyError):
                spotify.SpotifyClient(str(base),private_root=root,clock=lambda:1000)

    def test_symlink_token_file_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"private";root.mkdir(mode=0o700)
            other=Path(td)/"other";other.write_text("{}")
            (root/"spotify_tokens.json").symlink_to(other)
            self.assertRaises(spotify.SpotifyError,spotify.SpotifyClient,".",private_root=root)

    def test_no_network_during_construction_or_local_status(self):
        with patch.object(spotify,"_json_request") as req:
            c=spotify.SpotifyClient(".")
            self.assertFalse(c.is_connected())
            c.save_client_id("example")
            self.assertTrue(c.is_configured())
            self.assertFalse(c.is_connected())
            req.assert_not_called()

if __name__=="__main__":
    unittest.main()
