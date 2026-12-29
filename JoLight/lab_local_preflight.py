"""Optional, read-only four-fixture preflight for the existing Lab-Control CLI.

This module NEVER approves a hardware session and NEVER calls any hardware
writer. Its successful *individual* observations are not a physical
start permission. Individual camera observations are not physical output authorization.
"""
from __future__ import annotations

import time
from pathlib import Path
from .test_profiles import parse_test_profile
from .test_reporting import decode_report_json
from .support_bundle import bounded_local_bytes
from .setup_model import SetupDocument
from .fixtures import FixturePatch, PROFILES
from .lab_four_fixture_frame import FourFixtureFrameCompiler, FourFixtureFrameDenied
from .calcam_http import CalCamReader
from .kicam_transport import KiCamNetworkTransport
from .jocam_endpoints import _normalize_url
from .lab_camera_capture_preflight import CameraInspection, CameraInspectionDenied, summarize_camera_capture
from .lab_device_readiness import (
    AtticFixtureRange, ReadinessDenied, ReadOnlyShellyObserver,
    verify_attic_dmx_ranges,
)
from .test_models import TestProfile
from .test_services import ServiceHealth
from .lab_passive_dmx_usb import inspect_passive_dmx_usb


def load_local_inspection_config(profile_file: Path|str,patch_file: Path|str):
    """Read chosen local files without loading ambient fixture overrides."""
    profile=parse_test_profile(decode_report_json(bounded_local_bytes(Path(profile_file),64*1024)))
    raw=decode_report_json(bounded_local_bytes(Path(patch_file),1024*1024))
    document=SetupDocument(raw,{})
    return profile,document._patches(raw["fixtures"])


