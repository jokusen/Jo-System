"""Original coordinated local preflight; all hardware providers are mocked."""
import time
from dataclasses import replace
import unittest
from unittest.mock import patch, MagicMock
from JoLight import lab_local_preflight as preflight
from JoLight.fixtures import FixturePatch,PROFILES
from JoLight.lab_device_readiness import AtticFixtureRange,verify_attic_dmx_ranges,ReadinessDenied,ShellyOffEvidence
from JoLight.lab_camera_capture_preflight import CameraCaptureEvidence
from JoLight.test_models import (TestProfile,FixtureSelection,CameraRequirements,
                                 OutputRequirements,SafetyRequirements,TestSelection)
from JoLight.test_services import ServiceHealth
from JoLight import power
from JoPower.lifecycle_simulation import PowerState
from JoPower.shelly_switch import PowerMeasurement


def rig():
    profile=TestProfile("jolight.test-profile/v1","attic-rig",1,
                        FixtureSelection("all",("hz200_2",)),
                        CameraRequirements(("calcam","kicam_left","kicam_right")),
                        OutputRequirements("configured",1),
                        SafetyRequirements(10,0),"none",TestSelection())
    patches=[FixturePatch(name,kind,address) for name,kind,address in
             (("s","spotone_11",1),("w","washq_14",12),("c","crownfx_22",26),
              ("f","superfly_5",48),("h","hz200_2",53))]
    return profile,patches


def inspect(*,profile=None,patches=None,**kwargs):
    p,values=rig()
    return {entry.name:entry for entry in preflight.inspect_attic_local(
        profile or p,patches or values,shelly_host=kwargs.pop("shelly_host",None),
        shelly_device_id=kwargs.pop("shelly_device_id",None),**kwargs)}


