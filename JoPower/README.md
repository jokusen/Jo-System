# JoPower: gespeicherte Strommessdaten auswerten

Der vorhandene Auswertungskern von JoPower liest eine abgeschlossene
lokale JSONL-Kopie je Strommessquelle. Python 3.10+; keine Zusatzpakete,
kein Gerätezugriff.

```sh
python3 -B -m JoPower.telemetry_summary eigene-messdaten.jsonl
```

Die Datei verwendet das bestehende JoPower-Format
`jolight.power-telemetry/v1`. Jede Zeile enthält einen vollständigen
`source`-Deskriptor mit `source_id`, `domain`, `backend`, `device_id`,
`channel_id` und dem booleschen `read_only`; ferner
`observed_at_utc`, `monotonic_s`, `online`, `quality`, `metrics`
und `record_id`. Der bestehende Record-Hash ist SHA256 des kanonischen
UTF-8-JSON-Objekts ohne `record_id` (sortierte Schlüssel, keine
Formatierungsleerzeichen, Unicode-Zeichen nicht escaped, Präfix
`sha256:`). Weitere Felder bleiben beim Hash erhalten.

Die Messbereiche werden nicht vermischt: Labor, Haus, unzugeordnete
Hilfsquellen, Fahrzeugladen, HEMS und PV bleiben getrennt. Auch ein
Wechsel von Backend, Gerät oder Kanal innerhalb einer Datei wird
abgewiesen. Fehlende Herkunft, nicht passende Record-Hashes, doppelte
JSON-Schlüssel und nicht aufsteigende Beobachtungszeitpunkte liefern
einen Fehler mit Zeilennummer statt eines irreführenden Zahlenberichts.
Die Zeit wird mit expliziter Zeitzone gelesen und in UTC verglichen.
Der Hash belegt nur interne Konsistenz, keine unabhängige Bestätigung
des Messgeräts oder des Erfassungszeitpunkts.

Die Auswertung liefert Anzahl und Anteil als online gemeldeter
Messungen, Qualitätsverteilung, Zeitbereich und Minimum/Mittel/Maximum
der vorhandenen numerischen Wirkleistungswerte ausschließlich aus Online-Zeilen
mit `quality=raw`, wie beim Belegabgleich der Aufnahme. Fehler-,
veraltete und abgeleitete Werte bleiben als Qualitätsbefund erhalten,
werden aber nicht als Messwerte aggregiert. Shelly Switch verwendet
`active_power_w`, Shelly EM ausschließlich `total_active_power_w`; bei
bekanntem Backend ist ein anders benanntes Leistungsfeld kein Ersatz.
Das Mittel ist ein **arithmetisches Stichprobenmittel**, kein
zeitgewichteter Verbrauch. Positive und negative Leistung bleiben
unverändert; ein fehlender oder ungültiger Messwert ist keine echte 0.
Import- und Exportzähler (`energy_import_wh`, `energy_export_wh`) werden
getrennt als Differenz des letzten und ersten vorhandenen gültigen
rohen Online-Zählerwerts angegeben. Bei weniger als zwei Werten oder einem
erkannten Zählerrückgang bleibt die jeweilige Differenz null. Verdeckte
Zählerwechsel in Messlücken können damit nicht ausgeschlossen werden.
Keine Verbrauchsintegration, kein vollständiger Tagesnachweis und
keine Abrechnungsdaten. Unplausible Zahlen werden bei der Statistik
ausgelassen (Leistung ±1 GW, Zähler 0 bis 10^15 Wh; breite
Softwaregrenzen, keine Gerätespezifikation).

Maximal 16 MiB, 100.000 Zeilen und 128 KiB pro Zeile. Exit 0 bedeutet
intern konsistente Eingabe, nicht bestätigte Gerätefunktion. Exit 2
bedeutet, dass kein Bericht erstellt werden konnte. Die Datei bleibt
unverändert; es werden keine Schalter, Sensoren oder Dienste angesprochen.
Der Bericht lässt Quell- und Gerätekennungen sowie Dateipfade weg.
Zeitangaben und Qualitätstexte sind trotzdem private Betriebsdaten;
echte Berichte und Eingabedateien nicht in öffentliche Issues hochladen
oder die Ausgabe in die Eingabedatei umleiten.

[Synthetische Tests](../tests/test_jopower_telemetry_summary.py) zeigen
die Leistungsstatistik, getrennte Zähler und die Herkunftsprüfung.
[MIT-Lizenz](../LICENSES/MIT.txt).

## Eigene normalisierte Messdaten aufzeichnen

Das vorhandene JoPower-Quellmodell, Record-Format und der lokale
JSONL-Recorder sind nun ebenfalls verfügbar. Der öffentliche Recorder
erfasst keine Messwerte selbst; ein anderer geprüfter Leser muss
die Messwerte und ihre Herkunft liefern. Er startet keinen Dienst und
schaltet keine Geräte. Das folgende Beispiel nutzt frei erfundene Daten:

