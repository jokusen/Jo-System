"""Existing JoControl ingress against a temporary owner, never live services."""
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest

try:
    from JoTasks import control, agent_router, jocontrol_forms
except ImportError:
    control = agent_router = jocontrol_forms = None

ID = "a"*32
REQUEST = {"action":"queue","kind":"system","title":"Status","priority":50,
           "repeat_seconds":0,"request_id":ID}


class Owner:
    """Synthetic stand-in for the existing sole owner; no database or provider."""
    def __init__(self):
        self.rows = {}
        self.submissions = 0

    def lookup(self, source_ref):
        return self.rows.get(source_ref)

    def submit(self, kind, title, priority, repeat_seconds, *, origin, source_ref):
        self.submissions += 1
        self.rows[source_ref] = dict(id=self.submissions,kind=kind,title=title,priority=priority,
                                     repeat_seconds=repeat_seconds,origin=origin,source_ref=source_ref)
        return self.submissions

    def receive(self, kind, title, priority, repeat_seconds, *, origin, source_ref):
        return agent_router.dispatch_private(kind,title,priority,repeat_seconds,origin=origin,
                                             source_ref=source_ref,submit=self.submit,lookup=self.lookup)


class QueueContractTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(control,"public queue modules missing")
        self.owner = Owner()

    def test_queue_validate_and_callback(self):
        self.assertEqual(control.enqueue(REQUEST,self.owner.receive),1)
        self.assertEqual(control.enqueue(REQUEST,self.owner.receive),1)
        self.assertEqual(self.owner.submissions,1)

    def test_queue_rejects_untrusted_action_and_bad_title(self):
        for bad in (dict(REQUEST, action="exec"),dict(REQUEST,kind="git"),
                    dict(REQUEST,title="bad\x00title"),dict(REQUEST,priority=True),
                    dict(REQUEST,repeat_seconds=3600),dict(REQUEST,request_id="bad"),
                    dict(REQUEST,kind="safe_service_health_v1",repeat_seconds=86400),
                    dict(REQUEST,kind=control.SOFTWARE_KIND,title="custom")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                control.enqueue(bad,self.owner.receive)
        self.assertEqual(self.owner.submissions,0)

    def test_unicode_title_fits_exact_same_wire_contract(self):
        message=dict(REQUEST,title="🎵"*80)
        control.validate_queue(message)
        encoded=control.encode_queue_message(message)
        self.assertLessEqual(len(encoded),control.MAX_WIRE)
        self.assertEqual(control.decode(encoded),message)
        with self.assertRaises(ValueError):
            control.validate_queue(dict(REQUEST,title="\ud800"))

    def test_queue_no_implicit_owner(self):
        with self.assertRaises(ValueError):
            control.enqueue(REQUEST)
        self.assertEqual(self.owner.submissions,0)

    def test_replay_conflict(self):
        control.enqueue(REQUEST,self.owner.receive)
        with self.assertRaises(agent_router.RoutingBlocked):
            control.enqueue(dict(REQUEST,title="different"),self.owner.receive)
        self.assertEqual(self.owner.submissions,1)

    def test_organizer_reuses_existing_advisory_reader(self):
        from JoTasks.organizer_model import OrganizerAdvice, organizer_advice
        raw='{"project":"JoHome","priority":"normal","provider":"gemini","needs_review":false}'
        self.assertIs(agent_router.organizer_advice,organizer_advice)
        self.assertIsInstance(agent_router.organizer_advice(raw),OrganizerAdvice)
        self.assertFalse(agent_router.organizer_advice(raw).can_dispatch)

    def test_form_roundtrip_and_duplicate_rejected(self):
        encoded=b"kind=system&title=hello+world"
        headers={"Content-Type":"application/x-www-form-urlencoded","Content-Length":str(len(encoded))}
        self.assertEqual(jocontrol_forms.read_form(headers,BytesIO(encoded)),
                         {"kind":"system","title":"hello world"})
        for bad in (b"kind=system&kind=services",b"title=%ZZ",b"title=%ff"):
            headers["Content-Length"]=str(len(bad))
            with self.assertRaises(ValueError):
                jocontrol_forms.read_form(headers,BytesIO(bad))

    def test_draft_cookie_is_untrusted_fields_only(self):
        draft={k:v for k,v in REQUEST.items() if k!="action"}
        cookie=jocontrol_forms.draft_cookie(ID,draft)
        self.assertIn("HttpOnly",cookie)
        self.assertIn("Secure",cookie)
        self.assertIn("SameSite=Strict",cookie)
        name_value=cookie.split(";",1)[0]
        self.assertEqual(jocontrol_forms.drafts(name_value),{ID:draft})
        with self.assertRaises(ValueError):
            jocontrol_forms.draft_cookie("b"*32,draft)
        self.assertEqual(jocontrol_forms.drafts(name_value+"; "+name_value),{})
        self.assertEqual(self.owner.submissions,0)

    def test_draft_limit_and_unknown_fields(self):
        draft={k:v for k,v in REQUEST.items() if k!="action"}
        many="; ".join(jocontrol_forms.draft_cookie(str(i)*32,dict(draft,request_id=str(i)*32)).split(";",1)[0]
                       for i in range(6))
        self.assertEqual(jocontrol_forms.drafts(many),{})
        with self.assertRaises(ValueError):
            jocontrol_forms.validate_draft(dict(draft,operator_authorized=True))

    def test_csrf_bound_to_session(self):
        self.assertNotEqual(jocontrol_forms.csrf_token("one"),jocontrol_forms.csrf_token("two"))
        self.assertEqual(jocontrol_forms.csrf_token("one"),jocontrol_forms.csrf_token("one"))


@unittest.skipUnless(hasattr(socket,"SO_PEERCRED"),"Linux local peer credentials required")
class QueueSocketTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(control,"public queue modules missing")
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.owner=Owner()
        self.endpoint=control.QueueEndpoint(self.root)

    def start(self, **kwargs):
        server=self.endpoint.open_server(**kwargs)
        thread=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.01},daemon=True)
        thread.start()
        self.addCleanup(self.stop,server,thread)
        return server

    @staticmethod
    def stop(server,thread):
        server.shutdown()
        thread.join(2)
        control.QueueEndpoint.close_server(server)

    def raw(self, path, payload):
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
            conn.settimeout(3)
            conn.connect(str(path))
            conn.sendall(payload)
            with conn.makefile("rb") as stream:
                return json.loads(stream.readline(2048))

    def test_sidecar_worker_and_idempotent_owner_roundtrip(self):
        self.start(worker=True,submit=self.owner.receive)
        self.start(worker=False)
        payload=control.encode_queue_message(dict(REQUEST,title="🎵"*80))
        for _ in range(2):
            self.assertEqual(self.raw(self.endpoint.socket_path,payload),{"ok":True,"id":1})
        self.assertEqual(self.owner.submissions,1)
        self.assertEqual(self.owner.rows["jocontrol:"+ID]["title"],"🎵"*80)
        self.assertEqual(self.endpoint.worker_path.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.endpoint.socket_path.stat().st_mode & 0o777,0o600)
        self.assertFalse((self.root/"jobs.sqlite3").exists())

    def test_bad_wire_payload_and_protected_actions_never_reach_owner(self):
        self.start(worker=True,submit=self.owner.receive)
        for payload in (b'{"action":"queue","action":"project_development"}\n',
                        b'{"action":"project_development"}\n',b"x"*1024+b"\n",
                        b'{"action":NaN}\n'):
            self.assertFalse(self.raw(self.endpoint.worker_path,payload)["ok"])
        self.assertEqual(self.owner.submissions,0)

    def test_same_root_duplicate_socket_protected(self):
        self.start(worker=True,submit=self.owner.receive)
        info=self.endpoint.worker_path.stat()
        with self.assertRaises((ValueError,OSError,RuntimeError)):
            self.endpoint.open_server(worker=True,submit=self.owner.receive)
        self.assertEqual(self.endpoint.worker_path.stat().st_ino,info.st_ino)

    def test_sidecar_cannot_take_writer_and_missing_worker_fails(self):
        with self.assertRaises(ValueError):
            self.endpoint.open_server(worker=False,submit=self.owner.submit)
        with self.assertRaises(RuntimeError):
            control.enqueue(REQUEST,self.endpoint.forward)

    def test_foreign_path_preserved(self):
        p=self.endpoint.worker_path
        p.write_text("not a socket")
        with self.assertRaises((ValueError,RuntimeError)):
            self.endpoint.open_server(worker=True,submit=self.owner.receive)
        self.assertEqual(p.read_text(),"not a socket")

    def test_private_directory_and_replacement(self):
        shared=self.root/"shared"
        shared.mkdir()
        shared.chmod(0o755)
        with self.assertRaises(ValueError):
            control.QueueEndpoint(shared)
        old=self.root.with_name(self.root.name+"-old")
        self.root.rename(old)
        self.root.mkdir(mode=0o700)
        try:
            with self.assertRaises(ValueError):
                self.endpoint.open_server(worker=True,submit=self.owner.receive)
        finally:
            # Remove our synthetic old directory only.
            old.joinpath("shared").rmdir()
            old.rmdir()


if __name__=="__main__":
    unittest.main()
