# CalCam v0.1 — Windows quick start for the physical bench

This is the short, conservative path for the XIAO ESP32-S3 Sense test camera.
It deliberately avoids eFuses, Secure Boot, Flash Encryption and unnecessary
erases.

## Which flash path to use

### Updating a CalCam v0.1 build already installed on the same camera

Prefer an **app-only update**. This writes only the application partition and
leaves the current bootloader, partition table and NVS data untouched:

```powershell
python -m esptool --chip esp32s3 --port COM7 --baud 460800 write-flash 0x10000 .\jolight_calcam.bin
python -m esptool --chip esp32s3 --port COM7 run
```

Replace `COM7` with the actual USB Serial/JTAG port. This is the preferred path
for the next test after the 2026-09-09 stream fix because the camera already
runs the same CalCam v0.1 bootloader/partition layout.

### Fresh CalCam install

Use the generated local build files or a separately verified release package and keep the `bootloader` and `partition_table` directories intact. From that directory:

```powershell
python -m esptool --chip esp32s3 --port COM7 --baud 460800 write-flash "@flash_args"
python -m esptool --chip esp32s3 --port COM7 run
```

The firmware build job verifies the packaged flash files and hashes. The temporary CI package is not automatically uploaded in this repository. For a local build, use the generated ESP-IDF build directory; do not flatten its directories.

### Full merged binary

A full merged binary can be generated with `idf.py merge-bin -o jolight-calcam-v0.1-full.bin -f raw` for controlled fresh-install/recovery workflows. It spans the gaps between bootloader, partition table and app, so a
write at address `0x0` can overwrite runtime/NVS regions with padding. **Do not
use it for a routine update when NVS/Wi-Fi configuration should be preserved.**

## Before a first replacement of unknown/factory firmware

Make a private full-flash backup first. The current board profile is 8 MiB:

```powershell
python -m esptool --chip esp32s3 --port COM7 --baud 460800 read-flash 0x0 0x800000 calcam-before-v01-8mb.bin
Get-FileHash .\calcam-before-v01-8mb.bin -Algorithm SHA256
```

Do not commit or upload that backup to the source repository; it can contain
private runtime data.

## Verify a build or separately released package

The CI package verifies `BUILD_INFO.txt` and `SHA256SUMS.txt` for the exact build. A release must include equivalent hashes; for a local build record the exact Git revision and hash the generated binaries before using them.

On Windows PowerShell you can at minimum compare the important files with:

```powershell
Get-FileHash .\jolight_calcam.bin -Algorithm SHA256
Get-FileHash .\bootloader\bootloader.bin -Algorithm SHA256
Get-FileHash .\partition_table\partition-table.bin -Algorithm SHA256
```

## Automated physical bench test

After the camera has rebooted and the PC is connected to the CalCam setup AP,
run:

```text
bench_test_windows.bat
```

This firmware is an unauthenticated experimental bench device. Use only a physically controlled, isolated lab network and non-sensitive scenes. The default setup-AP address is `192.168.4.1`. For a camera already on the normal LAN,
pass its address as the first argument (replace the documentation-only address below):

```text
bench_test_windows.bat 192.0.2.50
```

The bench script performs no flash erase, eFuse operation or Wi-Fi credential
write. It checks:

1. `/api/v1/status`, protocol, camera-ready state and a known sensor identity
   (OV2640, OV3660 or OV5640).
2. finite `/capture.jpg` JPEG validity.
3. the JoLight-CalCam-v1 UDP discovery reply.
4. MJPEG startup on the advertised stream port.
5. repeated status and snapshot requests while MJPEG stays open.
6. abrupt stream-client disconnect and immediate recovery of status/capture.
7. a deliberately non-reading/slow MJPEG client while status and capture remain
   responsive.
8. AUTO -> LOCK behavior.
9. exact JoLight manual aliases `aec_value` and `agc_gain`, including consistency
   with the retained `exposure` and `gain` names.
10. rejection of malformed numeric controls instead of silently coercing them to
    zero.
11. Preview -> Research switching, rejection of an invalid mode without changing
    the active mode, then return to Preview.
12. final capture/recovery counters compared with the values at test start, so
    only **new** failures during this bench run fail the test.

At exit it best-effort restores **Preview + AUTO**.

## Pass condition before JoLight Fixture Research

Do not start the SpotOne/Fixture-Research test until the automated bench test
passes and the final status shows no unexplained **new** capture failures or
camera recoveries during this run. A green GitHub Actions build alone is not a
physical-camera pass.

For the current OV3660 camera, keep this passing result as the baseline before
trying a different sensor module. A later OV5640 upgrade should be A/B-tested at
the same distance, lighting and fixture position before replacing the OV3660 as
the normal Research sensor.
