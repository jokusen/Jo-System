# JoRDKS RX13 – Firmware-Quellstand

Dieser vollständige bereinigte Firmware-Quellstand basiert auf der
RX13-Version mit standardmäßig deaktivierter SD-Erweiterung. Der
ursprüngliche RX13-Teststand wurde im normalen Betrieb ohne SD auf dem
Entwicklungsgerät getestet; die hier öffentlich getrennte Konfiguration
ist eine eigenständige Quellcodefreigabe. **Kein Firmwareimage und keine
Geräte-Updatefreigabe.** Kein Senden auf dem TPMS-Funkpfad, LF-Anlernen oder ECU-Befehl.
Reifendruck-Erfassung ist ein Forschungsprojekt und kein Ersatz für die
Fahrzeug-Sicherheitsanzeige.

## Funktionsumfang

- Passiver CC1101-Empfang mit rtl_433_ESP, festgelegte Decoderauswahl,
  begrenzte Rohpuls- und JSON-Aufzeichnung.
- Unabhängige RX12-Speicherringe: drei 64-KiB-Sensorsegmente und zwei
  24-KiB-Diagnosesegmente. Rohpulse verdrängen keine priorisierten
  Sensordaten. Rotation überschreibt nur die eigenen Ringsegmente,
  nie ein externes Archiv. CRC/Boot-/Generationsmerkmale unterstützen
  die Prüfung, belegen jedoch keine Authentizität.
- Lokale AP-Einrichtung, WLAN-Status und lesender HTTP-Segmentexport,
  geschützter OTA-Mechanismus der ursprünglichen Firmware. Der RF-Empfang wird bei einem fehlgeschlagenen OTA-Transfer wiederhergestellt, sofern er vorher aktiv war. Die Einstellungen werden vor allen Schreibzugriffen vollständig validiert; Speicherfehler melden keinen Erfolg.
- RX13: optionales, **standardmäßig ausgeschaltetes** SD-Sensordatenspiegeln.
  Ohne aktivierte SD-Konfiguration bleiben die RX12-SPI-Probe und
  ihr Freigabepfad erhalten; keine GPIO20- oder SD-API-Zugriffe.
  Änderungen nur über den privaten AP mit passendem Formulartoken und
  nach Neustart wirksam. Erster SD-Fehler stoppt weitere SD-Schreibversuche,
  Flash bleibt maßgeblich. Keine automatische Formatierung oder Live-Hot-Swap.

Die tatsächlich angelötete SD-Hardware ist nicht Bestandteil der
Freigabe. Bevor SD aktiviert wird, müssen CS-Leitung, Versorgung,
Karten-Fehlerfälle, SPI/RF-Koexistenz, Stromausfall und Wiederanlauf
praktisch verifiziert werden. Pin 20 ist der dokumentierte Kandidat,
keine bestätigte Verdrahtung für jedes Shield. Keine Radposition,
Sensorherkunft oder Reifendruck-Sicherheitsentscheidung aus
Decoderbezeichnungen oder Beispiel-IDs ableiten.

## Reproduzierbaren Source-Build erstellen (ESP32-C3)