```python
from JoPower.telemetry_record import (
    PowerDomain, PowerSourceDescriptor, PowerTelemetryRecord,
    PowerTelemetryRecorder,
)

source = PowerSourceDescriptor(
    source_id="example", domain=PowerDomain.JOLAB_POWER,
    backend="synthetic", device_id="example-device", channel_id="meter",
)
with PowerTelemetryRecorder("neue-messdatei.jsonl") as recorder:
    for second, watts in ((0, 10.0), (10, -5.0)):
        recorder.append(PowerTelemetryRecord(
            source=source,
            observed_at_utc=f"2020-01-01T04:00:{second:02}Z",
            monotonic_s=float(second),
            metrics={"active_power_w": watts},
            online=True, quality="raw",
        ))
```

Der oben dokumentierte Auswertungsbefehl liest diese Datei direkt:
zwei Meldungen, Mittelwert 2,5 W, Minimum −5 W. Recorder und
Auswertung nutzen dieselbe Schema- und Record-Hashprüfung.

Der Recorder ist ein **einzelner Schreiber für genau eine neue Datei**
in einem bestehenden privaten, vertrauenswürdigen Verzeichnis.
Er öffnet erst beim ersten gültigen Datensatz exklusiv; vorhandene
Dateien (auch leere) werden nicht geöffnet, angehängt oder überschrieben.
Bei einem Neustart eine neue Datei wählen. Keine zweite Instanz oder
parallele Thread-Aufrufe auf derselben Datei; keine automatische
Rotation. Die Quellbeschreibung bleibt innerhalb einer Datei
unverändert und Beobachtungszeitpunkte müssen streng aufsteigen.
Die Originalgrenzen der öffentlichen Auswertung (16 MiB, 100.000
Zeilen, 128 KiB pro Zeile) gelten auch beim Schreiben. Jede erfolgreiche
Zeile wird geflusht und per fsync synchronisiert. Scheitert ein
Schreib-/Synchronisierungsschritt, wird der Recorder geschlossen;
eine unvollständige Datei kann zur Diagnose zurückbleiben. Es gibt
keine automatische Wiederholung, keine atomare Komplettdatei und
keine Garantie gegen Stromausfall oder Datenträgerfehler.

Der Record-Hash belegt die interne Konsistenz des serialisierten
Datensatzes, nicht die tatsächliche Identität des Geräts oder die
Messgenauigkeit. Ein Hash ersetzt keine separate Herkunftsprüfung.
Eingehende Daten und erzeugte reale Messdateien bleiben privat.

## Gespeicherte lokale Shelly-Strommessungen in JoPower übernehmen

Die bestehenden Messwert-Zuordnungen aus `ShellySwitchMeterSource` und
`ShellyEMSource` sind als schreibfreie Normalisierung für bereits gespeicherte
[Switch.GetStatus](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/Switch/),
[EM.GetStatus](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/EM/)
und [EMData.GetStatus](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/EMData/)
Resultatobjekte verfügbar. Keine HTTP-Abfrage, kein Cloud-Zugang und keine
Schaltbefehle. Mit fiktiven Daten:

```json
{
  "source": {
    "source_id": "example", "domain": "JOLAB_POWER",
    "backend": "shelly_switch", "device_id": "example-device",
    "channel_id": "switch:0", "read_only": true
  },
  "observed_at_utc": "2020-01-01T04:00:00Z",
  "monotonic_s": 1.0,
  "status": {"id": 0, "output": true, "apower": 42.0,
             "aenergy": {"total": 12.5}}
}
```

```sh
python3 -B -m JoPower.shelly_snapshot eigene-statuskopie.json
```

Die Ausgabe ist ein Datensatz im bestehenden JoPower-JSONL-Format.
Er enthält hier 42 W und 12,5 Wh; fehlende Werte bleiben null. Bei einem
dreiphasigen EM die Quelle mit Backend `shelly_em` und Kanal `em:0` (bzw.
tatsächlicher Komponenten-ID) angeben sowie `energy` (Resultatobjekt von
EMData.GetStatus) und `energy_observed_at_utc` zusätzlich zum Status
übergeben. Die Status- und Energiezeitpunkte sind getrennte Empfangszeiten,
keine bestätigten physischen Messzeiten. Die Energieantwort muss aus derselben
Quelle und derselben, sequenziellen Abfrage stammen; die Komponenten-IDs
müssen zum angegebenen Kanal passen. EM1/EM1Data wird nicht unterstützt.
Der Aufrufer muss Geräteidentität, Messrolle, Reihenfolge und Zusammengehörigkeit
der Antworten belegen. Keine Kombination von Hausanschluss- und Wärmepumpenmessung.

