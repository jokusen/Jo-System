# CalCam – original Arduino development sources (v0.2.2)

The two complete historical JoLight CalCam sketches target the Waveshare
ESP32-S3-CAM-OV5640 and Seeed XIAO ESP32-S3 Sense. These preserve the original
source, protocol and board-specific pin definitions. They are separate from
the ongoing ESP-IDF firmware redevelopment. No private device configuration,
camera image, password or compiled binary is included.

**Laboratory reference only:** these versions expose unauthenticated,
unencrypted image and sensor-control endpoints (including state-changing GET)
and should not be deployed to the internet, a shared network, or a location
with private imagery. They are not a secure production camera solution.
No flashing or hardware test is part of this publication.

## Reproduce an isolated compile

The sketches use the Arduino ESP32 board package. The verified build used Arduino CLI 1.3.1 with Espressif Arduino core 3.3.0. See the official
[Arduino CLI installation](https://arduino.github.io/arduino-cli/latest/installation/)
and [Espressif board installation](https://docs.espressif.com/projects/arduino-esp32/en/latest/installing.html).
Copy each example to a local untracked `wifi_config.h` with dummy values in
a temporary checkout for compilation. Never commit actual Wi-Fi settings.
In the temporary checkout, from this directory, compile only:

```sh
arduino-cli compile --fqbn 'esp32:esp32:esp32s3:FlashSize=16M,PSRAM=opi' JoLight_CalCam_ESP32S3_OV5640
arduino-cli compile --fqbn 'esp32:esp32:XIAO_ESP32S3:PSRAM=opi' JoLight_CalCam_XIAO_ESP32S3_Sense
```

Both complete builds succeeded with the placeholder configuration:

| Target | Program storage | Static/global memory |
| --- | ---: | ---: |
| ESP32-S3-CAM-OV5640 | 1,031,127 / 1,310,720 bytes | 66,324 / 327,680 bytes |
| XIAO ESP32-S3 Sense | 1,027,363 / 3,342,336 bytes | 66,436 / 327,680 bytes |

These are compiler reports for the stated board configurations, not evidence
of the actual sensor, flash capacity, runtime memory, or network security.
No upload or hardware test was performed.

Existing public JoLight CalCam HTTP and stream readers can work with the
documented legacy protocol, but compatibility with any particular installed
camera requires separate testing.
