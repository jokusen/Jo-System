# JoLight CalCam v0.2.2 - XIAO ESP32-S3 Sense

> Historischer Arduino-Entwicklungsstand, nicht die aktuelle ESP-IDF-Firmware.
> Der Bild- und Steuerungsserver ist unverschlüsselt und nicht authentifiziert;
> ausschließlich für isolierte Laborumgebungen, nicht für ein öffentliches oder
> gemeinsam genutztes Netz. Keine produktive Installation empfohlen. Ein Build
> ersetzt keine Prüfung des Sensors, der Belichtung oder der Hardware.

**Empfohlene Hardware:** Seeed Studio XIAO ESP32-S3 Sense, Artikel 113991115, aktuelle Kamera OV3660.

Diese Variante ist fuer die JoLight CalBox die bevorzugte Plattform: sehr klein, 8 MB PSRAM, 8 MB Flash, 2.4-GHz-WLAN, USB-C und externe U.FL-Antenne. Der OV3660 liefert 3 MP; fuer JoLight wird standardmaessig 800x600 MJPEG verwendet.

## Arduino IDE

1. Espressif ESP32 Boardpaket installieren.
2. Board: `XIAO_ESP32S3` (falls installiert) oder kompatibles ESP32-S3 Board mit OPI-PSRAM.
3. PSRAM aktivieren.
4. `wifi_config.h.example` als `wifi_config.h` kopieren und WLAN eintragen.
5. Sketch mit Platzhalterkonfiguration kompilieren (nicht flashen).

Die Kamera-Pins stammen aus der offiziellen Seeed-Dokumentation. Die Firmware akzeptiert auch kompatible OV2640/OV5640-Module am Sense-Kamera-Board; unser Standard ist der aktuelle OV3660.

## JoLight-Endpunkte

- UDP Discovery 38741
- Port 80: `/api/v1/status`, `/api/v1/control`, `/api/v1/calbox/lock`, `/api/v1/calbox/auto`
- Port 80: `/capture.jpg` (Einzelbild)
- Port 81: `/stream` (MJPEG-Livebild)

`http://CALCAM-IP/stream` leitet automatisch auf Port 81 weiter. Der Status
meldet `"stream_port":81`, damit JoLight den getrennten Bildserver direkt nutzt.

v0.2 fixiert die von der Sensorautomatik erreichten Registerwerte direkt, statt danach moeglicherweise veraltete manuelle Cachewerte zurueckzuschreiben. Der API-Status meldet zusaetzlich `measurement_locked`.

v0.2.1 korrigiert die XIAO-Kameradatenpins auf die offizielle Reihenfolge
`Y2..Y9 = GPIO 15,17,18,16,14,12,11,48`. Die vorherige Reihenfolge konnte den
OV3660 per SCCB erkennen, lieferte aber keinen Frame (`capture.jpg` Fehler 500).
Beim Start wird nun zusaetzlich ein echter Bildpuffer getestet; erst danach
meldet die Firmware `JoLight CalCam ready`.

v0.2.2 trennt den endlosen MJPEG-Stream auf Port 81 von Status und
Kamerasteuerung auf Port 80. Dadurch kann das Livebild `AUTO`, `FIX` und den
Lampen-Lernlauf nicht mehr mit einem HTTP-Timeout blockieren. JoLight bleibt
mit v0.2.1 kompatibel und verwendet dort automatisch endliche Einzelbilder.