Der vorhandene `PowerTelemetryRecorder` kann die Datensätze von
`switch_record(...)` bzw. `em_record(...)` oder `parse_snapshot(...)` aufnehmen.
Bei zeitlich aufeinanderfolgenden, nicht überlappenden Abfragen derselben
Quelle liefert die vorhandene Auswertung die getrennten Zählerdifferenzen.
Keine Synchronisierung, Interpolation oder Berechnung fehlender Phasen.
Reportierte Komponenten-/Phasenfehler sperren konservativ die Messwerte;
EMData-Fehler sperren die Energiezähler, aber nicht fehlerfreie Statuswerte
im Einzelrecord. Die Summenauswertung berücksichtigt konservativ nur
Online-Zeilen mit Rohdatenqualität; Fehler-Records bleiben diagnostisch erhalten.
Ungültige, nicht endliche oder fehlende Werte bleiben null; echte numerische
Nullen bleiben erhalten. Die breiten Zahlenbereiche sind Softwaregrenzen,
keine Geräte- oder Kalibrierungsspezifikation. `online=true` bedeutet hier
lediglich ein vorhandenes Resultatobjekt, nicht einen aktuellen Online-Nachweis.
Ein Fehlerbericht oder fehlende Messwerte werden nicht als gültige Nullen gezählt.
Die JSON-Ausgabe enthält private Quellkennungen und Messdaten; nur lokal
speichern. Niemals in die Eingabedatei umleiten oder echte Datensätze
veröffentlichen. Maximal 256 KiB Eingabe; doppelte JSON-Schlüssel, ungültige
Quell-/Komponentenstruktur oder Zeitangaben werden mit Exit 2 abgewiesen.

### Direct local Shelly meter reading (Gen2+)

`JoPower.shelly_local` adapts the existing JoPower RPC transport and meter
sources to the shared telemetry format: a single, explicitly configured
read from a Switch/PM or three-phase EM + EMData component. No Shelly Cloud,
switch commands, scans, background services, writes to the meter or retries.
The caller supplies the device's LAN IPv4 address (RFC1918, optional port),
the expected exact Shelly device ID and the component. Loopback is accepted
for local testing. The expected device ID is matched before and after the
read, not inferred from the IP. These plain HTTP observations are **not**
cryptographic authentication or proof of the physical sample time.

Use `python3 -B -m JoPower.shelly_local --help` for the one-shot private
capture interface. Or import `read_meter(address, source)` with a
`PowerSourceDescriptor` whose backend is `shelly_switch` or `shelly_em` and
channel is respectively `switch:0` or `em:0` (or the explicitly known
component ID). Choose the domain for the actual meter role, not by device
type. The result can feed the existing telemetry recorder. Output contains
private source identifiers and should remain private. Transport or identity
failures yield no record, never a fabricated zero. Device-reported errors
remain quality flags. Socket timeout is per operation, not a whole-request
deadline. Authenticated endpoints are not implemented: keep existing device
security enabled and treat a 401 as a failed read. Gen1, EM1 and BLE gateways
are separate integrations. No external HEMS input or production installation
is implied.

