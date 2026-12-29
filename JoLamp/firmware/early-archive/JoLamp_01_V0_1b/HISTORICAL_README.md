> **Historisches Dokument, nicht ausführen.** Die öffentlichen Sketches sind ausschließlich für die Kompilierprüfung archiviert und starten weder WLAN noch LED-Ausgabe. Die damaligen Anschluss-, Flash- und OTA-Schritte sind keine aktuelle Freigabe.

# JoLamp-01 / JoLamp-02 – WLAN und OTA
Stand: 29.11.2026. Nur vorbereitet, nicht kompiliert oder geflasht.

## Geräteidentität und USB
Jeweils nur EIN freier C3 per USB anschließen, ohne LED-Streifen/externe 5V. JoRDKS und JoEnergy-Bluetooth-Proxy NICHT überschreiben. Alte Firmware sichern. COM-Port/MAC und Flashgröße feststellen. Board mit 01 bzw. 02 kennzeichnen.

## JoLamp-01 eigene Firmware
1. Arduino IDE: ESP32 by Espressif Systems + Adafruit NeoPixel (vorhandene kompatible Versionen bevorzugen). ESP32C3 Dev Module, tatsächliche Flashgröße, USB CDC On Boot Enabled falls native USB. Partition Scheme mit zwei OTA-App-Slots wählen (z.B. Default 4MB with SPIFFS bei 4MB; nicht Huge App/No OTA). Erst Verify; Programmgröße muss in App-Slot passen.
2. In JoLamp_01_V0_1b secrets.example.h als secrets.h kopieren. Heim-WLAN 2,4GHz sowie zwei unterschiedliche zufällige Passwörter (mindestens 16 Zeichen) lokal eintragen. Keine Zugangsdaten in Chat/Git. Webbenutzer jolamp. Das Paket enthält absichtlich keine gültigen Passwörter.
3. Per USB Upload. Serial Monitor 115200: Host, IP, MAC, ggf. fehlende OTA-Partition. Browser http://jolamp-01.local oder zugewiesene IP. HTTP-Basic-Auth und ArduinoOTA sind NICHT Ende-zu-Ende-verschlüsselt; nur vertrauenswürdiges LAN, keine Portweiterleitung. ArduinoOTA nutzt UDP 3232 und Rückverbindung zum Rechner; kein automatisches Update.
4. Test ohne LEDs: DHCP, Web-Login, GET /api/status (Version/Hostname/ota_partition_available), Arduino IDE Netzwerkport jolamp-01, falsches OTA-Passwort ablehnen. Dann gleiche Firmware erneut mit korrektem Passwort via Netzwerkport hochladen; Reboot, Wiedererreichbarkeit, Firmwarekennung prüfen. Bei Problemen USB verwenden. mDNS hängt vom Netzwerk ab; IP als Alternative.
5. Erst danach LED-Streifen anschließen (Strom aus, gemeinsame Masse, GPIO4, 470 Ohm, 5V; 74AHCT125 empfohlen). 30 physisch, 12 aktiv, GRBW, max 32/255. PHYSICAL_LED_COUNT auf tatsächliche Anzahl einstellen. Kein gleichzeitiges USB/externe 5V ohne geprüfte Entkopplung. LEDs aus bei Boot, WLAN-Verlust und OTA-Start/Fehler; keine Wiederaufnahme alter Effekte. Bei falschem OTA-Passwort kann Fehlercallback die Lampe ausschalten.

## JoLamp-02 WLED
1. https://install.wled.me/ (Chrome/Edge am Laptop); alternativ https://github.com/wled/WLED/releases stabiler C3-Build für tatsächliche Flashgröße. USB-Erstinstallation, dann WLED-AP zur Einrichtung.
2. Config > WiFi Setup: Haus-WLAN, mDNS address jolamp-02 (ohne .local), individuelles AP-Passwort und AP-Verhalten nach Einrichtung auf deaktiviert bzw. nur bei Verbindungsausfall. Config > User Interface: Server description JoLamp-02.
3. Config > LED Preferences: SK6812 RGBW als Testkandidat, GRB + W zuletzt, GPIO4, 30 LEDs bzw. tatsächliche Anzahl, max current 500mA als Schätzwert, brightness 32/255, power-on OFF; Segment 0 bis 12 exklusiv, Rest aus; keine Sync/Realtime-Inputs.
4. Config > Security & Updates: individuelle OTA-Passphrase setzen; OTA-Lock aktivieren. Vor gezieltem manuellem OTA Lock mit Passphrase lösen, passendes App-Binary wählen (kein merged/full flash image), danach wieder sperren. Keine automatische Installation, keine Internet-Portweiterleitung. OTA-Lock schützt Firmware, nicht die gesamte Weboberfläche; vertrauenswürdiges LAN.
5. Vor und nach OTA Einstellungen/Presets sichern, gleichen stabilen kompatiblen Build zum Test verwenden, Neustart dunkel und Version/IP prüfen. WLED Web-OTA kann je nach Build/Partition nicht verfügbar sein; dann USB.

## FRITZ!Box
Heimnetz > Netzwerk > Gerät bearbeiten: tatsächliche MAC vergleichen, Namen JoLamp-01 und JoLamp-02 vergeben; immer gleiche IPv4 zuweisen. Keine IP raten. Kein Gastnetz mit Client-Isolation.

## Nachweis
Für jedes Gerät MAC, IP, Firmwareversion, Boot dunkel, OTA Fehlpasswort/Lock, erfolgreicher OTA-Transfer, Neustart und erneute Erreichbarkeit dokumentieren. Keine Passwörter protokollieren. Kein Flashen ohne Geräteidentifikation.

Quellen: https://kno.wled.ge/features/settings/ ; https://kno.wled.ge/advanced/ota-lock/ ; https://github.com/espressif/arduino-esp32/tree/master/libraries/ArduinoOTA/examples/BasicOTA ; https://docs.espressif.com/projects/arduino-esp32/en/latest/tutorials/partition_table.html
