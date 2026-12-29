> **Historisches Dokument, nicht ausführen.** Die öffentlichen Sketches sind ausschließlich für die Kompilierprüfung archiviert und starten weder WLAN noch LED-Ausgabe. Die damaligen Anschluss-, Flash- und OTA-Schritte sind keine aktuelle Freigabe.

# JoStage / JoLamp – Testversion V0.1

Ziel: Einen noch unzerschnittenen älteren Adafruit-NeoPixel-Streifen am ESP32-C3 SuperMini sicher testen, die vier RGBW-Kanäle nachweisen und die ersten Flammen-/Dinner-Effekte lokal per WLAN auswählen. Dazu gibt es eine veränderbare 3D-Druckkonstruktion für sechs senkrechte LED-Abschnitte in einem Einmachglas.

**Status: Konstruktions- und Firmware-Prototyp.** Die Dateien wurden erzeugt und die CAD-Geometrie exportiert, aber **noch nicht auf einem realen ESP32 oder mit dem LED-Streifen getestet**. Ein Arduino-Compiler/ESP32-Board stand beim Erstellen nicht zur Verfügung. Der genaue LED-Chip (wahrscheinlich SK6812-RGBW), die Pixeldichte und die Glasabmessungen sind noch nicht bestätigt.

## Dateien

- `JoLamp_V0_1/JoLamp_V0_1.ino` – Arduino-Firmware (lokales WLAN und Weboberfläche, 7 Modi)
- `CAD/JoLamp_Zylinder_parametrisch.scad` – OpenSCAD mit einstellbaren Maßen
- `CAD/JoLamp_Kern.stl`, `CAD/JoLamp_Diffusor.stl`, `CAD/JoLamp_Sockel.stl` – druckbare Testteile
- `CAD/JoLamp_Ansicht.png` – Vorschau des CAD-Aufbaus

## 1. Benötigte Teile für den elektrischen Ersttest

- ESP32-C3 SuperMini, Datenleitung an GPIO4.
- Vorhandener 5-V-Adafruit-NeoPixel-Streifen, **zunächst NICHT zuschneiden**.
- Externes geprüftes 5-V-Netzteil; für ein kurzes RGBW-Teststück mindestens 2 A empfohlen. Für lange Streifen mehr, abhängig von der Anzahl der LEDs. Nicht die LEDs vom ESP32-GPIO oder vom kleinen 3,3-V-Regler speisen.
- **74AHCT125** (DIP-14) als Pegelwandler von 3,3 V auf 5 V (nicht den einfachen BSS138-I2C-Pegelwandler verwenden).
- 330 bis 470 Ohm Serienwiderstand am ersten DIN, 470–1000 µF / mindestens 10 V Elko parallel zu LED-5-V und GND nahe am ersten LED-Anschluss, 100 nF am 74AHCT125 zwischen Versorgung und GND.
- USB-C-Kabel für das ESP32-C3 (Programmierung), Litze/geeignete Steckverbinder.

### Verdrahtung – 74AHCT125 DIP-14

| Verbindung | Ziel |
|---|---|
| ESP32 GPIO4 | 74AHCT125 Pin 2 (1A) |
| 74AHCT125 Pin 3 (1Y) | 330–470 Ω -> LED **DIN** (Pfeilrichtung beachten) |
| 74AHCT125 Pin 1 (/1OE) | GND (Ausgang freigeben) |
| 74AHCT125 Pin 14 (VCC) | +5 V vom LED-Netzteil |
| 74AHCT125 Pin 7 (GND) | Gemeinsame Masse |
| 74AHCT125 Pins 4, 10, 13 (/OE2–4) | +5 V (ungenutzte Ausgänge sperren) |
| 74AHCT125 Pins 5, 9, 12 (ungenutzte Eingänge) | GND |
| LED 5V | Direkt an +5 V des externen Netzteils |
| LED GND | Direkt an GND des externen Netzteils |
| ESP32 GND | Gemeinsame Masse mit dem LED-Netzteil |

Beim Ersttest das ESP32-C3 **ausschließlich über dessen USB-C-Port** versorgen; die LEDs über das separate 5-V-Netzteil. **Nicht** zusätzlich das LED-5-V-Netzteil auf den 5V-Pin des gleichzeitig per USB angeschlossenen ESP32 führen. Netzteil nicht mit umgekehrter Polung verbinden. Wenn die 5-V-LED-Versorgung aus ist, ist auch der 74AHCT125 ausgeschaltet.

**Reihenfolge:** Alles spannungsfrei verkabeln und Polarität prüfen; gemeinsame Masse herstellen, dann die 5-V-LED-Versorgung einschalten und das ESP32-C3 per USB versorgen. Beim Ausschalten zuerst LED-Datenausgabe beenden (`off`) und dann Strom entfernen. Die Schaltung ist ein Labortest – keine fertige Akku- oder Veranstaltungsinstallation.

**Strombedarf:** RGBW-Pixel können bei allen Kanälen voll aufgedreht je nach Typ grob bis 80 mA pro Pixel brauchen; 30 Pixel wären theoretisch etwa 2,4 A. V0.1 begrenzt die Softwarehelligkeit auf 64/255, startet bei 35/255. **Eine Softwaregrenze ersetzt keine korrekt dimensionierte, abgesicherte Versorgung**. Das Programm kann bei Reset, Programmierfehlern oder anderen Firmwareständen nicht als Stromschutz gelten.

## 2. Arduino IDE / Firmware