Protocol references:
[Device identity](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/Shelly/#shellygetdeviceinfo),
[Switch](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/Switch/),
[EM](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/EM/),
[EMData](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/EMData/).

### Lokale Mehrquellen-Aufzeichnung (Shelly Gen2+)

Der vorhandene JoPower-Recorder aus dem bisherigen Erfassungswerkzeug
ist mit dem direkten lokalen Shelly-Leser verbunden. Für eine ausdrücklich
gestartete Messreihe wird ein neuer privater Zielordner angelegt.

```sh
python3 -B -m JoPower.capture --config private-quellen.json --destination neue-messreihe --samples 3
python3 -B -m JoPower.telemetry_summary neue-messreihe/source-0001.jsonl
```

Die private Versions-1-Konfiguration enthält `format_version: 1`,
`interval_s` (Sekunden zwischen Messzyklen, Standard 5) und eine
`sources`-Liste. Jede Quelle benötigt `source_id`, `domain`, `backend`,
`device_id`, `channel_id` und `base_url` (expliziter lokaler
HTTP-Ursprung wie beim Einzel-Leser). Als Shelly-Backend sind
`shelly_switch` mit `switch:N` beziehungsweise `shelly_em` mit
`em:N` zulässig; die HEMS-Erweiterung wird unten beschrieben. Optional: `enabled`, `reason`, `timeout_s` und
ein zum Kanal passender `switch_id` bzw. `em_id`. Keine Zugangsdaten in der Konfiguration,
keine gespeicherten Ausgabeziele, kein automatisches Umstellen anderer
Anbindungen. Die tatsächliche Messrolle bestimmt die Domäne.
Mit `--samples` werden 1 bis 1.000 Zyklen explizit gewählt;
ein Zyklus ist der Standard. Quellen werden sequenziell gelesen,
nicht synchronisiert. Die Zeit zwischen Zyklen beginnt nach dem
vorherigen Durchlauf. Vor dem ersten Netzaufruf werden alle
Quellen geprüft, doppelte aktive Komponenten abgelehnt und das
neue Zielverzeichnis exklusiv angelegt.

Jede aktivierte Quelle erhält eine eigene JSONL-Datei mit den
existierenden kanonischen Record-Hashes, Konfigurationsfingerprint und
Fingerabdruck der verwendeten lokalen Softwaredateien. Das ist
nachvollziehbare Metadatenprovenienz, keine kryptografische
Geräte- oder Laufzeitattestation. Das Quellenmanifest enthält
die Dateizuordnung; der Ergebnisbeleg wird erst nach abgeschlossener
Aufzeichnung geschrieben. Ausfälle werden als `unavailable` ohne
Messwerte gespeichert, gemeldete Fehler und fehlende Werte bleiben
erkennbare Qualitätszustände. Eine tatsächliche 0 W bleibt ein
Messwert. Exit 0: vollständig geschrieben und alle Leistungswerte
numerisch vorhanden ohne gemeldeten Fehler; Exit 1: vollständig
geschrieben, aber mindestens ein Leistungswert oder dessen Qualität
nicht bestätigt; Exit 2: ungültige Konfiguration oder unvollständiger
Lauf. Ein Schreibfehler wird nicht als Messfehler umgedeutet; es
gibt keinen Wiederholungsversuch oder Überschreiben des bisherigen
Messbestands. Ein unterbrochener Zielordner bleibt als Teilbeleg.
Kein Dauerbetrieb, kein Daemon und keine Geräteänderung; bisherige
Dienste bleiben unverändert. Nur lokale, bereits zugelassene
Shelly-Endpunkte benutzen, niemals Geräteseitenschutz abschalten.
Lesende Thermondo-HEMS-Integration siehe unten. Alle Messdaten und
Quellenmanifestdateien gehören in private Ablage.

### Tagesauswertung vorhandener Messdateien (UTC)

Die bisherige JoPower-Tagesauswertung funktioniert mit dem ursprünglichen
Messbaum `<root>/<domain>/<source_id>/YYYY-MM-DD.jsonl` und mit einem
explizit ausgewählten neuen Erfassungsordner (siehe oben):

```sh
python3 -B -m JoPower.daily_summary --root privater-messbaum --date 2026-01-02
python3 -B -m JoPower.daily_summary --root neue-messreihe --layout capture --date 2026-01-02
```

Ohne Datum wird wie im bisherigen Werkzeug der vorherige UTC-Tag
ausgewertet. Alle Quellen bleiben getrennt. Bestehende Datensätze werden
auf ihren Record-Hash, Reihenfolge und vollständige Quellzuordnung geprüft;
falsche UTC-Tage im alten Dateibaum werden nicht stillschweigend mitgerechnet.
Neue Messreihen können mehrere Kalendertage enthalten: alle Datensätze werden
zuerst geprüft, danach wird nur der ausgewählte UTC-Tag zusammengefasst.
Das bestehende Quellenmanifest und der Abschlussbeleg werden anhand
tatsächlicher Dateizuordnung, erwarteter Datensatzanzahl, Fingerprints,
Online-/Fehler-/Leistungszähler und Qualitätszustände abgeglichen.
Fehlende oder ungültige Dateien und fehlende Abschlussbelege werden
nicht zu bestätigten Messungen erklärt.

Die Auswertung erfindet keine fehlenden Software- oder Konfigurationsfingerprints.
Sie zeigt fehlende/ungültige Fingerprints gesondert an; alte Daten mit
gültigem Record-Hash bleiben für die Diagnose auswertbar. Ein passender
Abschlussbeleg ist kein Beweis, dass jede Messung physisch korrekt ist
oder der vollständige Tag abgedeckt wurde. Keine Energiesumme über
unterschiedliche Messrollen. Ausgabe auf stdout, keine Änderungen
der Messdaten oder bereits existierender Zusammenfassungen. Der Bericht
enthält private Quellkennungen und Messwerte und darf nicht veröffentlicht
werden. Exit 0: ausgewertete Dateien gültig, am gewählten Tag mindestens
ein Datensatz vorhanden, Fingerprints der ausgewerteten Datensätze
vorhanden und ggf. konsistenter Erfassungsabschluss; Exit 1: Teilbeleg,
fehlende Daten oder Fingerprints; Exit 2: ungültiger bzw. nicht lesbarer
Eingabeordner. Kein Nachweis produktiver Installation oder Reparatur des
bisherigen Tagesdienstes.

### Thermondo smart: copied site-point response

The existing `ThermondoSmartLocalSource` field mapping is also available
as a pure offline normalizer. This is a reader of the HEMS's output, not
an input interface for Thermondo or a heating-control connection. Supply
one locally stored response using the existing v2 point structure.
Synthetic example:

```json
{
  "source": {
    "source_id": "example-hems",
    "domain": "HEMS",
    "backend": "thermondo_local",
    "device_id": "example-manager",
    "channel_id": "site",
    "read_only": true
  },
  "observed_at_utc": "2020-01-01T10:00:10Z",
  "monotonic_s": 100,
  "point": {
    "v": 2,
    "t": "2020-01-01T10:00:00Z",
    "cW": 850,
    "pW": 300,
    "iWh": 1.9,
    "eWh": 0.2
  }
}
```

```sh
python3 -B -m JoPower.thermondo_snapshot eigene-hems-kopie.json
```

The JoPower telemetry record keeps consumption, production, battery charge
and discharge powers separate. Import/export and other supplied Wh values
remain **interval energy**, never cumulative meter readings. The generic
telemetry counter-delta summary therefore does not subtract these values.
No interval duration, missing intervals or derived total is inferred.

The caller supplies the actual capture timestamp and monotonic clock value;
the provider's timezone-aware `t` is separate, and its reported age relative
to capture uses the same conservative 120-second limit as the live reader.
Older points retain their values for diagnosis but are marked
`stale_provider_timestamp` and excluded from valid summaries. Historical
capture-only raw records are reassessed from their stored timestamps
without rewriting their files; their summary quality counts reflect that
assessment. Missing, invalid or later provider timestamps
are rejected rather than replaced by the current time. Version 2 is required.
Invalid directional metrics are null, genuine numerical zeros are retained,
and quality indicates invalid fields or missing metrics. Numeric bounds are
software bounds, not a physical meter specification. The presence of a
copied response (`online=true`) does not establish current connectivity,
freshness, physical sample time or source identity. No per-device payload or
unknown fields are forwarded.

The caller must establish the actual site, capture provenance and clock
association. The result remains private, including explicitly provided
source identifiers. Maximum input 256 KiB; duplicate keys, invalid JSON,
wrong source roles and error responses are rejected with exit 2. Use a
separate output file; never redirect over the input. No actual request,
credentials, device configuration change or installation is included.
The original local API shape is exercised by synthetic fixtures; real
device compatibility and Thermondo's ability to accept our own exported
measurements are separate and have not been verified by this module.

### Existing JoPower switch-to-fixture configuration: offline preview

The version-1 configuration parser from JoPower's existing fixture-power
management is available for a **read-only, offline** consistency check.
It preserves the device/component/fixture assignment structure without
loading the switching backend. Supply your own private JSON file:

```json
{
  "format_version": 1,
  "enabled": true,
  "automatic_power_control": false,
  "automatic_reenable_after_outage": false,
  "devices": [{
    "device_id": "example-meter", "backend": "shelly_gen2plus_http",
    "base_url": "http://127.0.0.1:8080", "switch_ids": [0, 1]
  }],
  "channels": [{
    "channel_id": "shelly:example-meter:switch:0",
    "name": "Example", "device_id": "example-meter", "switch_id": 0,
    "boot_s": 90, "cooldown_s": 10,
    "automatic_switching": false, "fixtures": ["fixture-a"]
  }]
}
```

```sh
python3 -B -m JoPower.power_config private-config.json
```

The example reports one device, one assigned channel, one fixture assignment
and one unassigned switch. The parser rejects ambiguous versions, invalid or
non-finite delays, duplicate keys, unknown fields, duplicate configured origins,
unexposed channels and overlapping fixture assignments. No automatic power
control or restart-after-outage is permitted in this public preview.
Device URLs must be HTTP(S) origins without credentials, paths, query strings
or fragments. Names and HTTPS endpoints can be described but are not usable by
the current direct reader: `channels_with_supported_address` counts only
assigned channels with a literal local IPv4 HTTP origin compatible with
`JoPower.shelly_local` (including loopback for tests). It does not resolve DNS,
authenticate an endpoint, validate its device identity or verify fixture boot
times. Aliases referring to the same hardware cannot be detected offline.
The preview does not infer a meter role, establish calibration, call any device,
change any file or grant switching authority. It is not a full inventory of
EM/EM1 or BLE devices. Use the existing meter and BLE readers separately with
explicit device IDs and measurement roles. Input is limited to 256 KiB and
256 entries in each list. Exit 2 means invalid/unsupported input, not a device
failure. Keep the actual configuration private.

### Offline lifecycle and shared fixture-power simulation

The existing JoPower fixture power lifecycle, reference-counted demand manager
and fixture router are available together with the version-1 configuration
preview above. This version accepts only the in-memory `NullPowerSwitch`;
no real switch backend, credentials, network or device output is included.
The simulator uses the configured boot and cooldown durations, but does not
qualify them for actual fixtures. Use a private copy of the preceding example
configuration. Provide a separate JSON array of chronological virtual events:

```json
[
  {"at": 0, "action": "acquire", "fixture": "fixture-a"},
  {"at": 10, "action": "release", "fixture": "fixture-a"},
  {"at": 20, "action": "acquire", "fixture": "fixture-a"},
  {"at": 90, "action": "tick"},
  {"at": 100, "action": "release", "fixture": "fixture-a"},
  {"at": 110, "action": "tick"}
]
```

```sh
python3 -B -m JoPower.lifecycle_simulation private-config.json events.json
```

The example advances an entirely virtual clock and reports a simulated channel
state after each event. Reacquiring during the original boot restores the
remaining boot wait rather than prematurely reporting ON. Releasing during boot
does not schedule the power-off before boot plus cooldown. A new demand during
normal cooldown cancels the pending power-off; only the last release causes
cooldown, and duplicate demands are idempotent. Repeated precheck cannot bypass
pending boot time. The simulator starts every output OFF and checks deadlines
at each supplied event, before and after the demand action; it does not invent
intermediate samples. Same-time events are evaluated in supplied order.
Unknown fixture IDs, invalid/retrograde times and unsupported actions reject
the scenario. Up to 1000 events, 256 KiB event input; nonnegative finite
simulation times and durations up to 1e9 seconds. Timing uses floating-point
virtual seconds, not a physical switching or timing guarantee.

Output includes private fixture/channel IDs, demand counts and simulated states;
keep it local. It never writes to the input, changes a configuration, authorizes
operation, calls an actual device, or measures power consumption. The input's
enabled flag is displayed but has no effect on the virtual simulation.

### Electrical fixture repeatability from recorded shared-meter deltas

The existing JoPower electrical-knowledge ingest is available as a
review-only preview of a locally copied `jopower-repeatability/v1` summary.
It recomputes the original repeatability rule before making a candidate
for review. Unlike an isolated electrical input measurement, these
values describe differences against an adjacent dark state on a shared
meter; they are not absolute appliance power or measured inrush.

Example synthetic `summary.json`:

```json
{
  "schema": "jopower-repeatability/v1",
  "runs": ["run-1", "run-2", "run-3"],
  "fixtures": {
    "example-light": [{
      "level_pct": 10, "values_w": [0.8, 0.9, 0.85],
      "mean_w": 0.85, "span_w": 0.1,
      "confirmation_span_limit_w": 0.35,
      "confirmed_repeatability": true
    }]
  }
}
```

Corresponding synthetic `metadata.json`:

```json
{
  "fixture_profiles": {"example-light": "spotone_11"},
  "source": {
    "source_id": "example-meter", "domain": "JOLAB_POWER",
    "backend": "shelly_switch", "device_id": "example-device",
    "channel_id": "switch:0", "read_only": true
  }
}
```

```sh
python3 -B -m JoPower.repeatability_report summary.json metadata.json
```

Every selected fixture requires at least three distinct declared run
identifiers, one finite numeric value per declared run at each distinct
integer level, and the explicit boolean confirmation. Mean, span and
the limit are recalculated; claimed statistics may be rounded within
0.0051 W, but the recomputed span itself must meet the original rule:
span ≤ max(0.35 W, 10% of mean). Optional historical standard-deviation
and CV are not trusted as evidence; population statistics are calculated
locally, with CV omitted for nonpositive means. The zero level is excluded
from the curve, and at least one nonzero level is required. Separate
fixtures of the same declared profile keep separate candidates.

Candidate identities bind the summary byte hash, declared source,
fixture and profile, and the recomputed readings. This does **not** prove
that the listed runs are independent physical observations or that
the meter/profile identity, sample order or topology is correct.
The original electrical-knowledge bridge's physical-confirmation flag
is deliberately not produced by this preview. Nothing is imported into
the fixture knowledge store or used to configure actual equipment.
No credentials, live requests, new measurements, switching, writes,
or inrush/thermal qualification are provided. Keep copied inputs and
the report private. Summary input up to 1 MiB, metadata up to 64 KiB;
up to 256 named runs and fixtures. Invalid input exits with status 2.

Test: `python3 -m unittest discover -s tests -p test_jopower_repeatability_report.py -v`.

### Elektrische Messkurven als private Kandidatenhistorie speichern

Der ursprüngliche elektrische Wissensspeicher wird als getrennte,
ausdrücklich **nur zur Prüfung bestimmte** Historie bereitgestellt. So
können wiederholt gemessene Leistungskurven über mehrere Tests verglichen
werden, ohne die aktive Fixture-Knowledge-Datei zu verändern.

```sh
python3 -B -m JoPower.electrical_candidate_store privater-pruefordner summary.json metadata.json
```

Der vorhandene private Zielordner enthält anschließend die separate
Datei `electrical_candidates.json`. Eingaben werden durch denselben
Repeatability-Validator wie oben geprüft, danach die berechneten
Messpunkte und ihre Quell-/Kandidatenidentität in der Historie bewahrt.
Verschiedene deklarierte Fixture-Bezeichnungen, deklarierte Profile und
Messquellen erhalten getrennte Reihen. Ein neuer Kandidat verschiebt den
vorherigen Stand in die Historie; eine erneute Einreichung desselben
bereits gespeicherten Standes erzeugt kein zweites Exemplar und macht
einen alten Stand nicht wieder zum aktuellen.

Die Datei enthält private Quellkennungen und Messkurven und ist nicht
für GitHub bestimmt. Ein vorhandener ungültiger Archivstand wird
abgewiesen, nicht ersetzt. Maximal 512 Kandidaten, 16 MiB Gesamtarchiv;
keine stille Löschung alter Einträge. Der vorhandene kooperative
Archiv-Schreibschutz und die atomare Dateiersetzung werden wiederverwendet;
ein verbleibender Lock nach einem Prozessabbruch erfordert Prüfung vor Ort.
Es wird ausschließlich die feste Kandidatendatei verwendet, kein
aktiver Fixture-Knowledge-Speicher. SHA-256 und rechnerische
Wiederholbarkeit bestätigen keine physische Identität oder tatsächliche
Messung. Keine automatische Übernahme, keine Steuerung, kein
Inrush- oder Sicherheitsnachweis.

### Thermondo smart: direkte lesende HEMS-Anbindung und gemeinsame Erfassung

Der bisherige echte `ThermondoSmartLocalSource` (JoLightAI
`power_sources.py`) ist nun mit der bereits öffentlichen v2-Normalisierung,
dem JoPower-Recorder und der Tagesauswertung verbunden. Er verwendet
ausschließlich die vorhandenen GET-Endpunkte `/v2/point` und auf
ausdrücklichen Aufruf `/v2/devices`. Es ist die **Ausgabeseite** des
HEMS, keine Schnittstelle zur Übergabe eigener Daten an Thermondo.

```sh
python3 -B -m JoPower.thermondo_local --help
```

Der Aufrufer wählt die tatsächliche, bereits zugelassene lokale HTTP-Adresse
(RFC1918 oder Loopback, mit optionalem Port), eigene private Quellkennung
und Geräte-/Standortbezeichnung ausdrücklich. Keine DNS-Suche, Cloud,
Proxy, Umleitung, automatische Wiederholung oder Geräteänderung.
Ein optionaler Schlüssel wird im Python-Aufruf als `api_key` übergeben
oder nach bewusster Wahl von `--api-key-env` aus
`JOPOWER_THERMONDO_API_KEY` gelesen; ohne diesen Schalter wird die
Umgebungsvariable ignoriert. Keine Schlüssel in URL, CLI-Argumenten,
Konfiguration, Export oder GitHub hinterlegen. HTTP verschlüsselt den
Header nicht: nur im vertrauenswürdigen lokalen Netz mit zuvor geprüftem
HEMS-Endpunkt verwenden; der Leser kann die Geräteidentität nicht
kryptografisch bestätigen. Die lokale API muss bereits aktiviert und
autorisiert sein; kein automatisches Umstellen oder Abschalten von Schutz.

Für eine gemeinsame Messreihe kann die schon beschriebene
`JoPower.capture`-Konfiguration neben Shelly-Quellen auch das Beispiel
einer HEMS-Quelle (fiktive lokale Adresse) enthalten:

```json
{
  "source_id": "example-hems",
  "domain": "HEMS",
  "backend": "thermondo_local",
  "device_id": "example-manager",
  "channel_id": "site",
  "base_url": "http://127.0.0.1:8080"
}
```

Diese Quelle ist Teil derselben `sources`-Liste; `switch_id` und
`em_id` sind hier nicht zulässig. Beim expliziten Start kann
`--thermondo-key-source example-hems` mit gesetztem
`JOPOWER_THERMONDO_API_KEY` genau dieser aktivierten Quelle den Schlüssel
zuordnen. Alle anderen Quellen erhalten ihn nicht; Schlüssel werden
nicht in den Dateibelegen oder Fingerabdrücken gespeichert. Die
Konfiguration und die erfassten Datensätze bleiben privat.
Die vorhandene exklusive Zielordner- und Abschlussbeleglogik gilt für
beide Arten von Quellen. In der HEMS-Erfassung ist der Referenzwert
für `power_samples` die Standort-Verbrauchsleistung `consumption_w`,
bei Shelly weiterhin die jeweilige Wirkleistung. Fehlerhafte, fehlende
oder als veraltet markierte Werte zählen nicht als gültige Messung.
Der gelesene oder offline übergebene Anbieter-Zeitstempel muss vorhanden, zeitzonenbezogen
und nicht später als die Erfassungszeit sein. Ein Alter von mehr als
120 Sekunden führt zur Qualität `stale_provider_timestamp` (bewusst
konservative Software-Freshness-Regel, keine Herstellerspezifikation);
die gelieferten Werte bleiben für private Diagnose erhalten. Eine
gültige Zeitangabe beweist weder unabhängige physische Messung
noch korrekte Uhr oder Geräteidentität.

In der Einzel- und Tagesauswertung stehen HEMS-Verbrauch, Produktion,
Batterieladung und -entladung getrennt unter `hems`, mit Anzahl, Minimum,
arithmetischem Mittelwert und Maximum der gültigen Erfassungen bzw.
null bei fehlenden Werten. Echte Null bleibt Null. Keine Summierung
mit Hausanschluss, PV oder Wärmepumpenzähler. Wh-Intervallwerte bleiben
im Originaldatensatz und werden nicht als Zählerdifferenz interpretiert.
Die Erfassungen sind sequenziell, nicht synchronisiert; mehrere Abrufe
können denselben Anbieter-Zeitpunkt enthalten, die Stichproben sind
keine nachgewiesen unabhängigen Messungen. `/v2/devices` liefert
eine private Inventarantwort, die nicht automatisch gespeichert wird.
Keine produktive Installation, kein neuer Dienst, keine HEMS-Steuerung,
kein Nachweis tatsächlicher Gerätekompatibilität. Die GET-Abfragen,
Headerzuordnung, Fehlergrenzen, gemischte Aufnahme und der
Abschlussbeleg werden auf einem synthetischen lokalen HTTP-Testserver
geprüft; bestehende Installationen bleiben unverändert.

```sh
python3 -B -m unittest discover -s tests -p test_jopower_thermondo_local.py
```

### Shelly Gen2+/Gen3: vorhandener separater Schalt- und Messadapter

Der ursprüngliche `ShellyGen2PlusPower`, seine Messwertklasse,
Switch-/Meter-Protokolle, der Null-Messadapter und der lokale RPC-Transport
aus JoLightAI `power.py` sind als eigenes Modul
`JoPower.shelly_switch` verfügbar. Der bisherige lokale
Strommess-Recorder bleibt rein lesend und die Lifecycle-Simulation
akzeptiert weiterhin ausschließlich den speicherinternen Null-Switch.
Keine automatische Schaltlogik, kein Hintergrunddienst und keine
Anbindung an aktive Heizungs-, PV-, Haus- oder Laborsteuerungen.

Die vorhandene API kann mit einem künstlichen Transport getestet werden;
dies ist ein vollständiger, gerätefreier Aufruf:

```python
from JoPower.shelly_switch import NullPowerSwitch, NullPowerMeter

switch = NullPowerSwitch(("example",))
meter = NullPowerMeter(("example",))
print(switch.set_power("example", True))  # nur im Speicher
print(meter.read("example").simulated)    # True
```

Der lokale `HttpShellyRpcTransport` erwartet einen ausdrücklich gewählten
vertrauenswürdigen HTTP-Ursprung im privaten IPv4-Netz (oder Loopback),
die genaue gemeldete Geräte-ID und eine Liste konkreter Switch-Komponenten.
Keine Suche, Proxy, Weiterleitung, DNS oder automatische Zugangsdaten.
Authentifizierungspflichtige Geräte werden nicht unterstützt; vorhandenen
Geräteschutz nicht deaktivieren. Die standardmäßige Funktion ist lesend:
`ShellyGen2PlusPower.state()` und `read()` verwenden den definierten
Kanal `shelly:<device-id>:switch:<id>`. Vor und nach einem Abruf wird
die gemeldete Geräteidentität geprüft. Das ist bei HTTP ausdrücklich keine
kryptografische Identitätsprüfung; eine IP kann einem anderen Gerät
zugewiesen werden. Negative Wirkleistung und echte 0 W bleiben erhalten;
fehlende oder ungültige Werte bleiben null. `simulated=False` bezeichnet
den Backendtyp und beweist keine tatsächliche physische Messung.

Die bereits im Original vorgesehene einzelne Schaltfunktion
`set_power(channel_id, enabled)` ist standardmäßig gesperrt. Sie kann nur
von einem getrennten ausdrücklich autorisierten lokalen Bedienpfad
aufgerufen werden, der sowohl den konkreten Transport als auch das Backend
für **dieselbe** feste Identität und die gleichen Komponenten mit
`allow_switching=True` konfiguriert. Für tatsächliche Nutzung zunächst
den physischen Verbraucher, Schaltrolle, Belastbarkeit und sichere
Betriebsbedingungen separat prüfen. Keine generische Freigabe für
Heizung, PV, Fahrzeugladung, Infrastruktur oder Hausanschluss ableiten.
Der Transport schickt nur einen expliziten booleschen `Switch.Set` nach
identifizierendem Statusabruf ohne gemeldeten Fehler und prüft die
Identität danach erneut. Ein verlorener/ungültiger Schreibbeleg führt zu
einem Fehler statt einer zweiten Schaltanforderung; das bedeutet nicht,
dass der Verbraucher sicher aus ist. Nur die getrennten Statusabfragen
des Backends können begrenzt wiederholt werden. Identitätsfehler beenden
die Bestätigung. Die Sperre gilt auch bei direktem Aufruf des Transports.
Mehrere konkurrierende Prozesse oder andere Schaltquellen sind nicht
koordiniert; der Adapter erteilt keine alleinige Kontrolle und ersetzt
keine physische Sicherheitsprüfung. Kein Schalt-CLI und keine
automatische Einbindung in den bisherigen Lifecycle.

Die zugrunde liegenden Originaltests und lokale künstliche HTTP-Geräte
prüfen explizite Kanalbindung, Sperre, einzelne Schreibanforderung,
Rücklesen, Fehlerzustände und Umgang mit ungültigen Messwerten.
Keine echten Geräte wurden angesprochen oder geschaltet; keine
produktive Installation oder Freigabe behauptet.

```sh
python3 -B -m unittest discover -s tests -p test_jopower_shelly_switch.py
python3 -B -m unittest discover -s tests -p test_jopower_meter_protocol.py
```

### Legacy inverter daily journals

The legacy daily tree can also contain `PV_GENERATION/<folder>/YYYY-MM-DD.jsonl`
with the actual read-only `joenergy.pv-ac/v1` journal schema. The daily reader
validates that schema separately, rather than expecting a JoPower meter source
descriptor. It reports sampled AC watts and unavailable observations separately
(no energy or coverage claim); a measured zero remains zero. The folder label
is not authenticated source identity, and no missing fingerprint is invented.
A malformed/mixed/out-of-order PV journal is still an invalid input. A complete
structurally valid read can succeed without claiming that the PV journal has
meter fingerprints; conventional meter fingerprint requirements are unchanged.
The PV summary's `observed_continuity` separates recorded attempts and valid
power samples in 24 UTC-hour bins, includes observed zero-power counts,
maximum adjacent record and valid-power gaps (null without two samples), and
elapsed seconds before/after the recorded day boundaries. These are observed
journal diagnostics, not expected slot counts, daylight classification, or
proof of continuous physical measurements; missing readings remain unknown.
