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
der vorhandenen numerischen Wirkleistungswerte aus Online-Zeilen.
Das Mittel ist ein **arithmetisches Stichprobenmittel**, kein
zeitgewichteter Verbrauch. Positive und negative Leistung bleiben
unverändert; ein fehlender oder ungültiger Messwert ist keine echte 0.
Import- und Exportzähler (`energy_import_wh`, `energy_export_wh`) werden
getrennt als Differenz des letzten und ersten vorhandenen gültigen
Online-Zählerwerts angegeben. Bei weniger als zwei Werten oder einem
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
