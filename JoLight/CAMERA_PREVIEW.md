# JoLight camera acquisition adapters

The existing VisionLab camera entry points now have a public, explicit
acquisition path. This is the camera layer, **not** an installed or fully
ported desktop UI, lighting output, device identity verification or a physical
camera acceptance.

## Supported paths

- **USB/UVC:** `JoLight.vision.camera_available()`, `discover_cameras(limit)`
  and `open_camera(index, width, height)` preserve the original numeric camera
  interface and Windows backend order. Probing is explicit and each probe is
  released. Opening accepts only local integer indices, never arbitrary URLs.
- **CalCam:** `JoLight.calcam.open_calcam_camera(host)` connects to a selected
  local IPv4 device (or its explicit local HTTP status address). It reuses the
  existing bounded one-frame reader and JPEG parser for snapshot/MJPEG
  compatibility. The original OpenCV-style latest-frame interface is restored:
  `read()`, `read_fresh(after_frame_id=..., timeout=...)`, `frame_id`,
  `isOpened()`, `device_status()`, `diagnostics()`, `release()`.
  The original explicit `set_control(var, value)`, `enable_auto()` and
  `lock_measurement()` use fixed camera-only routes, strict domains and
  independent current sensor readback. A failed or uncertain control clears
  preview and blocks new images until a verified explicit recovery. A
  recovered camera requiring a fresh LOCK can be selected without silently
  performing that command. No Wi-Fi provisioning, reset or firmware write.
- **Sony:** `JoLight.sony_camera.open_sony_wifi_camera(endpoint, interface_ip)`
  opens one selected local Camera Remote API endpoint in an exclusively owned
  live-view session. It reuses the bounded Sony packet/client code and
  confirms `stopLiveview` on exit. Discovery and opening are separate;
  record-mode changes, recording and automatic reconnection are not performed.
  Check the device before reopening if cleanup cannot be confirmed.
- **ONVIF / RTSP:** `JoLight.network_camera.resolve_onvif_profiles(device, ...)`
  makes bounded explicit Device/Media/profile requests, using existing strict
  SOAP parsers. Foreign advertised Media/stream hosts are rejected before use.
  UsernameToken digest authentication is supported; HTTPS certificate checks
  are not disabled, HTTP Digest-only devices can require manual RTSP selection.
  `common_rtsp_candidates()` merely lists the original manual vendor candidate
  paths; they are never tried automatically.
  `open_rtsp_camera(uri)` requires a selected private IPv4 RTSP address and an
  OpenCV/FFmpeg backend with explicit open/read timeout parameters. No fallback
  to an unbounded backend, no process-wide FFmpeg setting changes, no automatic
  reconnect. Actual transport is chosen by the local FFmpeg backend (UDP
  override is not supported by this adapter).

The network workers hold only a recent bounded BGR frame in memory. Reads
return copies, stale frames and closed/paused sessions fail without covering
the gap with old images. Frame IDs identify software publication order, not
sensor exposure time. The shared JPEG path checks valid structure and
declared dimensions before decode, with explicit decoded frame size bounds.

## Local and physical verification

Install the existing camera dependencies for the chosen platform. Test the
public code without a camera:

```sh
python -m unittest discover -s tests -p 'test_camera_*preview*.py' -v
```

The tests use synthetic images, SDK stubs and mocked transports; no real camera
or credentials are required. The OpenCV synthetic encode/decode test runs
when OpenCV is installed. Real end-to-end testing must be performed separately
on explicitly selected devices, with lighting output off, a non-sensitive
scene, and verified cleanup. CalCam's v0.1 firmware is an unauthenticated
isolated-bench protocol: never expose it or these camera interfaces to the
Internet or untrusted networks. Only use trusted local camera devices.
ONVIF/RTSP and Sony preview are not cryptographically authenticated on
unencrypted local transports. RTSP credentials are never included in our
diagnostic summaries; native backend logs can contain addresses or credentials,
so do not share raw backend diagnostics.

The camera layer does not alter installed device settings or start any
background worker until an explicit open/control call. It does not activate the
desktop window, Spotify, DMX/Art-Net, training or persistent VisionStore writes.
