import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0,ROOT)

from JoLight.support_bundle import build_support_bundle, documents_directory, support_reports_directory, summarize_session


class SupportBundleTests(unittest.TestCase):
    def test_fixture_research_target_counts_are_carried_into_diagnostics(self):
        manifest={"kind":"fixture_research","fixture":"Spot","profile":"spotone_11","channels":11,
                  "research_state":{"completed":True,"completion_kind":"complete","next_index":2835,"plan_steps":2835}}
        samples=[{"kind":"beam_target","payload":{"fixture":"Spot","accepted":True,
                                                       "positions_tested":512,"pan":.271234,"tilt":.358765}}]
        summary=summarize_session(manifest,samples)
        self.assertEqual(summary["beam_target_search"]["positions_tested"],512)
        self.assertEqual(summary["beam_target_search"]["accepted_positions"],1)
        self.assertEqual(summary["beam_target_search"]["fixtures_with_accepted_target"],["Spot"])

    def test_only_visually_validated_research_target_is_counted_as_accepted(self):
        manifest={"kind":"fixture_research","fixture":"Spot","profile":"spotone_11","channels":11}
        scan={"kind":"beam_target","payload":{"fixture":"Spot","accepted":False,
              "scan_candidate_accepted":True,"positions_tested":512,"pan":.24,"tilt":.14}}
        failed=summarize_session(manifest,[scan])
        self.assertEqual(failed["beam_target_search"],{
            "positions_tested":512,"accepted_positions":0,"fixtures_with_accepted_target":[],
        })
        validated={"kind":"beam_target","payload":{"fixture":"Spot","accepted":True,
                   "positions_tested":0,"pan":.271234,"tilt":.358765,"stage":"beam_roi_validation"}}
        passed=summarize_session(manifest,[scan,validated])
        self.assertEqual(passed["beam_target_search"]["positions_tested"],512)
        self.assertEqual(passed["beam_target_search"]["accepted_positions"],1)
        self.assertEqual(passed["beam_target_search"]["fixtures_with_accepted_target"],["Spot"])

    def test_documents_override_is_created(self):
        with tempfile.TemporaryDirectory() as td:
            target=Path(td)/"Meine Dokumente"
            with patch.dict(os.environ,{"JOLIGHT_DOCUMENTS_DIR":str(target)}):
                self.assertEqual(documents_directory(),target)
                self.assertEqual(support_reports_directory(),target/"JoLightAI"/"Testberichte")
            self.assertTrue(target.is_dir())
            self.assertTrue((target/"JoLightAI"/"Testberichte").is_dir())

    def test_finished_session_exports_one_privacy_clean_upload_zip(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"vision"; output=Path(td)/"documents"
            session=root/"synthetic-session";session.mkdir(parents=True)
            samples=[]
            def append_sample(kind,fixture,payload):
                samples.append({"kind":kind,"fixture":fixture,"payload":payload})
            append_sample("calibration","Spot",{
                "accepted_for_learning":False,
                "quality_checks":{"pan_motion_visible":True,"tilt_motion_visible":False},
                "rejection_reasons":["Tilt-Bewegung nicht sicher im Kamerabild erkannt"],
                "pan_span_px":145.5,"tilt_span_px":0.0,
                "password":"do-not-export",
            })
            error={"created_at":101.5,"stage":"camera","message":"rtsp://user:pw@cam/live","fatal":False}
            append_sample("error","Spot",error)
            append_sample("ambient_session","",{
                "room_name":"Synthetic room","selected_light_ids":["1","2","3","4","5","6"],
                "reachable_lights":6,
                "original_state_summary":{"lights":6,"lights_on":6,"lights_off":0,
                                          "on_brightness_percent_min":50.0,"on_brightness_percent_max":100.0},
            })
            append_sample("ambient_map","",{
                "light_id":"1","visible":True,"recommended_percent":3,
                "username":"hue-app-secret",
            })
            append_sample("ambient_map_complete","",{
                "spatial_separability":{"separable":False,"reason":"nur gemeinsam messbar"},
            })
            append_sample("ambient_scene","Spot",{"name":"Warm niedrig"})
            append_sample("ambient_restore","",{
                "success":True,"attempts":2,"verified":True,"failed_lights":{},
                "verification_reads":2,"staged_restore":True,
            })
            append_sample("camera_diagnostics","",{
                "valid_frames":1200,"malformed_jpeg_frames":2,
                "jpeg_decode_failures":1,"stream_reconnects":0,
            })
            images=session/"images"; images.mkdir()
            (images/"probe.jpg").write_bytes(b"small-test-image")
            manifest={"session_id":"synthetic-session","camera_url":"rtsp://synthetic-user:secret@192.0.2.20/live",
                      "plan":{"status":"completed","settings":{"mode":"dataset","fixtures":["Spot"]},
                              "completed_runs":1,"accepted_runs":0},"finish_reason":"Test beendet"}
            (session/"manifest.json").write_text(json.dumps(manifest),encoding="utf-8")
            (session/"samples.jsonl").write_text("".join(json.dumps(row)+"\n" for row in samples),encoding="utf-8")

            result=build_support_bundle(session,app_version="1.14.7",output_dir=output,extra_errors=[error],max_image_bytes=200)
            self.assertEqual(Path(result.path).parent,output)
            self.assertEqual(result.included_images,1)
            self.assertEqual(result.explicit_errors,1)
            with zipfile.ZipFile(result.path) as archive:
                names=set(archive.namelist())
                self.assertIn("diagnose/zusammenfassung.txt",names)
                self.assertIn("diagnose/system.json",names)
                self.assertIn("sitzung/manifest.json",names)
                self.assertIn("sitzung/samples.jsonl",names)
                self.assertIn("sitzung/images/probe.jpg",names)
                joined="\n".join(archive.read(name).decode("utf-8",errors="ignore") for name in names if not name.endswith(".jpg"))
            self.assertNotIn("do-not-export",joined)
            self.assertNotIn("synthetic-user:secret",joined)
            self.assertNotIn("user:pw",joined)
            self.assertNotIn("hue-app-secret",joined)
            self.assertIn("<REDACTED>",joined)
            self.assertIn("Tilt-Bewegung",joined)
            self.assertIn("Warm niedrig",joined)
            self.assertIn("Testbereich: Synthetic room",joined)
            self.assertIn("ausgewählte Lampen: 6",joined)
            self.assertIn("ursprünglicher Zustand wiederhergestellt: True",joined)
            self.assertIn("Wiederherstellung geprüft: True nach 2 Versuch(en)",joined)
            self.assertIn("verzögerte Prüfabfragen: 2",joined)
            self.assertIn("gestufte Lampen-Wiederherstellung: True",joined)
            self.assertIn("Zustand vor Test: 6 an / 0 aus",joined)
            self.assertIn("räumlich getrennte Lampengruppen: False",joined)
            self.assertIn("verworfene beschädigte JPEG-Frames: 2",joined)

    def test_default_export_omits_images_and_does_not_follow_symlinked_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);session=root/"session";session.mkdir()
            (session/"manifest.json").write_text(json.dumps({"session_id":"synthetic"}))
            images=session/"images";images.mkdir();(images/"fake.jpg").write_bytes(b"synthetic-image")
            result=build_support_bundle(session,app_version="test",output_dir=root/"out")
            self.assertEqual(result.included_images,0)
            (session/"manifest.json").unlink()
            external=root/"outside.json";external.write_text(json.dumps({"session_id":"outside"}))
            try:(session/"manifest.json").symlink_to(external)
            except (OSError,NotImplementedError):self.skipTest("local symlinks unavailable")
            with self.assertRaises(ValueError):
                build_support_bundle(session,app_version="test",output_dir=root/"out")

    def test_unrelated_zip_with_similar_name_is_not_renamed(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);session=root/"session";session.mkdir()
            (session/"manifest.json").write_text(json.dumps({"session_id":"synthetic"}))
            output=root/"out";output.mkdir()
            unrelated=output/"notes_JoLightAI_Testbericht_keep.zip";unrelated.write_bytes(b"keep")
            build_support_bundle(session,app_version="test",output_dir=output)
            self.assertEqual(unrelated.read_bytes(),b"keep")

    def test_unavailable_exclusive_link_does_not_move_existing_reports(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);session=root/"session";session.mkdir()
            (session/"manifest.json").write_text(json.dumps({"session_id":"synthetic"}))
            output=root/"out";first=Path(build_support_bundle(session,app_version="test",output_dir=output).path)
            before=first.read_bytes()
            with patch("JoLight.support_bundle.os.link",side_effect=OSError("unsupported")):
                with self.assertRaises(OSError):
                    build_support_bundle(session,app_version="test",output_dir=output)
            self.assertEqual(first.read_bytes(),before)

    def test_only_explicit_runtime_warning_counts_are_exported(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);session=root/"session";session.mkdir()
            (session/"manifest.json").write_text(json.dumps({"session_id":"synthetic"}))
            result=build_support_bundle(session,app_version="test",output_dir=root/"out",
                runtime_log_text="Corrupt JPEG data: 17 extraneous bytes\nAuthorization: Bearer synthetic-secret")
            with zipfile.ZipFile(result.path) as archive:
                self.assertNotIn("diagnose/runtime_stderr.log",archive.namelist())
                summary=json.loads(archive.read("diagnose/zusammenfassung.json"))
                self.assertEqual(summary["runtime_diagnostics"]["native_jpeg_warnings"],1)
                self.assertEqual(summary["runtime_diagnostics"]["native_jpeg_extraneous_bytes_total"],17)

    def test_hue_api_path_key_is_redacted_from_errors(self):
        with tempfile.TemporaryDirectory() as td:
            session=Path(td)/"session"; session.mkdir()
            (session/"manifest.json").write_text(json.dumps({"session_id":"hue"}),encoding="utf-8")
            error={"stage":"hue","message":"http://bridge/api/abcdefghijklmnop/lights"}
            result=build_support_bundle(session,app_version="1.14.5",output_dir=Path(td)/"out",extra_errors=[error])
            with zipfile.ZipFile(result.path) as archive:
                joined=archive.read("diagnose/zusammenfassung.json").decode("utf-8")
            self.assertNotIn("abcdefghijklmnop",joined)
            self.assertIn("<REDACTED>",joined)

    def test_malformed_manifest_never_produces_a_successful_empty_archive(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);session=root/"session";session.mkdir()
            (session/"manifest.json").write_text('{"session_id":')
            with self.assertRaises(ValueError):
                build_support_bundle(session,app_version="test",output_dir=root/"out")
            self.assertFalse(list((root/"out").glob("*.zip")))

    def test_image_limit_keeps_bundle_uploadable(self):
        with tempfile.TemporaryDirectory() as td:
            session=Path(td)/"session"; images=session/"images"
            images.mkdir(parents=True)
            (session/"manifest.json").write_text(json.dumps({"session_id":"limit"}),encoding="utf-8")
            (images/"a.jpg").write_bytes(b"a"*20)
            (images/"b.jpg").write_bytes(b"b"*20)
            result=build_support_bundle(session,app_version="1.14.5",output_dir=Path(td)/"out",max_image_bytes=20)
            self.assertEqual(result.included_images,1)
            self.assertEqual(result.skipped_images,1)

    def test_report_names_keep_newest_as_0001_and_preserve_unrelated_files(self):
        with tempfile.TemporaryDirectory() as td:
            output=Path(td)/"reports"; output.mkdir()
            unrelated=output/"meine_notizen.zip"; unrelated.write_bytes(b"private")
            paths=[]
            for session_id in ("erste_20200101_120000","zweite_20200101_130000"):
                session=Path(td)/session_id; session.mkdir()
                (session/"manifest.json").write_text(json.dumps({"session_id":session_id}),encoding="utf-8")
                paths.append(Path(build_support_bundle(session,app_version="1.14.7",output_dir=output).path))
            reports=sorted(path.name for path in output.glob("*JoLightAI_Testbericht_*.zip"))
            self.assertEqual(len(reports),2)
            self.assertTrue(reports[0].startswith("0001__"))
            self.assertIn("zweite_20200101_130000",reports[0])
            self.assertTrue(reports[1].startswith("0002__"))
            self.assertIn("erste_20200101_120000",reports[1])
            self.assertEqual(unrelated.read_bytes(),b"private")
            self.assertFalse(paths[0].exists())
            self.assertTrue(paths[1].exists())


if __name__=="__main__":unittest.main()
