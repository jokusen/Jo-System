# JoLight CalCam Firmware

Firmware for the JoLight camera used by Vision Lab / Fixture Research.

## Security and intended use

**Experimental isolated bench only.** This version exposes unauthenticated HTTP camera images and controls, uses an open setup AP and transmits provisioning form data over unencrypted HTTP. Do not expose it on the Internet, a shared WLAN or an untrusted LAN. Use an isolated test network, synthetic/non-sensitive scenes and disposable lab credentials. Do not enter credentials for a private or production network. The public source contains no personal images, Wi-Fi credentials, device IDs or flash backups. No hardware is flashed by CI.

## v0.1 goal

Provide a small, stable and reversible camera firmware for the Seeed Studio XIAO ESP32-S3 Sense family that integrates with the existing JoLight CalCam client without changing JoLight's existing network API.

### Primary hardware profile

- MCU: ESP32-S3
- Board family: Seeed Studio XIAO ESP32-S3 Sense
- Current camera module: OV3660
- Older compatible module may be OV2640
- PSRAM required for normal streaming/research operation

The firmware MUST read and report the detected sensor PID at runtime. It must not silently claim OV3660 when a different sensor is attached.

### Official camera pin mapping for XIAO ESP32-S3 Sense

- XCLK: GPIO10
- D0..D7: GPIO15, GPIO17, GPIO18, GPIO16, GPIO14, GPIO12, GPIO11, GPIO48
- VSYNC: GPIO38
- HREF: GPIO47
- PCLK: GPIO13
- SCCB SDA: GPIO40
- SCCB SCL: GPIO39

## Toolchain

Initial v0.1 target: ESP-IDF v5.5.5.

Do not move to a different ESP-IDF major/minor version in v0.1 unless the change is justified in the PR and the full build still passes.

## Required JoLight compatibility

JoLight already expects:

- UDP discovery on port `38741`
- discovery request: `JOLIGHT_CALCAM_DISCOVER_V1`
- protocol string: `jolight-calcam-v1`
- `GET /api/v1/status`
- `GET /api/v1/control?var=<name>&val=<value>`
- `POST /api/v1/calbox/lock`
- `POST /api/v1/calbox/auto`
- finite JPEG snapshot endpoint `GET /capture.jpg`
- preferred dedicated MJPEG server on a separate port, advertised as `stream_port` in status

Keep those endpoints backward-compatible with the JoLight CalCam client.

## v0.1 operating modes

### Preview

- low latency
- capture on demand rather than queueing stale frames
- VGA default target (640x480)
- JPEG
- one framebuffer with `CAMERA_GRAB_WHEN_EMPTY`; this conservative setting
  avoids the OV3660 continuous-capture `FB-OVF` failure seen at boot

### Research

- reproducible photometric input is more important than maximum FPS
- SVGA target (800x600) unless stability requires VGA fallback
- support auto-settle then lock AEC/AGC/white-balance/AWB-gain state
- expose actual control state in `/api/v1/status`

## Safety / reversibility

- NEVER burn or modify eFuses
- no Secure Boot or Flash Encryption changes in v0.1
- no destructive partition migration without explicit approval
- normal USB ROM download/recovery path must remain usable
- firmware must not store Wi-Fi credentials in source control
- use NVS for local configuration
- if Wi-Fi credentials are missing or connection repeatedly fails, provide a temporary setup AP rather than reboot-looping

## v0.1 stability requirements

- task watchdog enabled for application tasks where appropriate
- bounded camera recovery after capture failures
- bounded Wi-Fi reconnect
- no endless reboot loop
- expose restart reason, camera errors, reconnect counts, uptime, free heap/PSRAM, RSSI and basic frame counters in status
- USB serial logging remains available

## Out of scope for v0.1

- AI inference on the ESP32
- OTA firmware update
- SD-card recording
- microphone/audio features
- authentication redesign
- changes to JoLight DMX/safety code

See `API.md` for the implementation contract.

## Offline verification and build CI

From the repository root, no device or network camera is needed for the original host contract checks:

```sh
cd JoLight/firmware/calcam
python -m unittest discover -s tests -v
python tools/static_check.py
python -m py_compile tools/bench_test.py
```

The host suite also executes the actual capture, AUTO/LOCK and resolution-control handlers with native C SDK stubs, including stale queued frames and partial sensor-write failures. The dedicated GitHub Actions workflow compiles the exact ESP32-S3 source with ESP-IDF v5.5.5, assembles and hashes the flash files in its temporary build workspace, and prints the revision and hashes. It deliberately does not publish binaries, flash devices, or run the hardware bench test. The vendor SDK and camera driver are external dependencies resolved by ESP-IDF; their source is not bundled here.

## Build, backup, flash and rollback (Windows bench)

The project is pinned to ESP-IDF **v5.5.5**. This public source package is a bench candidate, not an installed or physically validated firmware. A successful build or offline contract test is not evidence of camera, Wi-Fi, or USB behavior.

