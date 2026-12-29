"""Mocked original report transfer and retry workflow; never contacts GitHub."""
from __future__ import annotations
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from JoLight.report_sync import (
    GitHubCliTransport,GitHubCliError,ReportSyncConfig,ReportSyncEngine,
    report_sha256,inspect_support_bundle,save_config,load_config,_scope_key,
)


def bundle(path):
    with zipfile.ZipFile(path,"w") as archive:
        archive.writestr("diagnose/zusammenfassung.json",json.dumps({
            "session_id":"synthetic","mode":"sample","status":"complete"}))
        archive.writestr("sitzung/manifest.json",'{"safe":true,"secret":"fake-secret"}')


def config(repo="owner/private-test",**kwargs):
    return ReportSyncConfig(enabled=True,repository=repo,allow_private_reports=True,
                            stable_file_seconds=0,**kwargs)


def blob(data):
    return hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()


class MockGh:
    """A fake private repo, releases and contents API."""
    def __init__(self,repo="owner/private-test",visibility="private"):
        self.repo=repo
        self.visibility=visibility
        self.repo_id=123
        self.release=None
        self.files={}
        self.calls=[]
        self.mutations=[]
        self.visibility_queue=[]

    def result(self,args,document=None,code=0,stderr=""):
        return subprocess.CompletedProcess(args,code,json.dumps(document) if document is not None else "",stderr)

    def __call__(self,args,**kwargs):
        self.calls.append(args)
        if args[:4]==["gh","api","--hostname","github.com"]:
            route=args[4]
            if route==f"repos/{self.repo}":
                vis=self.visibility_queue.pop(0) if self.visibility_queue else self.visibility
                return self.result(args,{"private":vis=="private","visibility":vis,"full_name":self.repo,"id":self.repo_id,"archived":False})
            if "/releases/tags/" in route:
                return self.result(args,self.release) if self.release and not self.release.get("draft") else self.result(args,code=1,stderr="HTTP 404")
            if "/releases?" in route:
                return self.result(args,[self.release] if self.release else [])
            if "/contents/" in route:
                path=route.split("/contents/",1)[1]
                if "--method" not in args:
                    if path not in self.files:return self.result(args,code=1,stderr="HTTP 404")
                    raw=self.files[path]
                    return self.result(args,{"type":"file","sha":blob(raw),"content":base64.b64encode(raw).decode(),"html_url":f"https://github.com/{self.repo}/blob/main/{path}"})
                self.mutations.append(args)
                payload=json.loads(kwargs["input"])
                raw=base64.b64decode(payload["content"])
                if path in self.files:
                    assert payload["sha"]==blob(self.files[path])
                self.files[path]=raw
                return self.result(args,{"content":{"sha":blob(raw),"html_url":f"https://github.com/{self.repo}/blob/main/{path}"}})
        if args[:3]==["gh","release","create"]:
            self.mutations.append(args)
            tag=args[3]
            assert args[4]=="--repo"
            self.release={"tag_name":tag,"draft":"--draft" in args,"assets":[],"body":args[args.index("--notes")+1],
                          "html_url":f"https://github.com/{self.repo}/releases/tag/{tag}"}
            return self.result(args)
        if args[:3]==["gh","release","upload"]:
            self.mutations.append(args)
            assert "--clobber" not in args
            tag=args[3]; path=Path(args[4]); raw=path.read_bytes()
            assert self.release is not None and tag==self.release["tag_name"]
            self.release["assets"].append({"name":path.name,"digest":"sha256:"+hashlib.sha256(raw).hexdigest(),"size":len(raw),"state":"uploaded"})
            return self.result(args)
        if args[:3]==["gh","release","edit"]:
            self.mutations.append(args)
            self.release["draft"]=False
            return self.result(args)
        if args[:3]==["gh","issue","list"]:
            return self.result(args,[])
        if args[:3]==["gh","issue","create"]:
            self.mutations.append(args)
            return subprocess.CompletedProcess(args,0,"https://github.com/"+self.repo+"/issues/1","")
        raise AssertionError(args)


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.reports=self.root/"reports"
        self.reports.mkdir()
        self.path=self.reports/"JoLightAI_Testbericht_test.zip"
        bundle(self.path)

    def inspect(self):
        return report_sha256(self.path),inspect_support_bundle(self.path)

    def test_explicit_private_scope_required(self):
        for bad in (ReportSyncConfig(enabled="false",repository="owner/private-test"),
                    ReportSyncConfig(enabled=True,repository="owner/private-test"),
                    ReportSyncConfig(enabled=True,repository="owner/..",allow_private_reports=True)):
            with self.assertRaises((ValueError,GitHubCliError)):
                GitHubCliTransport(bad,runner=MockGh())
        disabled=ReportSyncConfig()
        self.assertEqual(ReportSyncEngine(reports_dir=self.reports).sync_once(disabled),[])

    def test_public_repo_never_gets_report_bytes(self):
        gh=MockGh(visibility="public")
        digest,meta=self.inspect()
        with self.assertRaises(GitHubCliError):
            GitHubCliTransport(config(),runner=gh).upload(self.path,digest,meta)
        self.assertEqual(gh.mutations,[])

    def test_visibility_change_before_first_write_is_blocked(self):
        gh=MockGh()
        gh.visibility_queue=["private","private","public"]
        digest,meta=self.inspect()
        with self.assertRaises(GitHubCliError):
            GitHubCliTransport(config(),runner=gh).upload(self.path,digest,meta)
        self.assertEqual(gh.mutations,[])

    def test_exact_private_transfer_and_idempotent_repeat(self):
        gh=MockGh()
        digest,meta=self.inspect()
        client=GitHubCliTransport(config(),runner=gh)
        result=client.upload(self.path,digest,meta)
        self.assertEqual(result["analysis_error"],"")
        self.assertEqual(gh.release["assets"][0]["digest"],"sha256:"+digest)
        self.assertEqual(len([c for c in gh.mutations if c[:3]==["gh","release","create"]]),1)
        self.assertTrue(any(key.endswith("analysis-package.json") for key in gh.files))
        self.assertTrue(any(key.startswith("inbox/") for key in gh.files))
        count=len(gh.mutations)
        renamed=self.path.with_name("0002__"+self.path.name)
        self.path.rename(renamed)
        self.assertEqual(client.upload(renamed,digest,meta)["analysis_error"],"")
        self.assertEqual(len(gh.mutations),count)
        self.assertTrue(renamed.is_file())

    def test_unrelated_existing_release_not_overwritten(self):
        gh=MockGh()
        digest,meta=self.inspect()
        gh.release={"tag_name":"jolight-report-"+digest[:16],"draft":False,"assets":[{"digest":"sha256:"+"a"*64,"size":1,"state":"uploaded"}],"body":"other","html_url":"https://github.com/owner/private-test/releases/tag/test"}
        with self.assertRaises(GitHubCliError):
            GitHubCliTransport(config(),runner=gh).upload(self.path,digest,meta)
        self.assertEqual(gh.mutations,[])

    def test_immutable_repository_evidence_not_overwritten(self):
        gh=MockGh()
        client=GitHubCliTransport(config(),runner=gh)
        gh.files["reports/a/manifest.json"]=b"old"
        with self.assertRaises(GitHubCliError):
            client._put_repository_file("reports/a/manifest.json",b"new","message")
        self.assertEqual(gh.mutations,[])

    def test_exact_source_change_before_upload_is_blocked(self):
        gh=MockGh()
        digest,meta=self.inspect()
        with zipfile.ZipFile(self.path,"a") as archive:
            archive.writestr("diagnose/zusammenfassung.txt","new")
        with self.assertRaises(ValueError):
            GitHubCliTransport(config(),runner=gh).upload(self.path,digest,meta)
        self.assertEqual(gh.mutations,[])

    def test_destination_scoped_state_and_analysis_retry(self):
        calls=[]
        class Fake:
            def __init__(self,conf):self.conf=conf
            def upload(self,path,digest,metadata):
                calls.append((self.conf.repository,"upload"))
                return {"analysis_error":"failed","release_url":"mock","report_id":""}
            def upload_analysis(self,path,digest,metadata):
                calls.append((self.conf.repository,"analysis"))
                return "report-id","mock"
        engine=ReportSyncEngine(reports_dir=self.reports,state_file=self.root/"state.json",transport_factory=Fake)
        engine.sync_once(config())
        engine.sync_once(config())
        self.assertEqual(engine.sync_once(config()),[])
        engine.sync_once(config("owner/other-private"))
        self.assertEqual(calls,[("owner/private-test","upload"),("owner/private-test","analysis"),("owner/other-private","upload")])
        state=json.loads((self.root/"state.json").read_text())
        self.assertEqual(len(state["reports"]),2)
        digest,_=self.inspect()
        self.assertIn(_scope_key("owner/private-test",digest),state["reports"])
        self.assertIn(_scope_key("owner/other-private",digest),state["reports"])

    def test_config_persisted_without_secrets_or_old_scope(self):
        path=self.root/"config.json"
        value=config(reports_directory=str(self.reports))
        save_config(value,path)
        self.assertEqual(load_config(path),value)
        path.write_text('{"version":1,"enabled":true,"repository":"owner/private-test"}')
        with self.assertRaises(ValueError):
            load_config(path)

    def test_repo_identity_recreation_rejected(self):
        gh=MockGh()
        client=GitHubCliTransport(config(),runner=gh)
        client._require_private_repository()
        gh.repo_id=456
        with self.assertRaises(GitHubCliError):
            client._require_private_repository()

    def test_explicit_cancellation_prevents_new_write(self):
        gh=MockGh()
        digest,meta=self.inspect()
        blocked=False
        def run(args,**kwargs):
            nonlocal blocked
            result=gh(args,**kwargs)
            if args[:5]==["gh","api","--hostname","github.com","repos/owner/private-test"]:
                blocked=True
            return result
        client=GitHubCliTransport(config(),runner=run,cancelled=lambda:blocked)
        with self.assertRaises(GitHubCliError):
            client.upload(self.path,digest,meta)
        self.assertEqual(gh.mutations,[])

    def test_existing_state_version_not_silently_discarded(self):
        state=self.root/"state.json"
        state.write_text('{"version":1,"reports":{"preserve":true}}')
        with self.assertRaises(ValueError):
            ReportSyncEngine(reports_dir=self.reports,state_file=state).sync_once(config())
        self.assertEqual(json.loads(state.read_text())["reports"],{"preserve":True})

    def test_invalid_prior_latest_pointer_is_not_replaced(self):
        gh=MockGh()
        client=GitHubCliTransport(config(),runner=gh)
        gh.files["reports/latest.json"]=b'{"format":"unrelated-service"}'
        with self.assertRaises(GitHubCliError):
            client._put_repository_file("reports/latest.json",b'{"format":"jolight-latest-report-v1"}',"message",replace_latest=True)
        self.assertEqual(gh.mutations,[])

    def test_corrupt_state_record_does_not_trigger_transfer(self):
        state=self.root/"state.json"
        state.write_text('{"version":2,"reports":{"owner/private-test:broken":"wrong shape"}}')
        with self.assertRaises(ValueError):
            ReportSyncEngine(reports_dir=self.reports,state_file=state).sync_once(config())
        self.assertEqual(json.loads(state.read_text())["reports"]["owner/private-test:broken"],"wrong shape")

    def test_empty_identified_release_resumes_without_clobber(self):
        gh=MockGh()
        digest,meta=self.inspect()
        gh.release={"tag_name":"jolight-report-"+digest[:16],"draft":False,"assets":[],
                    "body":"SHA-256: "+digest,
                    "html_url":"https://github.com/owner/private-test/releases/tag/test"}
        result=GitHubCliTransport(config(),runner=gh).upload(self.path,digest,meta)
        self.assertEqual(result["analysis_error"],"")
        self.assertEqual(len([c for c in gh.mutations if c[:3]==["gh","release","upload"]]),1)

    def test_analysis_retry_does_not_promote_older_report(self):
        import os
        gh=MockGh()
        client=GitHubCliTransport(config(),runner=gh)
        older=self.path
        newer=self.reports/"JoLightAI_Testbericht_newer.zip"
        with zipfile.ZipFile(newer,"w") as archive:
            archive.writestr("diagnose/zusammenfassung.json",json.dumps({"session_id":"newer"}))
        os.utime(older,ns=(1_000_000_000,1_000_000_000))
        os.utime(newer,ns=(2_000_000_000,2_000_000_000))
        first_digest=report_sha256(older)
        second_digest=report_sha256(newer)
        client.upload_analysis(newer,second_digest,inspect_support_bundle(newer))
        client.upload_analysis(older,first_digest,inspect_support_bundle(older))
        latest=json.loads(gh.files["reports/latest.json"])
        self.assertEqual(latest["sha256"],second_digest)

    def test_snapshot_preserves_filename_derived_session_identity(self):
        with zipfile.ZipFile(self.path,"w") as archive:
            archive.writestr("diagnose/zusammenfassung.json",'{"status":"complete"}')
        digest,meta=self.inspect()
        gh=MockGh()
        result=GitHubCliTransport(config(),runner=gh).upload(self.path,digest,meta)
        self.assertEqual(result["analysis_error"],"")
        self.assertIn(self.path.stem,result["report_id"])

    def test_transfer_state_compact_even_with_large_summary(self):
        calls=[]
        class Fake:
            def __init__(self,conf):pass
            def upload(self,path,digest,metadata):
                calls.append(digest)
                return {"analysis_error":"","release_url":"mock"}
        for n in range(5):
            path=self.reports/f"JoLightAI_Testbericht_large_{n}.zip"
            with zipfile.ZipFile(path,"w") as archive:
                archive.writestr("diagnose/zusammenfassung.json",json.dumps(
                    {"session_id":f"large-{n}","runtime_diagnostics":{"log":"x"*(4*1024*1024)}}))
        engine=ReportSyncEngine(reports_dir=self.reports,state_file=self.root/"state.json",transport_factory=Fake)
        engine.sync_once(config())
        self.assertLess((self.root/"state.json").stat().st_size,100_000)
        self.assertEqual(engine.sync_once(config()),[])
        self.assertEqual(len(calls),6)

    def test_release_uses_draft_for_immutable_repositories(self):
        class Immutable(MockGh):
            def __call__(self,args,**kwargs):
                if args[:3]==["gh","release","create"]:
                    assert "--draft" in args
                if args[:3]==["gh","release","upload"]:
                    assert self.release is not None and self.release.get("draft") is True
                return super().__call__(args,**kwargs)
        gh=Immutable()
        digest,meta=self.inspect()
        self.assertEqual(GitHubCliTransport(config(),runner=gh).upload(self.path,digest,meta)["analysis_error"],"")
        self.assertIs(gh.release["draft"],False)

    def test_rotated_filename_derived_session_retries_exact_metadata(self):
        from JoLight.report_sync import _verified_snapshot,build_analysis_package
        with zipfile.ZipFile(self.path,"w") as archive:
            archive.writestr("diagnose/zusammenfassung.json",'{"status":"complete"}')
        calls=[]
        class Fake:
            def __init__(self,conf):pass
            def upload(self,path,digest,meta):
                calls.append(("initial",meta["session_id"]))
                return {"analysis_error":"failed"}
            def upload_analysis(self,path,digest,meta):
                with _verified_snapshot(path,digest,meta) as snap:
                    report_id,_=build_analysis_package(snap,meta,digest)
                calls.append(("retry",meta["session_id"]))
                return report_id,"mock"
        engine=ReportSyncEngine(reports_dir=self.reports,state_file=self.root/"state.json",transport_factory=Fake)
        original=self.path.stem
        engine.sync_once(config())
        self.path.rename(self.path.with_name("0002__"+self.path.name))
        engine.sync_once(config())
        self.assertEqual(calls,[("initial",original),("retry",original)])

    def test_existing_uploaded_draft_can_be_published_without_reupload(self):
        gh=MockGh()
        digest,meta=self.inspect()
        gh.release={"tag_name":"jolight-report-"+digest[:16],"draft":True,
                    "assets":[{"digest":"sha256:"+digest,"size":self.path.stat().st_size,"state":"uploaded"}],
                    "body":"SHA-256: "+digest,"html_url":"https://github.com/owner/private-test/releases/tag/test"}
        result=GitHubCliTransport(config(),runner=gh).upload(self.path,digest,meta)
        self.assertEqual(result["analysis_error"],"")
        self.assertEqual(len([c for c in gh.mutations if c[:3]==["gh","release","edit"]]),1)
        self.assertEqual(len([c for c in gh.mutations if c[:3]==["gh","release","upload"]]),0)

    def test_published_empty_immutable_release_fails_without_upload(self):
        gh=MockGh()
        digest,meta=self.inspect()
        gh.release={"tag_name":"jolight-report-"+digest[:16],"draft":False,"immutable":True,
                    "assets":[],"body":"SHA-256: "+digest,"html_url":"https://github.com/owner/private-test/releases/tag/test"}
        with self.assertRaises(GitHubCliError):
            GitHubCliTransport(config(),runner=gh).upload(self.path,digest,meta)
        self.assertEqual(gh.mutations,[])
