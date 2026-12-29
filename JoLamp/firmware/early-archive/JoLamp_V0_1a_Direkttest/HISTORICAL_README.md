> **Historisches Dokument, nicht ausführen.** Die öffentlichen Sketches sind ausschließlich für die Kompilierprüfung archiviert und starten weder WLAN noch LED-Ausgabe. Die damaligen Anschluss-, Flash- und OTA-Schritte sind keine aktuelle Freigabe.

# JoStage / JoLamp – V0.1a Direkttest ohne Pegelwandler

Dies ist eine vorsichtige **Labor-Testversion** für den vorhandenen, noch unzerschnittenen älteren Adafruit-NeoPixel-RGBW-Streifen und einen ESP32-C3 SuperMini. Sie ändert die V0.1-Firmware für den direkten 3,3-V-Datenanschluss an 5-V-LEDs. **Kein Akkubetrieb, kein produktiver Veranstaltungseinsatz.**

**Achtung:** Ein 3,3-V-High-Pegel am GPIO liegt bei vielen 5-V-WS2812/SK6812 unterhalb des garantiert erkannten High-Pegels. Es kann funktionieren, flackern oder komplett ausfallen. Falls das nicht stabil läuft, später einen **74AHCT125/74HCT245** einsetzen. Nicht mit einem beliebigen bidirektionalen I2C-Pegelwandler verwechseln.

## Benötigt

- ESP32-C3 SuperMini + USB-C-Datenkabel
- Adafruit NeoPixel RGBW 5 V (Streifen **nicht abschneiden**)
- **Reguliertes** 5-V-Netzteil mit mindestens 2 A für die ersten 12 LEDs
- 330–470 Ohm in Reihe zum Datenanschluss; 470–1000 µF Kondensator >= 10 V an den LED-Versorgungspins empfohlen
- Kurzes Datenkabel (ca. 10–20 cm), gemeinsamer GND, Multimeter

## Verdrahtung (spannungsfrei aufbauen)

```text
ESP32-C3 GPIO4 -- [330–470 Ω] ----------> LED DIN  (Eingang / Pfeilrichtung)
ESP32-C3 GND ---------------------------+-> LED GND
                                       |
5-V-Netzteil (-) -----------------------+
5-V-Netzteil (+) --------------------------> LED 5V

ESP32-C3: ausschließlich über USB-C versorgen.
Optionaler Elko (470–1000 µF, >= 10 V): (+) an LED 5V, (-) an LED GND.
```

**Wichtig:** Die obige Darstellung meint bei GND eine **gemeinsame Masseverbindung** (ESP32-GND, Netzteil-Minus und LED-GND), nicht ein Verbinden der Plus- und Minusleitungen. Der ESP32 wird **nur per USB-C** versorgt; +5 V des LED-Netzteils wird **nicht** mit dem ESP32-5V-Pin verbunden. Kein 5 V an einen GPIO. Kabel nicht unter Spannung umstecken. Bei unversorgten LEDs keinen aktiven Datenstrom einspeisen: im Test LED-5 V einschalten, bevor der ESP32 die Effekte startet; beim Ausschalten erst in der Oberfläche `Aus` wählen.

## Arduino IDE

1. Installiere die Boardplattform **ESP32 by Espressif Systems** und die Bibliothek **Adafruit NeoPixel**.
2. Öffne `JoLamp_V0_1a_Direkttest/JoLamp_V0_1a_Direkttest.ino`.
3. Wähle **ESP32C3 Dev Module** bzw. den passenden **ESP32-C3 SuperMini**; gegebenenfalls **USB CDC On Boot = Enabled**.
4. Trenne während des Flashens nach Möglichkeit den LED-Dateneingang vom ESP (spannungsfrei). Danach stromlos wieder anschließen.
5. Prüfe die Versorgungspolarität und 5 V am Streifen mit dem Multimeter. LED-Netzteil anschalten, danach ESP32 über USB starten.
6. Smartphone mit WLAN **JoLamp-Test** verbinden, Passwort `[historisches Passwort entfernt]`, Browser `http://[historische AP-Adresse]`.
7. Drücke zunächst **RGBW-Test**. Es wandert eine einzelne, schwach leuchtende LED über die ersten 12 Pixel; die Farben wechseln Rot, Grün, Blau, Weiß. Danach kannst du `Flamme`, `Bunte Flamme` und `Dinner` ausprobieren.

### Geänderte sichere Testparameter

- Nur `LED_COUNT = 12` aktiv; der Rest eines längeren Streifens bleibt dunkel. Passe diesen Wert nur nach Prüfung von Netzteil und Stromaufnahme an.
- `MAX_BRIGHTNESS = 32` von 255 und Startwert `brightness = 16`.
- Startmodus `OFF`, damit zunächst keine Lichteffekte anlaufen.
- RGBW-Format vorläufig `NEO_GRBW + NEO_KHZ800`; wenn Farbreihenfolge oder Weißkanal falsch ist, Chip/Farbreihenfolge ermitteln, nicht blind weitere Versorgungsanschlüsse verändern.

Diese Softwarelimits sind **kein Ersatz** für eine richtig dimensionierte Stromversorgung. Der genaue LED-Typ ist nach dem Foto nicht sicher belegt; 5 V und DIN/DO dagegen sind auf dem Streifen sichtbar beschriftet.

## Fehlerbild und nächster Schritt

- **Nichts leuchtet:** `DIN` statt `DO`? gemeinsame Masse? 5 V stabil? richtige USB-/Boardkonfiguration? Test-Button gedrückt? Wenn alles stimmt, reicht der 3,3-V-High-Pegel möglicherweise nicht – dann Pegelwandler nutzen.
- **Flackern/falsche Farben:** Datenleitung weiter verkürzen, Anschlüsse prüfen und bei weiterhin instabilem Betrieb Pegelwandler einsetzen.
- **ESP32 startet neu:** Netzteil, USB-Versorgung und Masseführung prüfen; keine Versorgung über 3V3/GPIO versuchen.
- **Test läuft:** Farbkanäle, ca. 30 Minuten Stabilität, Temperatur und Stromaufnahme dokumentieren. Erst danach eine längere Pixelzahl oder den 3D-Zylinder testen.

## Enthaltene CAD-Dateien

Die CAD-Dateien stammen unverändert aus JoLamp V0.1 und sind als **vorläufige Maßmodelle** zu verstehen. Glasöffnung und Streifenbreite sind noch nicht ausgemessen.

## Quellen

- https://learn.adafruit.com/adafruit-neopixel-uberguide/basic-connections
- https://learn.adafruit.com/adafruit-neopixel-uberguide/powering-neopixels
- https://learn.adafruit.com/adafruit-neopixel-uberguide/logic-level-shifting
