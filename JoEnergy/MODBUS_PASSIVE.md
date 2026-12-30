# JoEnergy – vorhandene passive Modbus-Erfassung und Offline-Auswertung

Dieses Paket veröffentlicht die tatsächliche, bereits vorhandene
receive-only TCP-Logik des JoEnergy-Sammeldiensts und die originale
Offline-Zeit-/Transportauswertung in bereinigter eigenständiger Form.
Quellpins: [MODBUS_SOURCE_MANIFEST.json](MODBUS_SOURCE_MANIFEST.json).
Die produktive Installation bleibt unverändert. Keine privaten
Gateway-Adressen, Gerätezuordnungen, Zugangsdaten, Mitschnitte oder
Konfigurationskopien sind Teil der Veröffentlichung.

## Sicherheitsgrenze

Thermondo/HEMS bleibt der alleinige Master des vorhandenen RS485-Busses.
Dieses Programm erzeugt keine Modbus-Lese- oder Schreibbefehle. Der
Collector öffnet eine ausdrücklich ausgewählte lokale TCP-Verbindung
und empfängt nur; TCP-Keepalive ist kein Modbus-Payload. Eine
TCP-Verbindung allein beweist weder elektrisch passiven Gateway-Betrieb
noch Exklusivität des Masters. **Keinen zweiten Collector auf der
bestehenden produktiven Verbindung starten.** Eine echte Einrichtung,
Geräte-/Gateway-Konfigurationsänderung oder Live-Abnahme ist separat
zu prüfen und freizugeben. Kein Dienst/Timer wird installiert.

POSIX/Linux: explizite lokale IPv4-Adresse, Port, dediziertes privates
Arbeitsverzeichnis (0700) und Laufdauer; erst nach bestätigter Eignung
der Quelle. Der folgende Aufruf ist ausschließlich ein Beispiel für
einen eigenen lokalen Testserver mit synthetischen Bytes:

```sh
python3 -m JoEnergy.modbus_capture --host 127.0.0.1 --port TEST_PORT \
  --state-dir /absolute/path/to/private-test-capture --duration 10
```

Dauer 0 ist expliziter Dauerbetrieb, kein Standard. Kein automatischer
Retention-/Löschvorgang: Speicherplatz und die vorhandene Datensicherung
müssen bei Dauerbetrieb berücksichtigt werden. Privater Status und
tägliches JSONL-Journal (0600) bleiben lokal. Vorhandene unsichere
Verzeichnisse/Dateien, Links und ein zweiter neuer Writer werden
abgewiesen; Speicherfehler stoppen statt Wiederverbindungen auszulösen.
Ein unvollständiges Journalende wird vor dem nächsten Ereignis nur
durch einen Zeilentrenner abgegrenzt, ohne frühere Bytes zu löschen.
Die ursprünglichen Felder timestamp, direction, hex und length
bleiben für vorhandene Leser erhalten. connection_id trennt neu
hergestellte TCP-Verbindungen; alte Journale ohne dieses Feld bleiben
lesbar, ihre Verbindungsgrenzen sind aber nicht sicher belegt.

## Rein offline prüfen

Für beide folgenden Anwendungen eine ausdrücklich ausgewählte stabile
lokale Kopie der Tagesmitschnitte verwenden:

```sh
python3 -m JoEnergy.modbus_timing --source /absolute/path/to/capture-copy
python3 -m JoEnergy.modbus_transport --capture /absolute/path/to/capture-copy
```

Optional neue JSON-/Markdown-Ergebnisdateien über
`--json`/`--markdown` (Timing), `--output-json`/`--output-md`
(Transport) angeben; keine bestehenden Dateien überschreiben.
Der Transport-Audit kann optional mit `--config BEFORE AFTER` zwei
ausdrücklich ausgewählte lokale binäre Konfigurationskopien vergleichen.
Er gibt nur Größen, Differenzanzahl und begrenzte Offsetdaten aus,
keine Dateien/Bytes/Dateipfade und keine tatsächliche aktuelle
Gateway-Konfiguration. Der hypothetische serielle Vergleich nimmt
standardmäßig 9600 Baud/8N1 **und die TCP-Bytezahl** als Rechengröße;
er beweist nicht die realen RS485-Bytes.

Der gemeinsame MBAP-Parser erhält fragmentierte und gebündelte
Chunks, setzt Verarbeitung bei Verbindungswechsel, ungültiger
Länge, fehlendem Chunk oder Zeitlücke zurück. Abgelehnte MBAP-Header
bleiben explizit als ungültige Audit-Ereignisse sichtbar. Anfrage-Antwort-Paare
benötigen eindeutige Transaktions-/Unit-/Funktionsbezüge und passende
Nutzdatenlänge. Gleichartige offene Anfragen, mehrdeutige Richtungen,
fehlende Daten und Ausnahmen werden nicht als eindeutige Antwort
gezählt. Alle Zeiten sind beobachtete TCP-Empfangszeiten, nicht
physikalische RS485-Kanten oder sichere Zeitfenster für einen Master.
Die Berichte zeigen keine rohen beobachteten Schreib-Payloads.
Ein leeres Archiv beweist weder Protokoll- noch Transaktions-ID-Zero.

Die Regressionen enthalten einen tatsächlichen lokalen Loopback-
TCP-Test mit fragmentierten synthetischen MBAP-Daten. Der Testpeer
hat null Nutzdaten vom Collector empfangen. Kein realer Gateway-
oder Heizungszugriff.

Eigene Software/Tests: EUPL-1.2. Diese Dokumentation: CC BY-SA 4.0.
