# JoLight CalCam Firmware v0.2.2

> Historischer Arduino-Entwicklungsstand, nicht die aktuelle ESP-IDF-Firmware.
> Der Bild- und Steuerungsserver ist unverschlüsselt und nicht authentifiziert;
> ausschließlich für isolierte Laborumgebungen, nicht für ein öffentliches oder
> gemeinsam genutztes Netz. Keine produktive Installation empfohlen. Ein Build
> ersetzt keine Prüfung des Sensors, der Belichtung oder der Hardware.

Zielhardware: **Waveshare ESP32-S3-CAM-OV5640, SKU 33699**.

Die Firmware stellt bereit:

- UDP Discovery Port `38741` (`JOLIGHT_CALCAM_DISCOVER_V1`)
- `GET /api/v1/status`
- `GET /api/v1/control?var=...&val=...`
- `POST /api/v1/calbox/lock` - aktuelle Auto-Werte einfrieren
- `POST /api/v1/calbox/auto` - Auto-Exposure/Gain/WB wieder aktivieren
- Port 80: `GET /capture.jpg`
- Port 81: `GET /stream` - MJPEG fuer JoLight

## Arduino IDE

1. Espressif ESP32 Boardpaket installieren.
2. Board: **ESP32S3 Dev Module**.
3. PSRAM: **OPI PSRAM / Enabled**, Flash 16 MB wenn die Auswahl vorhanden ist.
4. `wifi_config.h.example` nach `wifi_config.h` kopieren und SSID/Passwort eintragen.
5. Sketch mit Platzhalterkonfiguration kompilieren (nicht flashen).

Die Pinbelegung entspricht dem offiziellen Waveshare-BSP fuer ESP32-S3-CAM-OVxxxx.

Hinweis: Dieses Firmwareprojekt wurde hier statisch erstellt; der echte Build und Sensorbetrieb muss nach Eintreffen der Hardware einmal auf dem konkreten Board validiert werden.

v0.2 fixiert die von der Sensorautomatik erreichten Registerwerte direkt, statt danach moeglicherweise veraltete manuelle Cachewerte zurueckzuschreiben. Der API-Status meldet zusaetzlich `measurement_locked`.

v0.2.2 trennt den MJPEG-Stream von Status und Kamerasteuerung. Dadurch bleiben
AUTO/FIX auch bei laufendem Livebild erreichbar. `/stream` auf Port 80 leitet
auf den Bildserver an Port 81 weiter.
