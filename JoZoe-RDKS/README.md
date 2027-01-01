# JoZoe-RDKS

JoRDKS untersucht die lokale Erfassung und Auswertung von Reifendruck-Telegrammen. Der erste veröffentlichte Softwarebaustein ist die Offline-Auswertung des experimentellen RX11-Fahrtaufzeichnungsformats. Sie ergänzt die bereits öffentlichen [JoDiag-Archivwerkzeuge](https://github.com/jokusen/JoDiag), die mit dekodierten JSON-Daten arbeiten.

## RX11-Binärarchiv prüfen und exportieren

Python 3.10+ ohne Zusatzpakete. Aus dem Hauptverzeichnis:

```sh
python3 JoZoe-RDKS/decode_flightlog.py "ordner-mit-archivkopien"
python3 JoZoe-RDKS/decode_flightlog.py "ordner-mit-archivkopien" --output "neuer-export.jsonl"
```

Der vorhandene Decoder liest bis zu vier kopierte Segmente `jrx11_0.bin` bis `jrx11_3.bin` (je höchstens 64 KiB) und prüft Segmentkopf, Datensatzgrenzen, Formatversion und Nutzdaten-CRC32. Er ordnet Datensätze nach Segmentgeneration, bewahrt die Rohpayload als Hexadezimaldaten und interpretiert JSON-Nutzdaten sowie PR01-Puls-/Pausenlängen. Einträge mit unbekanntem Typ oder nicht als JSON lesbare Nutzdaten können als Rohdaten erhalten bleiben. Abgeschnittene oder beschädigte Datensätze werden abgelehnt. Die Prüfsummen sind keine Authentifizierung; insbesondere ist nicht jedes Headerfeld durch die Nutzdaten-CRC geschützt.

Der Export legt ausschließlich eine **neue** Datei an; vorhandene Dateien werden nicht überschrieben. Eingabe und Export bleiben lokal. Bei einem Fehler kann ein angefangener Export unvollständig sein; nur nach erfolgreichem Lauf verwenden. Ein leeres Archiv enthält null Datensätze und ist kein Empfangsnachweis.

Der Binärdecoder verbindet sich nicht mit dem Fahrzeug oder WLAN und führt kein Firmware-Update durch. Der RX11-Entwicklungsstand ist keine freigegebene Geräteinstallation; bestehende Empfänger können ein anderes Format verwenden. Die Offline-Auswertung belegt weder die Gültigkeit des Funktelegramms noch die Zuordnung zu einem Rad oder Hersteller. Sie ersetzt kein Fahrzeug-Sicherheitssystem.

Ein synthetischer Test ohne Fahrzeug, Netzwerk oder persönliche Daten:

```sh
python3 -m unittest discover -s tests -p test_jozoe_flightlog.py -v
```

Darin werden künstliche Segmente erzeugt, beschädigte Daten abgewiesen, Rohpulse verlustfrei verglichen und der Schutz vor Überschreiben der Originale geprüft. Ein künstlicher RX11-JSONL-Export wurde zusätzlich mit dem öffentlich verfügbaren JoDiag-Archivmodul eingelesen: ein Datensatz, keine Radzuordnung. Echte Reifendruckprotokolle, Sensor-IDs und Fahrzeugdaten bleiben privat. Die Python-Dateien stehen unter [MIT](../LICENSES/MIT.txt).

## Experimentellen RX11-Empfänger einmalig auslesen

`sync_flightlog.py` übernimmt den bisherigen RX11-Hostexport in einer
einmaligen, nicht überschreibenden Variante. Er setzt einen bereits
vorhandenen, kompatiblen RX11-Empfänger und seinen ausdrücklich angegebenen
HTTP(S)-Ursprung voraus. Beispiel (Hostnamen durch den eigenen vertrauenswürdigen
Empfänger ersetzen; Zielordner muss neu sein):

```sh
python3 JoZoe-RDKS/sync_flightlog.py --url http://receiver.example.invalid --dest neuer-rx11-snapshot
python3 JoZoe-RDKS/decode_flightlog.py neuer-rx11-snapshot --output neuer-export.jsonl
```

Der Export ruft ausschließlich `GET /flightlog/manifest` und
`GET /flightlog/slot` auf, mit festgelegter Generation und Größe pro Slot.
Keine Weiterleitungen, automatisch konfigurierten Proxies, Zugangsdaten,
Standard-IP, wiederkehrenden Abrufe oder Schreibbefehle an den Empfänger.
Maximal vier Segmente zu je 64 KiB und zwei Manifeste zu je 16 KiB.
Der bereits veröffentlichte Decoder prüft alle Nutzdaten vor der lokalen
Ausgabe. Eine zweite Manifestabfrage überprüft, dass die ursprünglichen Slots
noch dieselbe Generation und mindestens die ursprünglich abgefragte Größe
haben. Ein vorhandener Boot-Identifier muss stabil bleiben. Neue Daten nach
der ersten Abfrage gehören nicht zum exportierten Stand.

Erst nach diesen Prüfungen entsteht ein neuer Ausgabeordner mit den
`jrx11_*.bin`-Dateien und zuletzt `snapshot.json` mit Anzahl, Größe,
Generation und SHA-256 je Segment. Bei lokalen Schreibfehlern kann ein
unvollständiger neuer Ordner zurückbleiben; nur einen Lauf mit Exitcode 0
als erfolgreich werten. Keine vorhandene Datei wird überschrieben, und es
wird nichts am Empfänger gelöscht. Fehlerhafte Segmente werden nicht als
gültige Kopien ausgegeben. Ein leerer Snapshot ist kein Empfangsnachweis.

Die Prüfsummen belegen Format und Datenintegrität, keine Authentizität,
Vollständigkeit der Fahrzeugmessung oder Beweissicherheit. HTTP überträgt
Daten unverschlüsselt; nur im eigenen vertrauenswürdigen Netz betreiben.
Zielordner privat halten, keine echten Sensor-IDs/Protokolle veröffentlichen.
RX10 bzw. Empfänger ohne RX11-Endpunkte werden nicht geändert; ein 404
bedeutet, dass kein Export möglich ist. Kein Flashen und keine Freigabe zur
Geräteinstallation. Die Übertragung wurde mit synthetischen HTTP-Antworten
und einem lokalen Testserver geprüft, nicht mit einem Fahrzeug.

```sh
python3 -m unittest discover -s tests -p test_jozoe_sync.py -v
```

## Aktueller RX12/RX13-Stand und getrennte Speicherringe

Der [bereinigte vollständige RX13-Firmwarequellstand](firmware/rx13/README.md)
enthält den ursprünglichen RX12-Doppelring, die RX13-SD-Option
(standardmäßig deaktiviert), die exakte rtl_433_ESP-Abhängigkeit mit
Quellpatch und die vorhandenen nativen C++-Prüffälle. Die private
Sensorkonfiguration und Geräteschlüssel bleiben lokal, keine
Migrationsdatei oder Firmwareimages werden veröffentlicht.
Der Quellenstand ist keine Freigabe zum Flashen.

Der bestehende Decoder und einmalige Hostexport unterstützen zusätzlich
das tatsächliche RX12/RX13-Wireformat `jrx12-v1`:

```sh
python3 JoZoe-RDKS/sync_flightlog.py --url http://receiver.example.invalid --dest neuer-rx12-snapshot
python3 JoZoe-RDKS/decode_flightlog.py neuer-rx12-snapshot --output neuer-rx12-export.jsonl
```

Drei Sensorsegmente `jrx12_sensor_0.bin` bis `jrx12_sensor_2.bin`
(je höchstens 64 KiB) enthalten ausschließlich kompakte
Prioritätssamples mit Typ 4, deren Zeitstempel, 24-Bit-Sensor-ID,
Druck (0,01 kPa), Temperatur (0,01 °C), RSSI und Flags lokal lesbar sind.
Zwei unabhängige Diagnosesegmente `jrx12_diag_0.bin` bis
`jrx12_diag_1.bin` (je höchstens 24 KiB) enthalten dekodierte
Diagnosedaten oder Rohpulsfolgen. Die Gruppen haben unabhängige
Generationen, insbesondere darf aus der Generation keine gemeinsame
zeitliche Reihenfolge zwischen Sensor- und Diagnosering abgeleitet
werden. `stream` markiert im Export die Speicherring-Zuordnung.

Der einmalige Hostexport prüft das initiale und abschließende Manifest,
Format, Bootkennung (soweit vorhanden), Segmentgrößen, Generation,
CRC und zugehörigen Datensatztyp. Ein Formatwechsel, eine Rotation,
eine Verkürzung oder ein beschädigter Datensatz verhindert den
Snapshot-Erfolg. Kein Überschreiben oder Löschen von Messdaten,
keine automatischen Wiederholungen und keine Geräteänderung.
RX11 bleibt unterstützt, gemischte RX11/RX12-Dateien in einem
Snapshot werden zurückgewiesen. Keine Aussage über die reale
Fahrzeug-/Radzuordnung oder Vollständigkeit des Funkempfangs.

## Originaler Empfänger-Snapshot-Sammler und Protokollübersicht

Der vorhandene JoZoe-RDKS-Snapshot-Sammler und die Auswertung **aller**
beobachteten Decoder-Protokolle (nicht nur Renault-0435R) sind gemeinsam
als portable lokale Werkzeuge verfügbar. Sie ergänzen den Binärarchivexport
und JoDiags Renault-spezifische Verlaufsauswertung.

```sh
# Nur ausdrücklich gewählter eigener Empfänger; Beispieladresse ersetzen.
python3 JoZoe-RDKS/receiver_archive.py capture --url http://receiver.example.invalid \
  --output neuer-privater-empfang.jsonl --polls 20 --interval 2
python3 JoZoe-RDKS/receiver_archive.py analyze neuer-privater-empfang.jsonl \
  --csv neue-private-protokolluebersicht.csv
```

Der Sammler verwendet nur GET auf den drei vorhandenen RX-Endpunkten
/status, /rx und /signals, prüft zuerst die deklarierte Empfängeridentität,
folgt keinen Weiterleitungen und nutzt keine impliziten Proxys oder
Zugangsdaten. Standardmäßig eine Abfrage, mehrere ausdrücklich gewählte
Abfragen mindestens im Zweiersekundenabstand. Keine Hintergrundinstallation,
kein Flashen, keine Geräte- oder Konfigurationsänderung. JSON-Antworten,
Zeilen und Archivgröße sind begrenzt; eine neue lokale Datei wird mit
privaten POSIX-Rechten exklusiv erstellt. Bei Fehler bleibt die Teilaufzeichnung
erhalten; keine Daten werden gelöscht oder überschrieben. Nach einem
fehlgeschlagenen Poll, Zähler-/Uptime-Reset oder Kennungswechsel ist das
Zählerdelta zunächst unbekannt. Die drei Endpunkte sind keine atomare
Messung. Bei mehr als fünf neuen Decodes kann der Ring rotiert sein.
Auch unveränderte Zähler beweisen keine vollständige Funkaufzeichnung.

Der Sammler schreibt die vorhandenen `rx_snapshot`, `signal_snapshot`
und `status_snapshot`-Ereignisse als JSONL und bewahrt die letzten fünf
dekodierten Nachrichten bzw. zwölf Diagnoseereignisse. Er exportiert
keine private Basis-URL. Änderungen an Fehlerzählern werden auch ohne
neuen Decode erfasst; Änderungen der RX-Diagnosefenster ohne neuen
Ringstand erscheinen als `rx_diagnostic_snapshot` ohne Sensor-Ring.
Diese Zeilen zählen nicht als zusätzliche Sensorbeobachtung. Die
Fensterzähler können unabhängig von einem Neustart zurückspringen.
Die Auswertung liest auch bereits vorhandene
ausdrücklich gewählte Kopien solcher JSONL-Archive, zählt byteidentische
Quelldateien nur einmal, trennt Ring-Vorkommen von Snapshots, und gibt pro
Decoder-Modell/ID erste und letzte Beobachtung, letzten Messwert und
ursprüngliche vorsichtige Plausibilitätskategorie als CSV aus. Numerische
Decoder-IDs bleiben erhalten; unbekannte oder unprüfbare Angaben werden
nicht als gültige Messung erfunden. Die CSV ist gegen Formelpräfixe
geschützt und überschreibt keine bestehende Datei.

Die Katalogzuordnung ist nur eine Decoder-Protokollfamilie und **kein**
Nachweis eines Herstellers, Fahrzeugs, Rads oder einer eindeutigen
RF-Sendung. Die allgemeinen Druck-/Temperaturgrenzen sind nur die
ursprüngliche Datenplausibilitätsprüfung und ersetzen weder die
Fahrzeug-Sollwerte noch eine Sicherheitsprüfung. Die JSONL-/CSV-Dateien
enthalten lokale Sensorbeobachtungen und sollen privat bleiben. Keine
echten Empfängerdaten, Sensor-IDs oder IP-Adressen sind im Repository
enthalten. Tests verwenden synthetische Nachrichten und einen echten
lokalen HTTP-Testserver, nicht das Fahrzeug oder den produktiven Empfänger.

Originale lokale Quellstände (SHA256): `collector.py`
`cc1bd0289f2ba77be96c126582a19c3eaba44a64b5499734c5942efe57762770`,
`analyse.py` `3b2066441c4ebc226e6b55f9d2b8313db86f04c703cc6ff7c28b251ba2fe3f46`.
Vorhandene öffentliche HTTP-Transportfunktionen werden wiederverwendet;
private Standardpfade, implizite Dauerläufe und überschreibendes CSV
wurden durch ausdrückliche lokale Eingaben ersetzt. Software und Tests
EUPL-1.2, Dokumentation CC-BY-SA-4.0.