def inspect_attic_local(
    profile: TestProfile,
    patches: list[FixturePatch],
    *,
    shelly_host: str | None,
    shelly_device_id: str | None,
    inspect_cameras: bool = False,
    calcam_host: str | None = None,
    kicam_left_id: str | None = None,
    kicam_right_id: str | None = None,
    inspect_dmx_usb: bool = False,
    dmx_usb_serial: str | None = None,
    kicam_left_url: str | None = None,
    kicam_right_url: str | None = None,
) -> tuple[ServiceHealth, ...]:
    """Collect only opt-in, non-switching observations; fail closed by default."""
    if type(inspect_cameras) is not bool or type(inspect_dmx_usb) is not bool:
        raise ValueError("explicit boolean inspection flags required")
    reports: list[ServiceHealth] = []
    try:
        if (type(profile) is not TestProfile or profile.profile_id != "attic-rig" or profile.output.universe != 1 or profile.output.require_central_output is not True
                or profile.fixtures.include != "all"
                or tuple(profile.fixtures.exclude_profiles) != ("hz200_2",)):
            raise ReadinessDenied("ATTIC_PROFILE_AND_HAZER_EXCLUSION_REQUIRED")
        # Verify the original canonical profile implementations and non-overlap.
        FourFixtureFrameCompiler(patches)
        # Excluding the Hazer from scans is not enough: reject *any* patch
        # drift that might place it inside our test output range.
        hazers = [patch for patch in patches if patch.profile == "hz200_2"]
        if (len(hazers) != 1 or hazers[0].address != 53
                or hazers[0].universe != 1):
            raise ReadinessDenied("ATTIC_HAZER_ISOLATION_NOT_CONFIRMED")
        if any(patch.universe != 1 for patch in patches if patch.enabled):
            raise ReadinessDenied("ATTIC_UNIVERSE_MISMATCH")
        selected = [
            AtticFixtureRange(
                patch.profile, patch.address, PROFILES[patch.profile].channels
            )
            for patch in patches if patch.enabled and patch.profile != "hz200_2"
        ]
        verify_attic_dmx_ranges(tuple(selected))
        reports.append(ServiceHealth(
            "attic_dmx_patch", "ATTIC_DMX_PATCH_VALIDATED", True,
            {"universe": 1, "first_channel": 1, "last_channel": 52,
             "verification": "configuration_only"},
        ))
    except (ReadinessDenied, FourFixtureFrameDenied, KeyError, ValueError, TypeError):
        reports.append(ServiceHealth(
            "attic_dmx_patch", "ATTIC_DMX_PATCH_UNVERIFIED", False,
            {"verification": "failed", "required": "attic CH1-52 without hazer"},
        ))

    if not shelly_host or not shelly_device_id:
        reports.append(ServiceHealth(
            "local_shelly_off", "SHELLY_IDENTITY_AND_HOST_REQUIRED", False,
            {"verification": "not_performed"},
        ))
    else:
        try:
            evidence = ReadOnlyShellyObserver(
                shelly_host, shelly_device_id
            ).confirm_off()
            reports.append(ServiceHealth(
                "local_shelly_off", "SHELLY_OFF_OBSERVED", True,
                {"verification": "momentary_read_only",
                 "reported_switch_off": evidence.output_off,
                 "reported_power_w": evidence.active_power_w,
                 "electrical_isolation_proven": False,
                 "device_identity_authenticated": False},
            ))
        except (ReadinessDenied, OSError):
            reports.append(ServiceHealth(
                "local_shelly_off", "SHELLY_OFF_NOT_VERIFIED", False,
                {"verification": "failed"},
            ))

    if inspect_cameras:
        if not all((calcam_host,kicam_left_id,kicam_right_id,kicam_left_url,kicam_right_url)):
            reports.append(ServiceHealth("local_camera_frames","EXPLICIT_CAMERA_ENDPOINTS_REQUIRED",False,
                                         {"verification":"not_performed"}))
        elif kicam_left_id==kicam_right_id or kicam_left_url==kicam_right_url:
            reports.append(ServiceHealth("local_camera_frames","KICAM_IDENTITIES_NOT_DISTINCT",False,
                                         {"verification":"not_performed"}))
        else:
            left=right=None
            inspection=None
            try:
                # Connections are explicit numeric local endpoints; no discovery
                # or implicit transport fallback occurs in this preflight.
                left_url=_normalize_url(kicam_left_url)
                right_url=_normalize_url(kicam_right_url)
                if left_url==right_url:
                    raise CameraInspectionDenied("KICAM_ENDPOINTS_NOT_DISTINCT")
                camera=CalCamReader(calcam_host)
                left=KiCamNetworkTransport(left_url,kicam_left_id,"kicam_left")
                right=KiCamNetworkTransport(right_url,kicam_right_id,"kicam_right")
                inspection=CameraInspection(camera,left,right,kicam_left_id,kicam_right_id)
                samples=inspection.capture()
                reports.extend(summarize_camera_capture(samples,kicam_left_id,kicam_right_id,
                                                        now_monotonic=time.monotonic()))
            except (ValueError,TypeError,OSError,RuntimeError,CameraInspectionDenied):
                reports.append(ServiceHealth("local_camera_frames","CAMERA_PROBE_UNVERIFIED",False,
                                             {"verification":"failed","output_authorized":False}))
            finally:
                # After construction CameraInspection owns cleanup, including on timeout.
                if inspection is None:
                    for adapter in (left,right):
                        if adapter is not None:
                            try:
                                adapter.close()
                            except Exception:
                                pass
    else:
        reports.append(ServiceHealth(
            "local_camera_frames", "REAL_CAMERA_FRAMES_NOT_CAPTURED", False,
            {"verification": "not_performed",
             "required_roles": ["calcam", "kicam_left", "kicam_right"]},
        ))
    if inspect_dmx_usb:
        reports.append(inspect_passive_dmx_usb(dmx_usb_serial))
    reports.append(ServiceHealth("output_authorization","REAL_HARDWARE_AUTH_REQUIRED",False,
                                 {"verification":"not_performed","output_authorized":False}))
    return tuple(reports)
