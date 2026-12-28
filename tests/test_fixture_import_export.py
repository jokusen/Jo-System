import json
import os
import stat
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from dataclasses import replace

from JoLight import fixture_import as fi
from JoLight.generic_profiles import load_generic_profiles


class FixtureExportTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        self.source=self.root/"fixture.json"
        self.data=dict(enabled=True,key="virtual_rgb",name="Fictional <script> fixture",
                    channels=2,capabilities=["dimmer","color.rgb"],
                    mapping=[dict(number=1,kind="dimmer",safe_value=3),
                             dict(number=2,kind="red")])

    def write(self):
        self.source.write_text(json.dumps(self.data))

    def test_native_json_import_is_disabled_and_never_adopts_claimed_safe_value(self):
        self.write()
        row=fi.import_fixture_file(self.source)[0].as_json()
        self.assertFalse(row["enabled"])
        self.assertFalse(row["hardware_verified"])
        self.assertEqual(row["schema"],"jolight-jolight-json-preview/v1")
        self.assertEqual(row["mapping"][0]["unverified_default"],3)
        self.assertNotIn("safe_value",row["mapping"][0])
        self.assertEqual(row["source"]["file"],self.source.name)

    def test_invalid_key_or_mapping_rejected(self):
        for key in ("../escape","a/b","CON","com1","a"*200):
            self.data["key"]=key
            self.write()
            with self.assertRaises(ValueError):fi.import_fixture_file(self.source)
        self.data["key"]="virtual_rgb"
        for bad in (True,0,3,"1"):
            self.data["mapping"][0]["number"]=bad
            self.write()
            with self.assertRaises(ValueError):fi.import_fixture_file(self.source)

    def test_duplicate_offset_and_conflicting_defaults(self):
        self.data["mapping"][1]["number"]=1
        self.write()
        with self.assertRaises(ValueError):fi.import_fixture_file(self.source)
        self.data["mapping"][1]["number"]=2
        self.data["mapping"][0]["unverified_default"]=4
        self.write()
        with self.assertRaises(ValueError):fi.import_fixture_file(self.source)

    def test_export_is_exclusive_never_overwrites(self):
        self.write()
        profile=fi.import_fixture_file(self.source)[0]
        dest=self.root/"review"
        files=fi.write_imported_profiles([profile],dest)
        row=json.loads(Path(files[0]).read_text())
        self.assertEqual(row,profile.as_json())
        reimported=fi.import_fixture_file(files[0])[0]
        self.assertEqual(reimported.mapping,profile.mapping)
        with self.assertRaises(FileExistsError):fi.write_imported_profiles([profile],dest)
        self.assertEqual(json.loads(Path(files[0]).read_text()),row)
        other=self.root/"unsafe"
        with self.assertRaises(ValueError):fi.write_imported_profiles([replace(profile,key="../escape")],other)
        self.assertFalse(other.exists())

    def test_two_qxf_modes_cli_exports_and_html(self):
        qxf=self.root/"fixture.qxf"
        qxf.write_text('''<FixtureDefinition><Manufacturer>Example</Manufacturer>
        <Model>Fictional &lt;script&gt;</Model><Channel Name="Dimmer" Preset="IntensityDimmer">
        <Group>Intensity</Group><Capability Min="0" Max="255">Dimmer</Capability></Channel>
        <Mode Name="One"><Channel Number="0">Dimmer</Channel></Mode>
        <Mode Name="Two"><Channel Number="0">Dimmer</Channel></Mode></FixtureDefinition>''')
        output=self.root/"review"
        html=self.root/"review.html"
        r=subprocess.run([sys.executable,"-B","-m","JoLight.fixture_import",str(qxf),
            "--export-dir",str(output),"--html-output",str(html)],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(len(list(output.glob("*.json"))),2)
        self.assertTrue(all(not json.loads(p.read_text())["enabled"] for p in output.glob("*.json")))
        rendered=html.read_text()
        self.assertNotIn("<script>",rendered)
        self.assertIn("&lt;script&gt;",rendered)
        self.assertIn("Ungeprüft",rendered)
        self.assertNotIn(str(self.root),rendered)

    def test_preview_schema_cannot_be_loaded_by_toggling_enabled(self):
        self.write()
        candidate=fi.import_fixture_file(self.source)[0].as_json()
        candidate["enabled"]=True
        dest=self.root/"profiles"
        dest.mkdir()
        (dest/"candidate.json").write_text(json.dumps(candidate))
        regular=dict(self.data,key="legitimate_existing")
        (dest/"existing.json").write_text(json.dumps(regular))
        self.assertEqual(set(load_generic_profiles(str(dest))),{"legitimate_existing"})
        candidate.pop("hardware_verified")
        (dest/"candidate.json").write_text(json.dumps(candidate))
        self.assertEqual(set(load_generic_profiles(str(dest))),{"legitimate_existing"})
        regular["enabled"]="false"
        (dest/"existing.json").write_text(json.dumps(regular))
        self.assertEqual(load_generic_profiles(str(dest)),{})

    def test_unknown_channel_and_unassigned_offsets_remain_visible(self):
        self.data["channels"]=3
        self.data["mapping"][1]["kind"]="unknown_movement"
        self.write()
        profile=fi.import_fixture_file(self.source)[0]
        self.assertTrue(profile.warnings)
        self.assertEqual(profile.metadata["unassigned_offsets"],[3])
        self.assertTrue(profile.mapping[1]["params"]["unsupported"])

    def test_html_report_refuses_overwrite(self):
        self.write()
        profile=fi.import_fixture_file(self.source)[0]
        dest=self.root/"report.html"
        fi.write_import_report([profile],dest)
        before=dest.read_bytes()
        with self.assertRaises(FileExistsError):fi.write_import_report([profile],dest)
        self.assertEqual(dest.read_bytes(),before)

    def test_gdtf_export_preserves_sparse_offsets_and_reimport(self):
        path=self.root/"virtual.gdtf"
        xml="""<GDTF><FixtureType Manufacturer="Example" Name="Virtual"><DMXModes>
        <DMXMode Name="One"><DMXChannels><DMXChannel Offset="1,2"><LogicalChannel Attribute="Pan">
        <ChannelFunction Attribute="Pan"/></LogicalChannel></DMXChannel>
        <DMXChannel Offset="4"><LogicalChannel Attribute="Dimmer"><ChannelFunction Attribute="Dimmer"/>
        </LogicalChannel></DMXChannel></DMXChannels></DMXMode></DMXModes></FixtureType></GDTF>"""
        with zipfile.ZipFile(path,"w") as archive:
            archive.writestr("description.xml",xml)
            archive.writestr("models/unused.txt","do not extract")
        profiles=fi.import_fixture_file(path)
        files=fi.write_imported_profiles(profiles,self.root/"gdtf-review")
        r=fi.import_fixture_file(files[0])[0]
        self.assertEqual([x["number"] for x in r.mapping],[1,2,4])
        self.assertEqual(r.metadata["unassigned_offsets"],[3])
        self.assertFalse(r.as_json()["hardware_verified"])
        self.assertEqual(len(list((self.root/"gdtf-review").iterdir())),1)

    def test_multiline_qxf_capability_roundtrip(self):
        qxf=self.root/"multiline.qxf"
        qxf.write_text('<FixtureDefinition><Manufacturer>Example</Manufacturer><Model>Virtual</Model>'
          '<Channel Name="Dimmer" Preset="IntensityDimmer"><Group>Intensity</Group>'
          '<Capability Min="0" Max="255">Dimmer\n0–100%\tlinear</Capability></Channel>'
          '<Mode Name="One"><Channel Number="0">Dimmer</Channel></Mode></FixtureDefinition>')
        profile=fi.import_fixture_file(qxf)[0]
        paths=fi.write_imported_profiles([profile],self.root/"multiline-review")
        imported=fi.import_fixture_file(paths[0])[0]
        self.assertEqual(imported.mapping,profile.mapping)
        self.assertEqual(imported.mapping[0]["source_ranges"][0]["label"],"Dimmer\n0–100%\tlinear")

    @unittest.skipUnless(os.name=="posix","POSIX permissions")
    def test_standalone_exports_have_private_permissions(self):
        self.write()
        profile=fi.import_fixture_file(self.source)[0]
        dest=self.root/"public-directory"
        dest.mkdir(mode=0o755)
        old=os.umask(0o022)
        try:
            report=fi.write_import_report([profile],dest/"report.html")
            preview=fi.write_imported_profile(profile,dest)
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(report.stat().st_mode),0o600)
        self.assertEqual(stat.S_IMODE(preview.stat().st_mode),0o600)
