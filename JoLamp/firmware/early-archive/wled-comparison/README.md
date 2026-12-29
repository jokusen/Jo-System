> **Historisches Dokument, nicht ausführen.** Die öffentlichen Sketches sind ausschließlich für die Kompilierprüfung archiviert und starten weder WLAN noch LED-Ausgabe. Die damaligen Anschluss-, Flash- und OTA-Schritte sind keine aktuelle Freigabe.

# JoLamp – WLED-Vergleich V0.1
Stand: 29.11.2026 | OPT-03 | Vorbereitet, kein Hardwaretest

## Ziel
WLED gegen JoLamp V0.1a vergleichen; gleiche LEDs, Versorgung und Helligkeit. Kein Umbau der Mechanik, kein Akku, keine automatische Integration in JoStage. Originalfirmware und bisheriger ESP bleiben unangetastet.

## Installation
1. Separaten ESP32-C3 SuperMini identifizieren. LEDs und externes Netzteil abtrennen. Nur USB anschließen. Flashgröße vor Auswahl des Builds feststellen. Nicht den Original-ESP flashen.
2. Offizielle stabile ESP32-C3-Version unter https://github.com/wled/WLED/releases auswählen. Installationsweg: https://install.wled.me/ (Desktop Chrome/Edge; falls Wartung angezeigt wird, offiziellen Installationshinweis befolgen). Keine klassische ESP32-Datei verwenden. Gewählte Version notieren. Keine Zugangsdaten im Protokoll.
3. WLAN lokal einrichten. In Config > LED Preferences den Ausgang und Startzustand einstellen. Synchronisation, MQTT, automatische Eingangsdaten/Realtime-Steuerung und nicht benötigte Schnittstellen für den Vergleich deaktiviert lassen; keine Portweiterleitung. Einstellungen sichern.
4. USB abziehen, dann stromlos verdrahten. 5-V-Netzteil (mindestens 2 A) speist ESP-5V und LED-5V parallel; gemeinsame Masse; GPIO4 über 470 Ohm zum DIN. 500–1000 uF, >=6,3 V, polaritätsrichtig am Streifen. Kein gleichzeitiges USB + externes 5 V ohne nachgewiesene Entkopplung. Für zuverlässige 5-V-RGBW-Datenübertragung 74AHCT125 bei 5 V verwenden (Enable aktiv, 100 nF nahe IC); direkter 3,3-V-Versuch ist nicht dauerhaft freigegeben. Keine 5 V am GPIO. Strombegrenztes Netzteil und beaufsichtigter Test.

## Einstellungen (Vorschlag, vor Ort prüfen)
- LED-Typ SK6812 RGBW bzw. entsprechend dem tatsächlichen 32-Bit-RGBW-Chip; Chiptyp noch nicht am Streifen verifiziert.
- Reihenfolge GRB mit W an letzter Stelle (kein White-Swap, falls Option vorhanden), keine automatische Weißberechnung für Kanaltest.
- GPIO4, Länge 30 physische LEDs, Start 0; Segment 0 von 0 bis 12 exklusiv. Rest 12 bis 29 aus (nach Start visuell prüfen).
- ABL ein, zunächst 500 mA geschätzter LED-Strom; Helligkeit 32/255. ABL ist kein Hardware-Schutz, tatsächlichen Gesamtstrom messen.
- Startzustand aus, kein einschaltendes Boot-Preset. Keine automatische Wiederaufnahme eines Effekts nach Neustart.

## Vergleich
1. LEDs aus, einschalten und Neustart überprüfen. Keine unbeabsichtigte Ausgabe.
2. R/G/B/W einzeln bei gleicher Helligkeit prüfen. Bei Flackern/Fehlfarben sofort aus, Typ/Reihenfolge/Pegel prüfen.
3. Fire 2012, Fire Flicker, Candle Multi und Farbpallette (z.B. Rainbow) testen. Effekt- und Palettennamen in der tatsächlichen Firmware prüfen. Dinner: einzelner Weißkanal bzw. warme Farbe, je nach vorhandenem Weißtyp. Presets manuell speichern.
4. 30 min beaufsichtigter Betrieb bei gleicher Helligkeit, Strom und Temperatur von ESP, Strip und Gehäuse messen, bei auffälliger Erwärmung abbrechen. WLAN-Unterbrechung und Neustart prüfen; für spätere JoStage-Sicherheitsintegration definieren, wie Licht bei Verbindungsverlust in einen sicheren Zustand wechselt. WLED selbst garantiert diesen Zustand nicht.
5. Vor Akkuentscheidung Strom bei Aus, Weiß, Flammen sowie bunten Effekten messen; gleiche 12 LEDs und vergleichbare Lichtwirkung wie bei Eigenfirmware. 8 h sind nur Ziel, kein Laufzeitnachweis.

## JSON-API / spätere JoStage-Anbindung
GET /json/info und GET /json/state sind lesend. GET /json/eff und /json/pal liefern die Namen/IDs der tatsächlich verfügbaren Effekte und Paletten. POST /json/state verändert die Leuchte. Die Beispieldatei api_beispiele.json enthält ausschließlich Offline-Beispieldaten, kein ausführbares Netzwerkskript. Vor einer späteren realen Ausgabe erst Zielgerät, Segment 0 und Freigabe prüfen, keine automatische Aktivierung. Beispiele nicht blind an andere Lampen senden. Farben sind [R,G,B,W], unabhängig von physischer GRBW-Reihenfolge. Aus-Befehl enthält kein Toggle. Keine private IP/WLAN-Zugangsdaten enthalten.

## Abnahme
RGBW korrekt, keine ungewollte LED-Ausgabe beim Booten, keine Fehlfarben/Flackern, nur Segment 0 aktiv, 30 Minuten stabil, Strommessung dokumentiert, Originalfirmware erhalten. Vergleich erst dann bewerten. WLED-Konfiguration und Presets nach dem Test separat sichern. WLED-Lizenzbedingungen (EUPL-1.2) vor Weitergabe prüfen. Keine Freigabe für Netzspannung, Akku, DMX/JoPower oder Produktivrollout.

## Quellen
https://kno.wled.ge/features/settings/
https://kno.wled.ge/interfaces/json-api/
https://kno.wled.ge/features/effects/
https://kno.wled.ge/features/presets/
https://learn.adafruit.com/adafruit-neopixel-uberguide/best-practices