class LocalPreflightTests(unittest.TestCase):
    def test_exact_static_rig_and_manual_hazer_without_io(self):
        with patch.object(preflight,"ReadOnlyShellyObserver",side_effect=AssertionError),patch.object(preflight,"CalCamReader",side_effect=AssertionError),patch.object(preflight,"inspect_passive_dmx_usb",side_effect=AssertionError):
            reports=inspect()
        self.assertTrue(reports["attic_dmx_patch"].ready)
        self.assertFalse(reports["output_authorization"].ready)
        self.assertFalse(reports["local_camera_frames"].ready)
        self.assertFalse(reports["local_shelly_off"].ready)

    def test_hazer_or_address_change_blocks_static_rig(self):
        p,values=rig()
        values[-1]=replace(values[-1],address=54)
        result=inspect(profile=p,patches=values)
        self.assertFalse(result["attic_dmx_patch"].ready)
        self.assertFalse(result["output_authorization"].ready)

    def test_original_ranges_require_exact_four_profiles(self):
        ranges=[AtticFixtureRange("spotone_11",1,11),AtticFixtureRange("washq_14",12,14),
                AtticFixtureRange("crownfx_22",26,22),AtticFixtureRange("superfly_5",48,5)]
        self.assertEqual(verify_attic_dmx_ranges(ranges),(1,52))
        with self.assertRaises(ReadinessDenied):
            verify_attic_dmx_ranges(ranges+[AtticFixtureRange("hz200_2",53,2)])

    def test_momentary_off_does_not_prove_isolation_or_output_authority(self):
        provider=MagicMock()
        provider.confirm_off.return_value=ShellyOffEvidence("synthetic",True,.2,time.monotonic())
        with patch.object(preflight,"ReadOnlyShellyObserver",return_value=provider) as observer:
            result=inspect(shelly_host="192.168.50.10",shelly_device_id="synthetic")
        observer.assert_called_once_with("192.168.50.10","synthetic")
        self.assertTrue(result["local_shelly_off"].ready)
        self.assertFalse(result["local_shelly_off"].details["electrical_isolation_proven"])
        self.assertFalse(result["output_authorization"].ready)
        self.assertNotIn("synthetic",repr(result))

    def test_missing_camera_endpoints_never_open_cameras(self):
        with patch.object(preflight,"CalCamReader",side_effect=AssertionError):
            result=inspect(inspect_cameras=True,calcam_host="192.168.50.1",kicam_left_id="virtual-left",
                           kicam_right_id="virtual-right")
        self.assertFalse(result["local_camera_frames"].ready)
        self.assertEqual(result["local_camera_frames"].state,"EXPLICIT_CAMERA_ENDPOINTS_REQUIRED")

    def test_three_camera_receipts_are_sanitized_and_unauthorized(self):
        now=time.monotonic()
        samples=(CameraCaptureEvidence("calcam",None,150,now,True,"http_snapshot"),
                 CameraCaptureEvidence("kicam_left","virtual-left",200,now,True,"gateway_snapshot"),
                 CameraCaptureEvidence("kicam_right","virtual-right",200,now,True,"gateway_snapshot"))
        fake=MagicMock()
        fake.capture.return_value=samples
        with patch.object(preflight,"CalCamReader") as cal,patch.object(preflight,"KiCamNetworkTransport") as ki,patch.object(preflight,"CameraInspection",return_value=fake):
            result=inspect(inspect_cameras=True,calcam_host="192.168.50.1",kicam_left_id="virtual-left",
                           kicam_right_id="virtual-right",kicam_left_url="http://192.168.50.2",
                           kicam_right_url="http://192.168.50.3")
        cal.assert_called_once()
        self.assertEqual(ki.call_count,2)
        self.assertTrue(result["local_camera_frames"].ready)
        self.assertFalse(result["local_camera_calibration"].ready)
        self.assertFalse(result["output_authorization"].ready)
        self.assertNotIn("virtual-left",repr(result))
        self.assertNotIn("192.168.",repr(result))

    def test_passive_usb_descriptor_does_not_authorize_output(self):
        dummy=ServiceHealth("local_dmx_usb_candidate","FTDI_UART_CANDIDATE_PRESENT",True,
                            {"serial_port_opened":False})
        with patch.object(preflight,"inspect_passive_dmx_usb",return_value=dummy):
            result=inspect(inspect_dmx_usb=True,dmx_usb_serial="virtual-serial")
        self.assertTrue(result["local_dmx_usb_candidate"].ready)
        self.assertFalse(result["output_authorization"].ready)

    def test_public_power_interface_reuses_jopower(self):
        self.assertIs(power.PowerState,PowerState)
        self.assertIs(power.PowerMeasurement,PowerMeasurement)
        with self.assertRaises(power.PowerUnavailableError):
            power.require_real_jopower(True)
        self.assertIsNone(power.require_real_jopower(False))

    def test_inspection_flags_must_be_boolean(self):
        with patch.object(preflight,"CalCamReader",side_effect=AssertionError):
            with self.assertRaises(ValueError):
                inspect(inspect_cameras="false")

    def test_duplicate_normalized_endpoints_never_construct_adapters(self):
        with patch.object(preflight,"CalCamReader",side_effect=AssertionError):
            result=inspect(inspect_cameras=True,calcam_host="192.168.50.1",kicam_left_id="virtual-left",
                           kicam_right_id="virtual-right",kicam_left_url="http://192.168.50.2/",
                           kicam_right_url="http://192.168.50.2")
        self.assertFalse(result["local_camera_frames"].ready)

    def test_explicit_real_cli_preflight_reports_observations_but_stays_blocked(self):
        import json
        tempfile=__import__("tempfile")
        from pathlib import Path
        from dataclasses import asdict
        from JoLight import test_cli
        profile,patches=rig()
        with tempfile.TemporaryDirectory() as td:
            a,b=Path(td)/"profile.json",Path(td)/"patch.json"
            raw=asdict(profile)
            raw["power"]={"backend":raw.pop("power_backend")}
            a.write_text(json.dumps(raw))
            b.write_text(json.dumps({"fixtures":[asdict(p) for p in patches]}))
            provider=MagicMock()
            provider.confirm_off.return_value=ShellyOffEvidence("virtual",True,0.0,time.monotonic())
            with patch.object(preflight,"ReadOnlyShellyObserver",return_value=provider):
                result=test_cli._preflight("attic-rig",real=True,inspect_local=True,
                                           profile_file=str(a),patch_file=str(b),
                                           shelly_host="192.168.50.10",shelly_device_id="virtual")
            self.assertFalse(result["ok"])
            self.assertFalse(result["data"]["real_hardware_ready"])
            self.assertEqual(result["data"]["io_mode"],"local_observation_only")
            health={item["name"]:item for item in result["data"]["health"]}
            self.assertTrue(health["local_shelly_off"]["ready"])
            self.assertTrue(health["attic_dmx_patch"]["ready"])
            self.assertFalse(health["output_authorization"]["ready"])

    def test_explicit_files_cannot_enable_real_io_without_mode(self):
        from JoLight import test_cli
        with patch.object(preflight,"load_local_inspection_config",side_effect=AssertionError):
            with self.assertRaises(ValueError):
                test_cli._preflight("attic-rig",profile_file="x",patch_file="y")

    def test_cli_routes_explicit_files_and_endpoints_only_in_real_inspection(self):
        import contextlib,io
        from JoLight import test_cli
        payload={"ok":False,"state":"blocked","errors":["REAL_HARDWARE_AUTH_REQUIRED"],"command":"preflight"}
        args=["preflight","--profile","attic-rig","--real","--inspect-local",
              "--profile-file","private-profile.json","--patch-file","private-patch.json",
              "--inspect-cameras","--calcam-host","192.168.50.1",
              "--kicam-left-id","virtual-left","--kicam-right-id","virtual-right",
              "--kicam-left-url","http://192.168.50.2","--kicam-right-url","http://192.168.50.3","--json"]
        with patch.object(test_cli,"_preflight",return_value=payload) as handler,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(test_cli.main(args),3)
            self.assertEqual(handler.call_args.kwargs["profile_file"],"private-profile.json")
            self.assertTrue(handler.call_args.kwargs["inspect_local"])
            self.assertEqual(handler.call_args.kwargs["kicam_left_url"],"http://192.168.50.2")
        with patch.object(test_cli,"_preflight",side_effect=AssertionError),contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(test_cli.main([a for a in args if a!="--real"]),3)
