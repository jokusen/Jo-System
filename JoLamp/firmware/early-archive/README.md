# JoLamp: frühe Firmware-Entwürfe V0.1, V0.1a und V0.1b

Drei eigene frühe ESP32-C3/NeoPixel-Sketches und die ursprüngliche WLED-Vergleichsvorbereitung. Dies ist ein historisches Archiv, **nicht** das spätere JoLamp-Hybrid-Programm, nicht der heutige Gerätebestand und keine Installationsfreigabe. Die Original-Quellarchive und Änderungen sind im [Quellmanifest](SOURCE_MANIFEST.json) nachgewiesen.

| Entwurf | Historische Funktion |
|---|---|
| V0.1 | erste RGBW-Effekte, lokaler Test-AP |
| V0.1a | reduzierter Direkttest, 12 aktive LEDs, niedrigere Helligkeitsgrenze |
| V0.1b | WLAN-Station, Webauthentifizierung und OTA-Vorbereitung |
| WLED-Vergleich | ursprüngliche JSON-Beispiele und leeres Messprotokoll, kein WLED-Firmware-Binary |

Der historische Setup- und Loop-Code ist zum Nachvollziehen als `historical_setup` und `historical_loop` erhalten. Die öffentlichen Arduino-Einstiegspunkte sind bewusst inaktiv und rufen ihn nicht auf. Alte lokale Zugangsdaten sind entfernt; die Archivfassung benötigt **keine echten Zugangsdaten**. Die vorherigen WLAN-/OTA- und HTTP-Steuerwege sind nicht für den produktiven Einsatz geprüft; insbesondere ältere GET-Schaltendpunkte und Klartext-HTTP sind kein aktueller Sicherheitsentwurf.

## Kompilierprüfung, keine Installation

Am 29.12.2026 wurden alle drei Archivsketches mit der unten genannten Toolchain erfolgreich kompiliert. Der gezielte Negativtest ohne Prüfflag wurde vom Compiler wie vorgesehen abgelehnt. [VERIFICATION.json](VERIFICATION.json) enthält Quellprüfsummen und die beobachteten Speichergrößen. Keine Binärdatei wird mitgeliefert.

Die Archivfassungen lassen sich mit der expliziten Prüfflag kompilieren. Ohne diese Flag bricht der Compiler ab. Der geprüfte Aufbau verwendete Arduino CLI 1.3.1, Espressif ESP32-Core 3.3.0, Adafruit NeoPixel 1.12.5 und die generische FQBN `esp32:esp32:esp32c3`.

Mit zuvor separat installierter Toolchain, vom Repository-Hauptverzeichnis aus:

```sh
arduino-cli compile --fqbn esp32:esp32:esp32c3 --build-property 'compiler.cpp.extra_flags=-DJOLAMP_ARCHIVE_COMPILE_ONLY=1' JoLamp/firmware/early-archive/JoLamp_V0_1a_Direkttest
```

Die Kompilierprüfung umfasst die archivierten C++-Funktionen und Bibliotheksabhängigkeiten; unaufgerufene Funktionen können bei der Verlinkung entfernt werden. Es ist kein Funktionstest des ursprünglichen Geräts. **Kein Flashen, keine Verbindung und keine LED- oder OTA-Ausgabe.** Auch die alten Begleitdokumente sind lediglich historische Quellen. Aktuelle Hardware, Temperatur, Strom und Installation werden damit nicht abgenommen.

Die WLED-Beispiele sind unveränderter eigener Offline-Inhalt zum Verstehen des Datenformats. Es wird kein WLED-Code verteilt, kein API-Aufruf ausgelöst und kein Messwert erfunden.