Aus diesem Verzeichnis, mit Python und Git/PlatformIO:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install platformio==6.1.19
pio pkg install -e jozoe_rx
python tools/prepare_rtl433.py .pio/libdeps/jozoe_rx/rtl_433_ESP
```

Der Patch-Helper prüft die beiden originalen Bibliotheksdateien gegen
exakte SHA-256-Werte, verweigert abweichende oder teilweise gepatchte
Quellen und ist auf dem vollständig gepatchten Stand idempotent.
Die externe Repository-Version und direkten Abhängigkeiten sind in
`platformio.ini` fixiert. Transitive Pakete werden durch die Plattform
aufgelöst; der Build ist kein Anspruch auf bitidentische Binärdateien. Siehe [Lizenzen und Herkunft](THIRD_PARTY.md).

Lokale Konfiguration, **nicht committen**:

- `src/local_ap_secret.h`: eine individuell erzeugte, nicht öffentliche
  AP-Passphrase (16–63 Zeichen). Das unbrauchbare Beispiel steht in
  `src/local_ap_secret.example.h`; der Build weist dieses Beispiel zurück.
- Optional `src/local_sensor_ids.h`: genau vier verschiedene private
  24-Bit-Sensor-IDs. Vorlage `src/local_sensor_ids.example.h`, deren
  Nullwerte absichtlich keine gültige Konfiguration sind. Ohne diese
  Datei werden keine IDs als priorisierte Fahrzeugsensoren akzeptiert.
- Die ursprüngliche verifizierte RX12-Migration bleibt hinter der lokalen
  Spezialkonfiguration `local_rx12_migration.h` gesperrt. Keine solche
  Datei, keine Migrations-/Löschfreigabe oder OTA-Konfiguration wird
  mitgeliefert. Nicht für eine Migration erzeugen oder benutzen, bevor
  separat vollständige Originalarchive und fachliche Abnahme vorliegen.

Für einen **reinen Compiler-Test ohne Fahrzeug** kann eine einmalige
zufällige Passphrase in einem neuen, privaten Arbeitsverzeichnis lokal
erzeugt werden. Der folgende Befehl erzeugt ausschließlich eine neue Datei;
vorhandene Konfigurationen werden nicht überschrieben:

```sh
python - <<'PY'
from pathlib import Path
import secrets
with Path("src/local_ap_secret.h").open("x") as f:
    f.write('#pragma once\n#define JOZOE_AP_PASSWORD "' + secrets.token_hex(16) + '"\n')
PY
pio run -e jozoe_rx
```

Das erzeugte Testimage trägt eine eigene Kandidatenkennung und ist nicht für ein Geräteupdate freigegeben.
Keine Upload-/Flash-Kommandos ausführen. Die lokale Konfiguration
und Buildartefakte bleiben ausgeschlossen. Der WLAN-Datenexport ist
nur für ein eigenes vertrauenswürdiges isoliertes Netz gedacht; HTTP
ist unverschlüsselt, ohne öffentliche Freigabe oder Portweiterleitung.
GPS, reale Sensor-IDs, Aufzeichnungen, Schlüssel und private Belege
nicht in Git speichern.

## Offline- und Native-Tests

```sh
python3 -B -m unittest discover -s tools/tests -v
```

Die ursprünglichen C++-Tests werden mit g++ und Dateisystem-/SPI-/GPIO-
Stubs auf temporären Dateien ausgeführt. Sie prüfen Erkennung leerer
Partitionen, abgeschlossene und abgerissene Segmente, CRC, Boot/Rotation,
getrennte Sensor-/Diagnoseringe, explizite SD-Einstellung, kein SD-Zugriff
bei deaktiviertem Modus, SD-Fehler/Teilschreibvorgänge, Kollisionen und
Drosselung. Die Test-IDs sind ausschließlich künstlich.
Der [Hostdecoder](../../README.md) kann beide RX12/RX13-Speicherringe
getrennt prüfen und nur über explizite lesende GET-Aufrufe kopieren.
Keine realen Geräte, Karten, Funkstrecken oder Fahrzeugaktionen wurden
für die öffentliche Quellcodeprüfung verwendet.

GPL-3.0-or-later für die Firmware, siehe [Lizenzen](THIRD_PARTY.md).

## Verifizierter Quellcode-Build

ESP32-C3-Build mit PlatformIO 6.1.19, espressif32 8.0.0 und dem geprüften
v0.5.1-Quellpatch erfolgreich, sowohl ohne konfigurierte Sensor-IDs
(66.280 B RAM / 1.275.430 B App-Flash) als auch mit vier **künstlichen**
Test-IDs (66.360 B RAM / 1.277.700 B App-Flash). Die erzeugten Images
tragen die öffentliche Kandidatenkennung; sie wurden nicht verteilt
oder auf ein Gerät übertragen. Die native Suite und der Testexport
erfassen nur simulierte Daten. Keine SD-Hardwareabnahme, kein neuer
Empfangs- oder Fahrzeugnachweis.
