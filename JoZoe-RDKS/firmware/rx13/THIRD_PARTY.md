# Third-party source and licensing

Original Jo-System RX13 firmware C++ and native C++ test fixtures in this
directory are GPL-3.0-or-later. The observer patch is derived from and
retains the notices of rtl_433_ESP at exact upstream commit
`9882050e6ef54efe69e6859d87d485a53c56825b` ([v0.5.1](https://github.com/NorthernMan54/rtl_433_ESP/releases/tag/v0.5.1)).
The two patched upstream C++ files carry LGPL-3.0-or-later notices; the
upstream repository declares GPL-3.0 in `library.json` and includes its
GPLv3 license. Preserve the upstream copyright and license notices and
comply with the applicable GPL/LGPL obligations when distributing
patched builds. The corresponding license texts are in
[GPL-3.0](../../../LICENSES/GPL-3.0.txt) and
[LGPL-3.0](../../../LICENSES/LGPL-3.0.txt).
The upstream library is obtained at build time, not vendored here.

Other external dependencies retain their own licenses:

- [PlatformIO Core](https://github.com/platformio/platformio-core)
  and its pinned [Espressif32 platform](https://github.com/platformio/platform-espressif32).
- [Arduino-ESP32](https://github.com/espressif/arduino-esp32) from the
  configured platform and its third-party components.
- [Adafruit GFX](https://github.com/adafruit/Adafruit-GFX-Library),
  [Adafruit SSD1306](https://github.com/adafruit/Adafruit_SSD1306),
  [ArduinoJson](https://github.com/bblanchon/ArduinoJson),
  [RadioLib](https://github.com/jgromes/RadioLib).
- rtl_433_ESP includes decoders derived from
  [rtl_433](https://github.com/merbanan/rtl_433). Their individual notices
  remain with the external sources.

No external dependency copies, manufacturer data, firmware binaries,
device configuration or keys are included in this repository.
