# JoLight – ausdrückliche lokale Hardwarevorprüfung

Der ursprüngliche lokale Lab-Control-Preflight ist wieder mit den
vorhandenen öffentlichen Komponenten verbunden. Er prüft die
konfigurierte Vier-Geräte-Referenz auf Universe 1 (CH 1–52),
die Hazer-Isolation im Patch und die kanonischen Fixture-Profile.
Der Hazer bleibt manuell. Diese Referenz ist eine
Konfigurationsprüfung, kein Nachweis einer realen Installation.

Optional kann der Betreiber die bereits vorhandenen lesenden
Schnittstellen für einen bekannten Shelly-Ausgang, drei
ausdrücklich ausgewählte Kamera-Endpunkte und den passiven
DMX-USB-Deskriptor aufrufen. Es gibt keine automatische Suche,
keinen Schaltbefehl und keinen DMX-Sender in dieser Vorprüfung.
Kamera-Aufnahmen werden nur im Arbeitsspeicher ausgewertet; die
Ergebnisse enthalten keine Kamera-IPs, Seriennummern oder Bilder.

## Verwendung

Die öffentliche Kommandozeile verwendet weiterhin standardmäßig
das künstliche Testprofil. Eine lokale Vorprüfung erfordert
`--real --inspect-local`, den ausdrücklich gewählten lokalen
Profil-JSON und Patch-JSON. Die Dateien werden nur gelesen.
Es werden keine benachbarten benutzerdefinierten Fixture-Profile
oder Gerätekonfigurationen automatisch geladen.

Die Schnittstelle kann zum Beispiel für eine reine
Konfigurationsprüfung genutzt werden (Dateien selbst auswählen):

```bash
python3 -B -m JoLight.test_cli preflight --profile attic-rig --real --inspect-local \
  --profile-file /pfad/zum/eigenen-profil.json --patch-file /pfad/zum/eigenen-patch.json --json
```

Der ursprüngliche Referenzprofilname ist `attic-rig`. Die
lokalen JSON-Dateien enthalten die tatsächlich ausgewählte
Konfiguration und werden nicht veröffentlicht. Weitere
ausdrückliche Optionen sind:

- `--shelly-host` und `--shelly-device-id` für die lesende
  Momentaufnahme eines bekannten Schalters.
- `--inspect-cameras --calcam-host --kicam-left-id
  --kicam-right-id --kicam-left-url --kicam-right-url` für
  die ausdrückliche Einzelaufnahme der drei ausgewählten
  Kameraquellen. Die Optionen erwarten die eigenen Gerätewerte.
- `--inspect-dmx-usb --dmx-usb-serial` für die passive Erkennung
  des erwarteten USB-Deskriptors.

Ohne vollständige explizite Angaben wird die betroffene
Beobachtung nicht durchgeführt. Ein ausgeschalteter Shelly
beweist keine elektrische Isolation; ein passender USB-
Deskriptor beweist keine tatsächliche DMX-Brücke; Kamera-IDs
und Aufnahmequalität beweisen keine physische Kalibrierung.

Auch bei erfolgreichen Einzelbelegen endet die reale
Vorprüfung mit `blocked` (Exitcode 3) und
`real_hardware_ready: false`. Eine reale Ausgabe wird davon
**nicht** freigegeben. Der normale automatische Testlauf bleibt
auf `NullOutput` begrenzt; `--real run` bleibt gesperrt.

Der ursprüngliche JoLight-Leistungsvertrag `JoLight.power` setzt
auf die bereits vorhandenen JoPower-Typen und simulierten
Backends. Kein zweiter Leistungscontroller wird erzeugt.
Die historische Schutzfunktion `require_real_jopower(True)`
sperrt einen impliziten realen Betrieb weiterhin.

Tests (sämtliche Hardwareprovider sind simuliert):

```bash
python3 -B -m unittest discover -s tests -p test_current_local_preflight.py -v
python3 -B -m unittest discover -s tests -p test_current_power_contract.py -v
```
