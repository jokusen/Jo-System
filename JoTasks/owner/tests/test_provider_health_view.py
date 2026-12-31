"""Status observation must never become provider execution authority."""
import json
import unittest
from unittest.mock import Mock, patch

import agent_router
import jocontrol_provider_health as health
import jocontrol_view
from test_development_owner_api import handler
from test_development_readonly_page import SAMPLE, PLANNER, PROVIDERS, mock_handler


class ProviderHealthTests(unittest.TestCase):
    def test_projection_is_minimal_and_fresh(self):
        raw = {"private": "do not forward", "codex_remote": {
            "state": "connected", "checked": 100, "version": "0.175.0",
            "paired": True, "environmentId": "private"}}
        self.assertEqual(health.project_status(raw, now=101),
                         {"state": "connected", "checked": 100, "version": "0.175.0"})
        for now in (99, 146):
            self.assertEqual(health.project_status(raw, now=now), health.unknown())
        for row in (None, [], {"state": [], "checked": 100},
                    {"state": "connected", "checked": True},
                    {"state": "connected", "checked": 100.0}):
            self.assertEqual(health.project_status({"codex_remote": row}, now=101), health.unknown())

    def test_bad_version_is_omitted(self):
        self.assertEqual(health.project_status({"codex_remote": {
            "state": "connected", "checked": 100, "version": "<script>"}}, now=101),
            {"state": "connected", "checked": 100})

    def test_fixed_get_and_no_raw_payload(self):
        with patch.object(health.http.client, "HTTPConnection") as factory, patch.object(health.time, "time", return_value=101):
            conn = factory.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read1.side_effect = [json.dumps({"codex_remote": {"state":"connected","checked":100}, "private":"secret"}).encode(), b""]
            self.assertEqual(health.read_status(), {"state":"connected","checked":100})
            factory.assert_called_once_with("127.0.0.1",8877,timeout=2)
            conn.request.assert_called_once_with("GET","/api/status",headers={"Accept":"application/json"})
            conn.close.assert_called_once()

    def test_failure_redirect_malformed_oversized_are_unknown(self):
        for status, chunks in ((302, []), (200, [b"bad", b""]),
                               (200, [b"x" * (health.MAX_RESPONSE + 1)])):
            with self.subTest(status=status), patch.object(health.http.client,"HTTPConnection") as factory:
                conn=factory.return_value
                response=conn.getresponse.return_value
                response.status=status
                response.read1.side_effect=chunks
                self.assertEqual(health.read_status(),health.unknown())
                conn.close.assert_called_once()
        with patch.object(health.http.client,"HTTPConnection") as factory:
            factory.return_value.request.side_effect=OSError("private")
            self.assertEqual(health.read_status(),health.unknown())

    def test_connected_display_does_not_change_provider_capability(self):
        page=jocontrol_view.render(SAMPLE,PLANNER,PROVIDERS,native_connection={"state":"connected","checked":100}).decode()
        self.assertIn("Native Verbindung",page)
        self.assertIn("Verbunden",page)
        self.assertIn("keine Freigabe für automatische KI-Aufträge",page)
        self.assertIn("Nicht angebunden",page)
        self.assertEqual(next(p for p in agent_router.provider_status() if p["provider"]=="codex")["status"],
                         "UNAVAILABLE_NO_VERIFIED_ADAPTER")
        self.assertIn("Nicht bestätigt",jocontrol_view.render(SAMPLE,PLANNER,PROVIDERS,native_connection={"state":[]}).decode())

    def test_authentication_and_separate_api_observation(self):
        for authorized in (False,True):
            h,out=handler("/api/development/providers",authorized=authorized)
            with patch.object(health,"read_status",return_value={"state":"connected","checked":100}) as read:
                h.do_GET()
            self.assertEqual(out[0][0],200 if authorized else 401)
            if authorized:
                read.assert_called_once_with()
                self.assertEqual(out[0][1]["native_connection"]["state"],"connected")
                self.assertEqual(next(p for p in out[0][1]["providers"] if p["provider"]=="codex")["status"],
                                 "UNAVAILABLE_NO_VERIFIED_ADAPTER")
            else:
                read.assert_not_called()

    def test_unauthenticated_page_does_not_read_health(self):
        h,codes,_,_=mock_handler(authenticated=False)
        with patch.object(health,"read_status") as read:
            h.do_GET()
        self.assertEqual(codes,[401])
        read.assert_not_called()
