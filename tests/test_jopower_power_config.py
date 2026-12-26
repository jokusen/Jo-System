import copy
import json
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path
from JoPower.power_config import JoPowerConfigError, load_jopower_config, preview

def example():
    return {"format_version":1,"enabled":True,"automatic_power_control":False,
            "automatic_reenable_after_outage":False,
            "devices":[{"device_id":"example-meter","backend":"shelly_gen2plus_http",
                        "base_url":"http://127.0.0.1:8080","switch_ids":[0,1]}],
            "channels":[{"channel_id":"shelly:example-meter:switch:0",
                         "name":"Example","device_id":"example-meter","switch_id":0,
                         "boot_s":90,"cooldown_s":10,"automatic_switching":False,
                         "fixtures":["fixture-a"]}]}

class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"config.json"

    def load(self, payload):
        self.path.write_text(json.dumps(payload),encoding="utf-8")
        return load_jopower_config(self.path)

    def test_valid_existing_config(self):
        cfg=self.load(example())
        self.assertEqual(cfg.channels[0].fixtures,("fixture-a",))
        self.assertEqual(cfg.devices[0].switch_ids,(0,1))

    def test_existing_graph_constraints(self):
        for key,val in (("switch_id",2),("channel_id","wrong"),("automatic_switching",True)):
            with self.subTest(key=key):
                src=example()
                src["channels"][0][key]=val
                with self.assertRaises(JoPowerConfigError):
                    self.load(src)
        src=example()
        c=copy.deepcopy(src["channels"][0])
        c.update(switch_id=1,channel_id="shelly:example-meter:switch:1")
        src["channels"].append(c)
        with self.assertRaises(JoPowerConfigError):
            self.load(src)

    def test_version_boolean_and_float_rejected(self):
        for value in (True,1.0):
            src=example(); src["format_version"]=value
            with self.assertRaises(JoPowerConfigError):
                self.load(src)

    def test_nonfinite_delays_rejected(self):
        for value in (float("nan"),float("inf"),10**500):
            src=example(); src["channels"][0]["boot_s"]=value
            with self.assertRaises(JoPowerConfigError):
                self.load(src)

    def test_non_origin_urls_rejected(self):
        for url in ("http://example.local/path","http://example.local?token=secret",
                    "http://example.local#fragment","http://a:0","http://a:65536",
                    "http://user:secret@example.local","http://exa mple.local"):
            with self.subTest(url=url):
                src=example(); src["devices"][0]["base_url"]=url
                with self.assertRaises(JoPowerConfigError):
                    self.load(src)

    def test_unknown_fields_duplicate_keys_rejected(self):
        src=example(); src["devices"][0]["password"]="not-a-real-password"
        with self.assertRaises(JoPowerConfigError):
            self.load(src)
        self.path.write_text(json.dumps(example()).replace('"format_version": 1','"format_version": 0, "format_version": 1'),encoding="utf-8")
        with self.assertRaises(JoPowerConfigError):
            load_jopower_config(self.path)

    def test_alias_endpoint_rejected(self):
        src=example()
        other=copy.deepcopy(src["devices"][0]);other.update(device_id="other",base_url="http://127.0.0.1:8080/")
        src["devices"].append(other)
        with self.assertRaises(JoPowerConfigError):
            self.load(src)

    def test_automatic_control_and_outage_are_not_allowed_in_read_only_preview(self):
        for k in ("automatic_power_control","automatic_reenable_after_outage"):
            src=example(); src[k]=True
            with self.assertRaises(JoPowerConfigError):
                self.load(src)

    def test_preview_counts_direct_reader_compatibility_without_identity(self):
        src=example()
        c=copy.deepcopy(src["channels"][0])
        c.update(channel_id="shelly:another:switch:0",device_id="another",fixtures=[])
        src["channels"].append(c)
        d=copy.deepcopy(src["devices"][0])
        d.update(device_id="another",base_url="http://example.local")
        src["devices"].append(d)
        self.load(src)
        result=preview(self.path)
        self.assertEqual(result["channels_with_supported_address"],1)
        self.assertEqual(result["unassigned_switches"],2)
        self.assertEqual(result["fixture_assignments"],1)
        self.assertFalse(result["execution_authorized"])
        self.assertFalse(result["device_identity_verified"])
        self.assertNotIn("example-meter",json.dumps(result))
        output=subprocess.run([sys.executable,"-B","-m","JoPower.power_config",str(self.path)],capture_output=True,check=True)
        self.assertEqual(json.loads(output.stdout),result)


if __name__=="__main__":
    unittest.main()
