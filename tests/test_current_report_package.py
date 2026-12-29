import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from JoLight.report_sync import build_analysis_package, inspect_support_bundle, report_sha256


def bundle(path, extra=()):
    summary={"session_id":"test/001","mode":"recognition_dataset","status":"completed"}
    with zipfile.ZipFile(path,"w") as archive:
        archive.writestr("diagnose/zusammenfassung.json",json.dumps(summary))
        archive.writestr("sitzung/manifest.json",json.dumps({"api_key":"json-secret","safe":"yes","nested":{"messages":["token=nested-secret"]}}))
        archive.writestr("sitzung/samples.jsonl",json.dumps({"hue_username":"hue-secret","message":"password=jsonl-secret"})+"\n")
        archive.writestr("diagnose/runtime_stderr.log","token=log-secret\nAuthorization: Bearer abc.def")
        archive.writestr("sitzung/images/probe_off.jpg",b"off-image")
        archive.writestr("sitzung/images/configuration.jpg",b"private-unrelated-image")
        archive.writestr("sitzung/raw_video.mp4",b"raw-video")
        archive.writestr("private/config.json",json.dumps({"secret":"private-config"}))
        for name,value in extra:
            archive.writestr(name,value)


class LocalReportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/"JoLightAI_Testbericht_test.zip"
        bundle(self.path)

    def inputs(self):
        return inspect_support_bundle(self.path),report_sha256(self.path)

    def test_existing_bundle_identity_and_no_extraction(self):
        self.assertEqual(inspect_support_bundle(self.path)["session_id"],"test/001")
        self.assertEqual(report_sha256(self.path),hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(list(self.root.iterdir()),[self.path])

    def test_default_package_excludes_images_raw_logs_and_arbitrary_configuration(self):
        meta,digest=self.inputs()
        report_id,files=build_analysis_package(self.path,meta,digest)
        self.assertEqual(report_id,f"test_001__{digest[:12]}")
        for path in ("sitzung/images/probe_off.jpg","diagnose/runtime_stderr.log","private/config.json","sitzung/raw_video.mp4"):
            self.assertNotIn(path,files)
        self.assertIn("sitzung/manifest.json",files)

    def test_explicit_local_images_and_logs_and_redaction(self):
        meta,digest=self.inputs()
        _,files=build_analysis_package(self.path,meta,digest,include_images=True,include_logs=True)
        self.assertEqual(files["sitzung/images/probe_off.jpg"],b"off-image")
        self.assertNotIn("sitzung/images/configuration.jpg",files)
        text=b"\n".join(files.values()).decode("utf-8",errors="ignore")
        for secret in ("log-secret","abc.def","json-secret","hue-secret","nested-secret","jsonl-secret"):
            self.assertNotIn(secret,text)
        self.assertIn("<REDACTED>",text)
        self.assertEqual(json.loads(files["sitzung/manifest.json"])["safe"],"yes")

    def test_reject_wrong_digest_or_metadata(self):
        meta,digest=self.inputs()
        with self.assertRaises(ValueError):
            build_analysis_package(self.path,meta,"a"*64)
        with self.assertRaises(ValueError):
            build_analysis_package(self.path,dict(meta,session_id="wrong"),digest)

    def test_reject_zip_traversal_and_alias(self):
        for name in ("../diagnose/zusammenfassung.json","C:/diagnose/config.json","SITZUNG/manifest.json"):
            with self.subTest(name=name):
                bundle(self.path,[(name,b"bad")])
                with self.assertRaises(ValueError):
                    inspect_support_bundle(self.path)

    @unittest.skipUnless(hasattr(Path,"symlink_to"),"symlink unsupported")
    def test_source_symlink_rejected(self):
        target=self.root/"JoLightAI_Testbericht_link.zip"
        try:
            target.symlink_to(self.path)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(ValueError):
            inspect_support_bundle(target)

    def test_malformed_structured_evidence_not_exported_as_raw(self):
        bundle(self.path,[("sitzung/checkpoint.json",'{"token":"private-secret"')])
        meta,digest=self.inputs()
        _,files=build_analysis_package(self.path,meta,digest)
        self.assertNotIn("sitzung/checkpoint.json",files)
        self.assertNotIn(b"private-secret",b"\n".join(files.values()))

    def test_package_index_counts_only_retained_members(self):
        bundle(self.path,[("sitzung/checkpoint.json",json.dumps({"data":"x"*1500}))])
        meta,digest=self.inputs()
        _,files=build_analysis_package(self.path,meta,digest,max_bytes=1800,max_file_bytes=1600)
        index=json.loads(files["analysis-package.json"])
        self.assertLessEqual(sum(map(len,files.values())),1800)
        self.assertEqual(index["included_bytes"],sum(len(v) for k,v in files.items() if k!="analysis-package.json"))
        self.assertEqual(index["included_files"],sorted(k for k in files if k!="analysis-package.json"))

    def test_nonfinite_json_does_not_enter_package(self):
        bundle(self.path,[("sitzung/checkpoint.json",'{"power":1e999}')])
        meta,digest=self.inputs()
        _,files=build_analysis_package(self.path,meta,digest)
        self.assertNotIn("sitzung/checkpoint.json",files)

    def test_zip_member_symlink_rejected(self):
        info=zipfile.ZipInfo("sitzung/checkpoint.json")
        info.create_system=3
        info.external_attr=(0o120777<<16)
        with zipfile.ZipFile(self.path,"a") as archive:
            archive.writestr(info,"../private")
        with self.assertRaises(ValueError):
            inspect_support_bundle(self.path)

    def test_summary_cannot_contain_nonfinite_or_wrong_shape(self):
        for summary in ('{"session_id":"x","fixture_research":{"value":1e999}}','{"session_id":"x","fixtures":"not-a-list"}'):
            with self.subTest(summary=summary):
                with zipfile.ZipFile(self.path,"w") as archive:
                    archive.writestr("diagnose/zusammenfassung.json",summary)
                with self.assertRaises(ValueError):
                    inspect_support_bundle(self.path)

    def test_jsonl_unicode_separators_are_preserved_inside_records(self):
        with zipfile.ZipFile(self.path,"w") as archive:
            archive.writestr("diagnose/zusammenfassung.json",json.dumps({"session_id":"unicode"}))
            archive.writestr("sitzung/samples.jsonl",json.dumps({"note":"first\u2028second\u0085third"},ensure_ascii=False)+"\n")
        meta,digest=self.inputs()
        _,files=build_analysis_package(self.path,meta,digest)
        self.assertIn("sitzung/samples.jsonl",files)
        self.assertEqual(json.loads(files["sitzung/samples.jsonl"])["note"],"first\u2028second\u0085third")

    def test_generated_manifest_respects_per_file_limit(self):
        meta,digest=self.inputs()
        with self.assertRaises(ValueError):
            build_analysis_package(self.path,meta,digest,max_file_bytes=100)
