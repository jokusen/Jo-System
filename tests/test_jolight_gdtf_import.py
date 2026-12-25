import tempfile
import unittest
import zipfile
import warnings
from pathlib import Path
from JoLight.fixture_import import import_gdtf

def channel(offset="1", attr="Dimmer", extra="", break_no="1"):
    return f'<DMXChannel Offset="{offset}" DMXBreak="{break_no}"><LogicalChannel Attribute="{attr}"><ChannelFunction Attribute="{attr}"/>{extra}</LogicalChannel></DMXChannel>'

def fixture(channels, extra=""):
    return '<GDTF DataVersion="1.2"><FixtureType Manufacturer="Example" Name="Virtual">'+extra+'<DMXModes><DMXMode Name="One"><DMXChannels>'+channels+'</DMXChannels></DMXMode></DMXModes></FixtureType></GDTF>'

class GdtfImportTests(unittest.TestCase):
    def parse(self, xml, names=("description.xml",)):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'example.gdtf'
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(p, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                    for name in names:
                        z.writestr(name,xml)
                    z.writestr('models/unused.txt','not extracted')
            return import_gdtf(str(p))
    def test_preview_and_fine_bytes(self):
        row=self.parse(fixture(channel("1,2","Pan")+channel("3","Dimmer")))[0].as_json()
        self.assertEqual(row['schema'],'jolight-gdtf-preview/v1')
        self.assertFalse(row['enabled'])
        self.assertFalse(row['hardware_verified'])
        self.assertEqual([x['kind'] for x in row['mapping']],['pan','pan_fine','dimmer'])
        self.assertTrue(all('safe_value' not in x for x in row['mapping']))
    def test_bad_offsets_and_breaks(self):
        for ch in [channel("0"),channel("513"),channel("1,x"),channel("1,1"),channel("1")+channel("1"),channel("1",break_no="2"),channel("1",break_no="Overwrite")]:
            with self.subTest(ch=ch), self.assertRaises(ValueError):
                self.parse(fixture(ch))
    def test_explicit_unused_offsets_and_extra_bytes(self):
        row=self.parse(fixture(channel("1,2,4","Dimmer")))[0].as_json()
        self.assertEqual(row['channels'],4)
        self.assertEqual(row['metadata']['unassigned_offsets'],[3])
        self.assertEqual([x['number'] for x in row['mapping']],[1,2,4])
        self.assertEqual(row['mapping'][1]['kind'],'constant')
        self.assertTrue(row['mapping'][2]['params']['unsupported'])
    def test_virtual_and_multi_function(self):
        row=self.parse(fixture(channel("1","Dimmer",'<ChannelFunction Attribute="Shutter1"/>')+channel("None","Pan")))[0].as_json()
        self.assertEqual(row['mapping'][0]['kind'],'constant')
        self.assertEqual(row['metadata']['virtual_channels'],1)
        self.assertNotIn('dimmer',row['capabilities'])
        self.assertTrue(row['warnings'])
    def test_archive_ambiguity(self):
        for names in [("description.xml","description.xml"),("other/description.xml",),("description.xml","DESCRIPTION.XML")]:
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.parse(fixture(channel()),names)
    def test_invalid_xml(self):
        for xml in ["<!DOCTYPE GDTF [<!ENTITY x 'test'>]>"+fixture(channel()),fixture(channel(),'<Geometries><GeometryReference Name="Copy"/></Geometries>'),'<Wrong>'+fixture(channel())+'</Wrong>']:
            with self.subTest(xml=xml),self.assertRaises(ValueError):
                self.parse(xml)
    def test_size_bound(self):
        with self.assertRaises(ValueError):
            self.parse(fixture(channel(), ' '*(1024*1024)))
    def test_speed_not_position(self):
        row=self.parse(fixture(channel("1","PanTiltSpeed")))[0].as_json()
        self.assertNotEqual(row['mapping'][0]['kind'],'pan')
        self.assertNotIn('position.pan',row['capabilities'])