### 1. Prepare and identify the port

Install ESP-IDF v5.5.5 with Espressif's Windows installer, then open its
**ESP-IDF 5.5 PowerShell**. Connect the XIAO directly with a data-capable USB-C
cable. In PowerShell run `Get-CimInstance Win32_SerialPort | Select DeviceID,Name`
before and after connecting it; the new **USB JTAG/serial debug unit** `COMx` is
the port used below. Substitute that actual name for `COM7`.

### 2. Back up before changing anything

Do this before the first erase or flash. The board profile uses an 8 MiB flash:

```powershell
python -m esptool --chip esp32s3 --port COM7 --baud 460800 read-flash 0x0 0x800000 calcam-before-v01-8mb.bin
Get-FileHash .\calcam-before-v01-8mb.bin -Algorithm SHA256
```

Keep this private backup outside the source repository: it can contain existing
Wi-Fi configuration or other private runtime state. If esptool cannot connect,
hold **BOOT**, tap **RESET**, release **RESET**, then release **BOOT** to enter
the reversible ROM download mode and repeat the command.

### 3. Build, flash and monitor

From the repository root in ESP-IDF PowerShell:

```powershell
cd JoLight\firmware\calcam
idf.py set-target esp32s3
idf.py build
idf.py -p COM7 flash
idf.py -p COM7 monitor
```

Exit the monitor with `Ctrl+]`. These commands do not burn eFuses and this
project does not enable Secure Boot or Flash Encryption. Never add an eFuse
command to this procedure. The serial log must state the actual detected sensor
PID/name; `unavailable` or `unknown` is a real diagnostic, not OV3660 success.

### 4. Local Wi-Fi provisioning

With no usable NVS credentials, the camera starts an open, temporary setup AP
named `JoLight-CalCam-XXXX`. Connect a test laptop to it and set credentials
locally (PowerShell URL-encodes the form values):

```powershell
$body = @{ssid="YOUR_LAN_NAME"; password="YOUR_LAN_PASSWORD"}
Invoke-RestMethod -Method Post -Uri http://192.168.4.1/api/v1/wifi -Body $body
```

Credentials are stored only in device NVS. Restart the board afterward. Do not
put real values into source, shell history shared in reports, screenshots, or
support ZIPs. After eight bounded station reconnect attempts the firmware uses
the setup AP instead of rebooting indefinitely.

### 5. First physical test sequence

1. Leave JoLight and all DMX/Art-Net output closed; inspect the Sense camera
   ribbon orientation and provide normal mechanical clearance.
2. Make and hash the full 8 MiB backup above.
3. Build and flash, then capture the complete serial boot log.
4. Confirm PSRAM initialized and the reported runtime PID is OV3660 (or record
   the truthful alternative/failure); do not continue on repeated camera errors.
5. Provision an isolated local test WLAN, restart, and note the DHCP address.
6. Send `JOLIGHT_CALCAM_DISCOVER_V1` by UDP to port 38741 and verify the reply's
   protocol, firmware, and IP.
7. Run `Invoke-RestMethod http://DEVICE_IP/api/v1/status`; verify PID, VGA
   preview, port 81, counters, heap/PSRAM, and automatic states.
8. Fetch `http://DEVICE_IP/capture.jpg` once and verify it is a finite JPEG.
9. Open `http://DEVICE_IP:81/stream`; confirm control/status on port 80 remains
   responsive, then close the viewer.
10. Call `POST /api/v1/calbox/auto`, allow the image to settle, then call
    `POST /api/v1/calbox/lock`; proceed only if all three returned states are
    zero. Switch `mode=research` and verify status reports 800x600.
11. Only after these checks open JoLight Vision Lab. Record any capture failures
    or recoveries; do not describe unperformed camera checks as passing.

### 6. Roll back exactly

Enter ROM download mode as above if necessary, then restore the entire private
backup and reset:

```powershell
python -m esptool --chip esp32s3 --port COM7 --baud 460800 write-flash 0x0 .\calcam-before-v01-8mb.bin
python -m esptool --chip esp32s3 --port COM7 run
```

If the installed chip reports a size other than 8 MiB, stop and back up the
reported full size instead of assuming this profile. A rollback restores all
bytes, including the old partition table and NVS.

## v0.1 implementation limits

- PSRAM is mandatory; the firmware stays online for diagnostics but does not
  repeatedly restart a missing/failed camera.
- Camera initialization reserves an SVGA-sized framebuffer, then selects the
  requested sensor mode (VGA at boot). Research can therefore switch to SVGA
  without reusing a VGA-sized allocation; VGA remains an explicit fallback.
- White-balance lock verifies both the sensor driver's `awb` and `awb_gain`
  automatic states; the v0.1 driver does not expose calibrated RGB gain values.
- Recovery is capped at three camera reinitializations per boot. Wi-Fi station
  connection is capped before setup-AP fallback. There is no OTA, recording,
  microphone use, AI inference, authentication redesign, or PSRAM DMA opt-in.
