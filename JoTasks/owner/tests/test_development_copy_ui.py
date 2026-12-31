"""Small HTML/CSP regressions for the authenticated manual Work handoff."""
import io
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import unittest
from unittest.mock import patch

import jocontrol_view
import jotasks


REQUEST_ID = "867c7727b497611c01cc430004a9587b"
PARENT = "ad7a226a1e86820ddbed12b1d05962b18e345cb4"
HANDOFF = {
    "id": 29, "title": "Anmeldung bei /development",
    "record": {"pr": 48, "parent": PARENT},
}
SNAPSHOT = {
    "source": "jotasks_sqlite_read_only", "counts": {},
    "jobs": [], "as_of": "synthetic",
}
PLANNER = {
    "schema": "jocontrol-preview-v1", "mode": "read_only_dry_run",
    "jobs": [], "unavailable": True,
}


def handler(path, authenticated):
    h = object.__new__(jotasks.Handler)
    h.path = path
    h.headers = {"Cookie": "jt_session=test"}
    h.authorized = lambda: authenticated
    h.session_token = lambda: "test"
    h.wfile = io.BytesIO()
    codes, headers, replies = [], [], []
    h.send_response = lambda code: codes.append(code)
    h.send_header = lambda key, value: headers.append((key, value))
    h.end_headers = lambda: None
    h.reply = lambda code, result, cookie=None: replies.append((code, result))
    return h, codes, headers, replies


class WorkCopyUiTests(unittest.TestCase):
    def test_handoff_is_escaped_and_copy_is_progressive(self):
        job = HANDOFF | {"title": "</textarea><script>alert(1)</script>"}
        page = jocontrol_view.render(
            SNAPSHOT, PLANNER, (), handoff=job, handoff_id=REQUEST_ID,
            csrf="testtoken").decode()
        self.assertIn('<textarea id="work-prompt" readonly rows="8">', page)
        self.assertIn("&lt;/textarea&gt;&lt;script&gt;", page)
        self.assertNotIn("</textarea><script>alert", page)
        self.assertIn('<button type="button" id="copy-work-prompt" hidden>', page)
        self.assertIn('id="copy-work-status" role="status" aria-live="polite"', page)
        self.assertEqual(page.count('<script src="/development.js" defer></script>'), 1)
        self.assertIn('name="csrf"', page)
        self.assertIn('action="/development/handoff/auto-check"', page)
        self.assertIn('GitHub-Überwachung: nicht aktiviert', page)
        self.assertIn('action="/development/handoff/check"', page)
        self.assertIn('name="head"', page)
        self.assertIn('name="run"', page)

    def test_normal_page_keeps_no_script_and_original_csp(self):
        page = jocontrol_view.render(SNAPSHOT, PLANNER, (), csrf="test").decode()
        self.assertNotIn("<script", page)
        h, codes, headers, _ = handler("/development", True)
        h.development_response(200, b"safe")
        self.assertEqual(codes, [200])
        csp = dict(headers)["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("script-src 'self'", csp)

    def test_only_handoff_has_its_external_script_allowed(self):
        h, codes, headers, _ = handler(
            "/development?handoff=" + REQUEST_ID, True)
        with patch("jocontrol_tasks.tasks_snapshot", return_value=SNAPSHOT), \
             patch("jocontrol_planner.planner_snapshot", return_value=PLANNER), \
             patch("agent_router.provider_status", return_value=()), \
             patch("jocontrol_forms.csrf_token", return_value="token"), \
             patch("jocontrol_tasks.open_read_only",
                   return_value=sqlite3.connect(":memory:")), \
             patch("jocontrol_handoff.load", return_value=HANDOFF):
            h.do_GET()
        self.assertEqual(codes, [200])
        self.assertIn('script-src \'self\'', dict(headers)["Content-Security-Policy"])
        self.assertIn('src="/development.js"', h.wfile.getvalue().decode())
        self.assertIn(("Cache-Control", "no-store"), headers)
        self.assertIn(("X-Frame-Options", "DENY"), headers)

    def test_unauthenticated_handoff_has_no_script(self):
        h, codes, headers, _ = handler(
            "/development?handoff=" + REQUEST_ID, False)
        h.do_GET()
        self.assertEqual(codes, [401])
        self.assertNotIn(b"<script", h.wfile.getvalue())
        self.assertNotIn("script-src 'self'", dict(headers)["Content-Security-Policy"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_copy_js_browser_api_and_fallbacks(self):
        result = subprocess.run(
            ["node", str(jotasks.ROOT / "tests/development_copy_ui_node.js")],
            capture_output=True, text=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("4/4 PASS", result.stdout)

    def test_script_is_same_origin_static_and_no_network(self):
        js = (jotasks.ROOT / "web/development.js").read_text()
        self.assertIn('navigator.clipboard.writeText(field.value)', js)
        self.assertIn('document.execCommand("copy")', js)
        self.assertNotIn("fetch(", js)
        self.assertNotIn("XMLHttpRequest", js)
        self.assertNotIn("localStorage", js)
        css = (jotasks.ROOT / "web/app.css").read_text()
        self.assertIn("textarea{display:block;width:100%;max-width:100%", css)
        self.assertIn(".handoff-copy", css)
        h, codes, headers, _ = handler("/development.js", False)
        h.do_GET()
        self.assertEqual(codes, [200])
        self.assertIn(("Content-Type", "text/javascript; charset=utf-8"), headers)
        self.assertIn(("Cache-Control", "no-store"), headers)
        self.assertIn(b"navigator.clipboard", h.wfile.getvalue())


if __name__ == "__main__":
    unittest.main()