1. `ESP32 by Espressif Systems` im Boardverwalter installieren; `Adafruit NeoPixel` im Bibliotheksverwalter installieren.
2. Im Boardmenü passendes `ESP32C3 Dev Module` oder `ESP32-C3 SuperMini` auswählen. `USB CDC On Boot = Enabled` (für serielle Ausgabe); USB-Port wählen.
3. `JoLamp_V0_1/JoLamp_V0_1.ino` öffnen. `LED_COUNT = 30` ist ein absichtlich begrenzter Startwert; bei 56 cm und vermuteten 60 LEDs/m ist dies ein Teil des Streifens. Nach Zählen auf die tatsächliche Pixelzahl anpassen, bei entsprechend größerer Stromversorgung.
4. `SNAKE_LAYOUT = false` beibehalten, solange nur ein unzerschnittener Streifen getestet wird. Nach Aufbau eines 6×5-Zylinders mit abwechselnd gewendeten Streifen `true` setzen.
5. Sketch hochladen. Wenn der serielle Monitor 115200 Baud zeigt, sollte `JoLamp V0.1 gestartet` erscheinen.
6. Smartphone mit WLAN `JoLamp-Test` verbinden; Passwort **`[historisches Passwort entfernt]`** (für Veranstaltungen ändern). Meldung "Kein Internet" ignorieren und unter **http://[historische AP-Adresse]** die Effekte auswählen.
7. Alternativ im seriellen Monitor (Zeilenende LF oder CR/LF): `flame`, `fantasy`, `dinner`, `candle`, `rainbow`, `test`, `off` oder `b 20`.

Für RGBW ist **`NEO_GRBW + NEO_KHZ800`** voreingestellt. Wenn der Weißkanal nicht einzeln funktioniert, zunächst den Farbtest und Chiptyp prüfen. Nur bei wirklich **RGB**-Streifen zu `NEO_GRB + NEO_KHZ800` wechseln. Bei vertauschten Farben ist möglicherweise eine andere Kanalreihenfolge erforderlich.

### Lokale HTTP-Schnittstelle für spätere JoStage-Integration

- `GET http://[historische AP-Adresse]/api/status` – JSON mit Modus und LED-Anzahl
- `GET http://[historische AP-Adresse]/api/mode?name=fantasy` – Modus ändern (`off`, `dinner`, `candle`, `flame`, `fantasy`, `rainbow`, `test`)
- `GET http://[historische AP-Adresse]/api/brightness?value=35` – Helligkeit 0–64

**Nicht** mit dem Internet verbinden/weiterleiten: kein HTTP-Login, keine TLS-Verschlüsselung; nur für das lokale Test-WLAN gedacht. JoStage-Funksynchronisation/DDP oder eine sichere Integration in größere Netze gehören zu einer späteren Version.

## 3. CAD / 3D-Druck

OpenSCAD-Modell enthält drei einzelne Teile. Die bereitgestellten STL-Dateien verwenden vorläufig:

| Parameter | Vorläufiger Wert |
|---|---:|
| LED-Kern | Sechseck, 56 mm über die Ecken, 112 mm hoch |
| LED-Abschnitte | 6 × 5 Pixel (bei 60/m ca. 83 mm je Abschnitt) |
| LED-Diffusor | 66 mm Innendurchmesser, 1 mm Wand, 120 mm hoch |
| Sockel | 75 mm Durchmesser mit 12-mm-Kabeldurchgang |

Kern mit **PETG** oder PLA für einen kühlen Labortest, Diffusor mit **naturfarbenem/milchigem PETG** testen. Am Anfang ohne Akku und ohne dauerhaft verklebte LED-Streifen arbeiten. Der Kern hat sechs flache Seiten für selbstklebende Streifen und kleine Kabelauslässe unten. Der Sockel hält Kern und Diffusor koaxial, ist aber **noch kein Elektronikgehäuse**.

Bevor etwas zugeschnitten/gedruckt wird: Glas-Innendurchmesser, Höhe und Breite der vorhandenen Streifen messen. Der Sockel muss durch die Glasöffnung passen bzw. außerhalb des Glases stehen können – das ist noch nicht entschieden. Das Modell ist absichtlich parametrierbar.

## 4. Abnahme für V0.1 (auf echter Hardware noch offen)

- [ ] ESP32 wird zuverlässig per USB erkannt, Sketch lässt sich flashen
- [ ] Keine vertauschten Versorgungsleitungen; 5-V-Spannung unter Last korrekt
- [ ] `test` schaltet **rot -> grün -> blau -> weiß** durch, einzeln pro Pixel; Weißkanal bestätigt
- [ ] `flame` und `fantasy` zeigen unterschiedliche Farben und Bewegung
- [ ] Weboberfläche unter [historische AP-Adresse] erreichbar, Helligkeit regelbar
- [ ] 30 Minuten Betrieb ohne Neustarts/Überhitzung, reale Stromaufnahme messen
- [ ] Erst dann LED-Streifen schneiden und Kern maßgenau anpassen

## 5. Quellen

- Adafruit NeoPixel Library: https://github.com/adafruit/Adafruit_NeoPixel
- Adafruit NeoPixel Grundverkabelung: https://learn.adafruit.com/adafruit-neopixel-uberguide/basic-connections
- Adafruit NeoPixel Stromversorgung: https://learn.adafruit.com/adafruit-neopixel-uberguide/powering-neopixels
- 74AHCT125: https://www.adafruit.com/product/1787
- ESP32-C3 SuperMini Pinout: https://nuttx.incubator.apache.org/docs/latest/platforms/risc-v/esp32c3/boards/esp32c3-supermini/index.html
