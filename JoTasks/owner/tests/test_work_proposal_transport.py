"""Cryptographic packet and strict untrusted GitHub reply fixtures."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import work_proposal_transport as w
from ops.runner import native_systemd as profile

NOW=1798556400
BASE="a"*40
HEAD="b"*40
NONCE="d"*32
REQ=profile.project_request("jodiag","JoDiag: ergänze Regressionstests",BASE,0,NONCE,["tests/test_existing.py"])
RUN="747c9a26-03fc-832a-bf76-009e3c288952"
PLAN={"status":"ready","paths":["tests/test_existing.py"],"reason":""}


class WorkTransportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cfg=Path(self.temp.name)
        key=self.cfg/w.KEY_FILE
        subprocess.run(["/usr/bin/openssl","genpkey","-algorithm","ED25519","-out",str(key)],
                       check=True,capture_output=True)
        key.chmod(0o600)
        self.raw=w.packet(self.cfg,REQ,1,"e"*32,BASE,NOW)
        self.meta={"head":HEAD,"packet_sha256":w.sha(self.raw),"expires_at":NOW+w.MAX_AGE}
        self.created=NOW
        from datetime import datetime,timezone
        self.at=datetime.fromtimestamp(NOW+1,timezone.utc).isoformat()
        self.value={"schema":w.RECEIPT,"request_id":NONCE,"request_sha256":REQ["request_sha256"],
                    "packet_sha256":self.meta["packet_sha256"],"trigger_head":HEAD,"run_id":RUN,
                    "proposal":PLAN}

    def comment(self,value=None):
        return {"id":7,"user":{"id":w.OWNER_ID},"created_at":self.at,"updated_at":self.at,
                "body":w.MARKER+json.dumps(self.value if value is None else value)}

    def test_real_ed25519_packet_and_no_private_key_export(self):
        envelope=json.loads(self.raw)
        self.assertEqual(set(envelope),{"body","signature"})
        self.assertEqual(envelope["body"]["request"],REQ)
        self.assertEqual(envelope["body"]["provider"],"work")
        self.assertEqual(envelope["body"]["expires_at"],NOW+w.MAX_AGE)
        self.assertNotIn(b"PRIVATE KEY",self.raw)
        pub=self.cfg/"public.der";pub.write_bytes(w.public_key(self.cfg))
        sig=self.cfg/"sig";sig.write_bytes(base64.b64decode(envelope["signature"],validate=True))
        data=self.cfg/"data";data.write_bytes(w.wire(envelope["body"]))
        argv=["/usr/bin/openssl","pkeyutl","-verify","-pubin","-keyform","DER",
              "-inkey",str(pub),"-rawin","-in",str(data),"-sigfile",str(sig)]
        self.assertEqual(subprocess.run(argv,capture_output=True).returncode,0)
        data.write_bytes(data.read_bytes()+b"x")
        self.assertNotEqual(subprocess.run(argv,capture_output=True).returncode,0)

    def test_ready_requires_explicit_local_gate_and_exact_public_key(self):
        self.assertFalse(w.ready(self.cfg))
        flag=self.cfg/"work-proposal-enabled.json"
        value={"schema":"jotasks-work-enabled-v2",
               "automation_id":"Automation_f4489e62896081919dafd1a1d75a1dc2",
               "public_key_sha256":w.sha(w.public_key(self.cfg))}
        flag.write_bytes(w.wire(value));flag.chmod(0o600)
        self.assertTrue(w.ready(self.cfg))
        flag.chmod(0o644);self.assertFalse(w.ready(self.cfg))
        flag.chmod(0o600);value["public_key_sha256"]="0"*64;flag.write_bytes(w.wire(value))
        self.assertFalse(w.ready(self.cfg))

    def test_request_cannot_be_changed_after_hashing(self):
        altered=copy.deepcopy(REQ);altered["context"]=["tests/other.py"]
        with self.assertRaisesRegex(ValueError,"PROJECT_WORK_REQUEST"):
            w.packet(self.cfg,altered,1,"e"*32,BASE,NOW)
        (self.cfg/w.KEY_FILE).chmod(0o644)
        with self.assertRaisesRegex(ValueError,"PROJECT_WORK_KEY"):
            w.packet(self.cfg,REQ,1,"e"*32,BASE,NOW)

    def test_reply_binding_exact_and_unrelated_comments_ignored(self):
        self.assertIsNone(w.receipt([{"body":"unrelated"}],self.meta,REQ,self.created))
        self.assertEqual(w.receipt([self.comment()],self.meta,REQ,self.created),
                         {"proposal":PLAN,"comment":7,"reported_run":RUN})
        for field in ("request_id","request_sha256","packet_sha256","trigger_head","run_id","schema"):
            value=copy.deepcopy(self.value);value[field]="wrong"
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,"PROJECT_WORK_REPLY_BINDING"):
                w.receipt([self.comment(value)],self.meta,REQ,self.created)

    def test_duplicate_foreign_edited_expired_and_duplicate_key_replies_rejected(self):
        with self.assertRaisesRegex(ValueError,"PROJECT_WORK_AMBIGUOUS_REPLY"):
            w.receipt([self.comment(),self.comment()],self.meta,REQ,self.created)
        for override in ({"user":{"id":123}},{"updated_at":"different"}):
            with self.assertRaisesRegex(ValueError,"PROJECT_WORK_REPLY_IDENTITY"):
                w.receipt([self.comment()|override],self.meta,REQ,self.created)
        with self.assertRaisesRegex(ValueError,"PROJECT_WORK_REPLY_TIME"):
            w.receipt([self.comment()],self.meta,REQ,NOW+10)
        c=self.comment();c["body"]=w.MARKER+'{"schema":"x","schema":"y"}'
        with self.assertRaisesRegex(ValueError,"PROJECT_WORK_DUPLICATE_KEY"):
            w.receipt([c],self.meta,REQ,self.created)

    def test_branch_path_never_allows_arbitrary_target(self):
        self.assertEqual(w.branch_path(NONCE),("pilot/work-proposal-"+NONCE,
                          "docs/work-pilot/proposal-"+NONCE+".json"))
        with self.assertRaisesRegex(ValueError,"PROJECT_WORK_REQUEST"):w.branch_path("../main")


class FakeGitHub:
    """No connector calls; synthetic private repository and Git object identity."""
    def __init__(self):
        self.base="a"*40
        self.head="b"*40
        self.tree="c"*40
        self.created="2026-12-29T16:20:00+00:00"
        self.ref=None
        self.claim=None
        self.pr=None
        self.blob=None
        self.raw=None
        self.path=None
        self.comments=[]
        self.writes=[]
        self.private=True
        self.extra_file=False

    def _api(self, repo, path, payload=None, *, absent=False):
        from urllib.parse import unquote
        assert repo.repository==w.REPO
        if payload is None:
            if path=="":
                return {"id":w.REPO_ID,"full_name":w.REPO,"private":self.private,
                        "owner":{"id":w.OWNER_ID},"archived":False,"permissions":{"push":True}}
            if path.startswith("git/ref/heads/"):
                ref=unquote(path.removeprefix("git/ref/heads/"))
                value=(self.base if ref==w.BASE_REF else self.claim if "claim-" in ref else self.ref)
                return {"object":{"sha":value}} if value is not None else None
            if path=="git/commits/"+self.base:return {"tree":{"sha":self.tree}}
            if path=="pulls/7":return copy.deepcopy(self.pr)
            if path=="commits/"+self.head:
                files=[{"filename":self.path,"status":"added","sha":self.blob}]
                if self.extra_file:files.append({"filename":"unrelated"})
                return {"sha":self.head,"parents":[{"sha":self.base}],"files":files}
            if path=="git/blobs/"+str(self.blob):
                return {"encoding":"base64","sha":self.blob,
                        "content":base64.b64encode(self.raw).decode()}
            if path=="issues/7/comments?per_page=100&page=1":return copy.deepcopy(self.comments)
            raise AssertionError(path)
        self.writes.append(path)
        if path=="git/blobs":
            self.raw=base64.b64decode(payload["content"],validate=True)
            self.blob=w.runner.git_hash("blob",self.raw)
            return {"sha":self.blob}
        if path=="git/trees":
            self.path=payload["tree"][0]["path"]
            return {"sha":self.tree}
        if path=="git/commits":
            return {"sha":self.head,"tree":{"sha":self.tree},"parents":[{"sha":self.base}]}
        if path=="git/refs":
            self.ref=payload["sha"]
            return {"object":{"sha":self.ref}}
        if path=="pulls":
            self.pr={"number":7,"state":"open","draft":True,"title":payload["title"],
                     "user":{"id":w.OWNER_ID},"created_at":self.created,
                     "head":{"repo":{"id":w.REPO_ID},"ref":payload["head"],"sha":self.head},
                     "base":{"repo":{"id":w.REPO_ID},"ref":w.BASE_REF,"sha":self.base}}
            return copy.deepcopy(self.pr)
        raise AssertionError(path)


class DispatchTests(unittest.TestCase):
    setUp=WorkTransportTests.setUp
    comment=WorkTransportTests.comment
    def test_exact_dispatch_checkpoint_and_claimed_reply(self):
        from datetime import datetime
        fixture=FakeGitHub();remote=w.Transport(fixture)
        now=int(datetime.fromisoformat(fixture.created).timestamp())
        seen=[]
        meta=remote.dispatch(self.cfg,REQ,1,"e"*32,now,lambda m:seen.append(copy.deepcopy(m)))
        self.assertEqual([x["step"] for x in seen],["branch_intent","pr_intent","waiting"])
        self.assertEqual(meta,seen[-1])
        self.assertEqual(fixture.writes,["git/blobs","git/trees","git/commits","git/refs","pulls"])
        self.assertIsNone(remote.poll(meta,REQ,now+1))
        self.value["packet_sha256"]=meta["packet_sha256"]
        self.at=fixture.created
        fixture.comments=[self.comment()]
        with self.assertRaises((ValueError,TypeError)):
            remote.poll(meta,REQ,now+2)
        fixture.claim=fixture.head
        self.assertEqual(remote.poll(meta,REQ,now+2)["proposal"],PLAN)
        self.assertEqual(len(fixture.writes),5)
        fixture.extra_file=True
        with self.assertRaisesRegex(ValueError,"PROJECT_WORK_TRANSPORT_CHANGED"):
            remote.poll(meta,REQ,now+3)
        fixture.extra_file=False;fixture.private=False
        with self.assertRaisesRegex(ValueError,"PROJECT_WORK_TRANSPORT_REPO"):
            remote.poll(meta,REQ,now+3)

    def test_existing_branch_refuses_new_writes(self):
        fixture=FakeGitHub();fixture.ref=HEAD
        with self.assertRaisesRegex(ValueError,"PROJECT_WORK_BRANCH_EXISTS"):
            w.Transport(fixture).dispatch(self.cfg,REQ,1,"e"*32,NOW,lambda m:None)
        self.assertEqual(fixture.writes,[])
