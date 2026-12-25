import json
import tempfile
import unittest
from pathlib import Path
from JoLight.fixture_import import import_qxf

def fixture(mode='<Channel Number="0">Dimmer</Channel>', extra='', cap='<Capability Min="0" Max="255">Dimmer</Capability>'):
    return f'<FixtureDefinition><Manufacturer>Example</Manufacturer><Model>Virtual</Model><Type>Dimmer</Type><Channel Name="Dimmer" Preset="IntensityDimmer"><Group>Intensity</Group>{cap}</Channel>{extra}<Mode Name="One">{mode}</Mode></FixtureDefinition>'

class QxfImportTests(unittest.TestCase):
    def parse(self, xml):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'example.qxf'
            p.write_text(xml, encoding='utf-8')
            return import_qxf(str(p))
    def test_preview_not_enabled(self):
        row=self.parse(fixture())[0].as_json()
        self.assertFalse(row['enabled'])
        self.assertEqual(row['schema'], 'jolight-qxf-preview/v1')
        self.assertFalse(row['hardware_verified'])
        self.assertEqual(row['mapping'][0]['kind'], 'dimmer')
        self.assertNotIn('safe_value',row['mapping'][0])
    def test_ambiguous_offsets(self):
        for mode in ('<Channel Number="512">Dimmer</Channel>', '<Channel Number="0">Dimmer</Channel><Channel Number="0">Dimmer</Channel>', '<Channel Number="-1">Dimmer</Channel>', '<Channel Number="2">Dimmer</Channel>', '<Channel>Dimmer</Channel>'):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.parse(fixture(mode))
    def test_duplicate_definition(self):
        with self.assertRaises(ValueError):
            self.parse(fixture(extra='<Channel Name="Dimmer"/>'))
    def test_invalid_ranges(self):
        for cap in ('<Capability Min="256" Max="255">Dimmer</Capability>', '<Capability Min="x" Max="255"/>', '<Capability Max="255"/>'):
            with self.subTest(cap=cap), self.assertRaises(ValueError):
                self.parse(fixture(cap=cap))
    def test_xml_entities_and_wrong_root(self):
        for xml in ('<!DOCTYPE FixtureDefinition [<!ENTITY x "x">]>'+fixture(), '<Other>'+fixture()+'</Other>'):
            with self.subTest(xml=xml), self.assertRaises(ValueError):
                self.parse(xml)
    def test_inert_declaration_and_namespace(self):
        xml='<!DOCTYPE FixtureDefinition>'+fixture().replace('<FixtureDefinition>', '<FixtureDefinition xmlns="http://www.qlcplus.org/FixtureDefinition">')
        self.assertEqual(self.parse(xml)[0].channels, 1)
    def test_external_dtd_rejected(self):
        with self.assertRaises(ValueError):
            self.parse('<!DOCTYPE FixtureDefinition SYSTEM "file:///example.dtd">'+fixture())
    def test_unknown_reference(self):
        row=self.parse(fixture('<Channel Number="0">Unknown</Channel>'))[0].as_json()
        self.assertTrue(row['warnings'])
        self.assertTrue(row['mapping'][0]['params']['unsupported'])
        self.assertFalse(row['enabled'])
    def test_oversize(self):
        with self.assertRaises(ValueError):
            self.parse(fixture(extra=' '*(1024*1024)))
    def test_nonfinite_focus(self):
        with self.assertRaises(ValueError):
            self.parse(fixture(extra='<Physical><Focus PanMax="inf"/></Physical>'))

    def test_speed_before_generic_position(self):
        for name in ("Pan Tilt Speed", "Pan/Tilt Speed"):
            xml=fixture().replace('Name="Dimmer" Preset="IntensityDimmer"', f'Name="{name}"').replace('>Dimmer</Channel>', f'>{name}</Channel>')
            row=self.parse(xml)[0].as_json()
            self.assertEqual(row['mapping'][0]['kind'], 'move_speed_fastslow')
            self.assertEqual(row['capabilities'], ['position.speed'])
    def test_per_mode_focus(self):
        xml=fixture().replace('<Mode Name="One">','<Physical><Focus PanMax="180" TiltMax="90"/></Physical><Mode Name="One">').replace('</FixtureDefinition>', '<Mode Name="Two"><Physical><Focus PanMax="540"/></Physical><Channel Number="0">Dimmer</Channel></Mode></FixtureDefinition>')
        one,two=self.parse(xml)
        self.assertEqual(one.metadata, {'pan_degrees':180.,'tilt_degrees':90.})
        self.assertEqual(two.metadata, {'pan_degrees':540.,'tilt_degrees':90.})
        with self.assertRaises(ValueError):
            self.parse(xml.replace('PanMax="540"', 'PanMax="inf"'))
